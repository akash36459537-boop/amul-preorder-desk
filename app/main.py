"""FastAPI application: middleware and every route."""
import json
import logging
import threading
import time
from datetime import date
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

import mock_desk_ai
from app import config, security, triage
from app.database import get_db
from app.deps import get_current_user, require_roles
from app.models import Complaint, Order, OrderItem, Parlour, Product, User
from app.schemas import (
    MAX_ID, ComplaintIn, ComplaintOut, DocumentOut, LoginIn, OrderIn, OrderItemOut, OrderOut,
    OrderStatus, ParlourAnalyticsOut, RegisterIn, SimilarOut, StatusIn, TokenOut, UserOut,
)

logger = logging.getLogger("desk")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(_handler)

ALLOWED_TRANSITIONS = {
    "placed": {"accepted", "cancelled"},
    "accepted": {"preparing", "cancelled"},
    "preparing": {"ready"},
    "ready": {"collected"},
    "collected": set(),
    "cancelled": set(),
}
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
_notify_lock = threading.Lock()
_dummy_hash = security.hash_password("not-a-real-password")

app = FastAPI(title="Amul Parlour Pre-Order Desk")

# Added first so that the timing middleware below wraps it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5500", "http://127.0.0.1:5500"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    allow_credentials=True,
)


@app.middleware("http")
async def timing_and_logging(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.error("%s %s 500 %.2fms", request.method, request.url.path, elapsed_ms)
        raise
    elapsed = time.perf_counter() - start
    response.headers["x-process-time"] = f"{elapsed:.6f}"
    # Only the path is logged: no query string, headers or body.
    logger.info("%s %s %d %.2fms", request.method, request.url.path, response.status_code, elapsed * 1000)
    return response


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError):
    # Drop "input" and "ctx" so a rejected password is never echoed back.
    errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


# ---------------------------------------------------------------- auth

@app.post("/auth/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    if db.scalar(select(User.id).where(User.email == body.email)) is not None:
        raise HTTPException(409, "Email already registered")
    user = User(
        full_name=body.full_name, email=body.email, role="customer", parlour_id=None,
        hashed_password=security.hash_password(body.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # two registrations raced for the same email
        db.rollback()
        raise HTTPException(409, "Email already registered")
    return user


@app.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    try:
        user = db.scalar(select(User).where(User.email == body.email.lower()))
    except UnicodeEncodeError:
        user = None
    # Verify against a dummy hash for unknown emails so both paths take similar time.
    valid = security.verify_password(body.password, user.hashed_password if user else _dummy_hash)
    if user is None or not valid:
        raise HTTPException(401, "Invalid email or password")
    return TokenOut(
        access_token=security.create_access_token(user.id, user.role),
        expires_in=config.TOKEN_MINUTES * 60,
    )


@app.get("/users/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


# ---------------------------------------------------------------- orders

def order_out(order: Order) -> OrderOut:
    return OrderOut(
        id=order.id, customer_id=order.customer_id, parlour_id=order.parlour_id,
        pickup_slot=order.pickup_slot, status=order.status,
        placed_on=order.placed_on.isoformat(), total_inr=order.total_inr,
        items=[
            OrderItemOut(
                product_id=item.product_id, name=item.product.name,
                quantity=item.quantity, unit_price_inr=item.unit_price_inr,
            )
            for item in sorted(order.items, key=lambda i: i.product_id)
        ],
    )


def visible_orders(user: User):
    """A select() limited to the orders this user is allowed to see."""
    query = select(Order).options(selectinload(Order.items).selectinload(OrderItem.product))
    if user.role == "customer":
        query = query.where(Order.customer_id == user.id)
    elif user.role == "parlour_manager":
        query = query.where(Order.parlour_id == user.parlour_id)
    return query


@app.post("/orders", response_model=OrderOut, status_code=201)
def place_order(
    body: OrderIn,
    user: User = Depends(require_roles("customer")),
    db: Session = Depends(get_db),
):
    if db.get(Parlour, body.parlour_id) is None:
        raise HTTPException(404, "Parlour not found")

    lines = []
    for line in body.items:  # in the order received: first failure wins
        product = db.get(Product, line.product_id)
        if product is None:
            raise HTTPException(404, f"Product {line.product_id} not found")
        if product.parlour_id != body.parlour_id:
            raise HTTPException(400, f"Product {product.id} belongs to a different parlour")
        if line.quantity > product.stock:
            raise HTTPException(409, f"Not enough stock for product {product.id}")
        lines.append((product, line.quantity))

    order = Order(
        customer_id=user.id, parlour_id=body.parlour_id, pickup_slot=body.pickup_slot,
        status="placed", placed_on=date.today(),
        total_inr=sum(product.price_inr * quantity for product, quantity in lines),
    )
    db.add(order)
    for product, quantity in lines:
        # The WHERE clause re-checks stock in the same statement, so two
        # simultaneous orders cannot both take the last units.
        result = db.execute(
            update(Product)
            .where(Product.id == product.id, Product.stock >= quantity)
            .values(stock=Product.stock - quantity)
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Not enough stock")
        order.items.append(
            OrderItem(product=product, quantity=quantity, unit_price_inr=product.price_inr)
        )
    db.commit()  # one commit: the order and all stock changes succeed together
    return order_out(order)


@app.get("/orders", response_model=list[OrderOut])
def list_orders(
    status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0, le=MAX_ID),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = visible_orders(user)
    if status is not None:
        query = query.where(Order.status == status)
    query = query.order_by(Order.id.desc()).offset(skip).limit(limit)
    return [order_out(order) for order in db.scalars(query)]


@app.get("/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: int = PathParam(ge=-MAX_ID, le=MAX_ID),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    order = db.scalar(visible_orders(user).where(Order.id == order_id))
    if order is None:
        raise HTTPException(404, "Order not found")
    return order_out(order)


def write_notification(order_id: int, email: str) -> None:
    path = Path(config.NOTIFY_LOG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _notify_lock, path.open("a", encoding="utf-8") as handle:
        handle.write(f"ORDER {order_id} READY notify {email}\n")


@app.patch("/orders/{order_id}/status", response_model=OrderOut)
def change_status(
    body: StatusIn,
    background: BackgroundTasks,
    order_id: int = PathParam(ge=-MAX_ID, le=MAX_ID),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    new = body.status.value
    order = db.get(Order, order_id)
    if order is None or (user.role == "customer" and order.customer_id != user.id):
        raise HTTPException(404, "Order not found")
    if user.role == "customer" and body.status != OrderStatus.cancelled:
        raise HTTPException(403, "Access Denied")
    if user.role == "parlour_manager" and order.parlour_id != user.parlour_id:
        raise HTTPException(403, "Access Denied")
    old = order.status
    if user.role == "customer" and old != "placed":
        raise HTTPException(409, "Only a placed order can be cancelled by the customer")
    if new not in ALLOWED_TRANSITIONS.get(old, set()):
        raise HTTPException(409, f"Cannot move an order from {old} to {new}")

    # Change the status only if nobody else changed it first (prevents double restock).
    result = db.execute(
        update(Order).where(Order.id == order.id, Order.status == old).values(status=new)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The order was changed by another request")
    if new == "cancelled":
        for item in order.items:
            db.execute(
                update(Product)
                .where(Product.id == item.product_id)
                .values(stock=Product.stock + item.quantity)
            )
    db.commit()
    db.refresh(order)
    if new == "ready":
        background.add_task(write_notification, order.id, order.customer.email)
    return order_out(order)


# ---------------------------------------------------------------- analytics

@app.get("/admin/analytics/parlours", response_model=list[ParlourAnalyticsOut])
def parlour_analytics(
    _user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    completed = func.count(Order.id)
    revenue = func.coalesce(func.sum(Order.total_inr), 0)
    query = (
        select(Parlour.id, Parlour.name, completed, revenue)
        # The status test is part of the JOIN so parlours without sales are kept.
        .outerjoin(Order, and_(Order.parlour_id == Parlour.id, Order.status == "collected"))
        .group_by(Parlour.id, Parlour.name)
        .order_by(revenue.desc(), Parlour.id)
    )
    return [
        ParlourAnalyticsOut(
            parlour_id=pid, name=name, completed_orders=count, completed_revenue_inr=total,
            avg_order_value_inr=round(total / count, 1) if count else None,
        )
        for pid, name, count, total in db.execute(query)
    ]


# ---------------------------------------------------------------- documents

def authorised_parlour(
    parlour_id: int = PathParam(ge=-MAX_ID, le=MAX_ID),
    user: User = Depends(require_roles("parlour_manager", "admin")),  # check 1: role
    db: Session = Depends(get_db),
) -> int:
    if db.get(Parlour, parlour_id) is None:  # check 2: parlour exists
        raise HTTPException(404, "Parlour not found")
    if user.role == "parlour_manager" and user.parlour_id != parlour_id:  # check 3: own parlour
        raise HTTPException(403, "Access Denied")
    return parlour_id


def safe_name(raw: str) -> str | None:
    """Keep only the final path component; reject names that are not usable."""
    name = raw.replace("\\", "/").split("/")[-1]
    if name in ("", ".", "..") or "\x00" in name or len(name.encode(errors="replace")) > 255:
        return None
    return name


def parlour_folder(parlour_id: int) -> Path:
    return Path(config.UPLOAD_DIR).resolve() / f"parlour_{parlour_id}"


@app.post("/parlours/{parlour_id}/documents", response_model=DocumentOut, status_code=201)
def upload_document(
    file: UploadFile = File(...),
    parlour_id: int = Depends(authorised_parlour),
):
    name = safe_name(file.filename or "")
    if name is None:
        raise HTTPException(422, "Invalid file name")
    folder = parlour_folder(parlour_id)
    folder.mkdir(parents=True, exist_ok=True)
    size = 0
    with (folder / name).open("wb") as handle:
        while chunk := file.file.read(64 * 1024):
            size += handle.write(chunk)
    return DocumentOut(filename=name, size=size)


@app.get("/parlours/{parlour_id}/documents/{name}", response_class=FileResponse)
def download_document(name: str, parlour_id: int = Depends(authorised_parlour)):
    cleaned = safe_name(name)
    if cleaned != name:
        raise HTTPException(404, "Document not found")
    path = parlour_folder(parlour_id) / cleaned
    if not path.is_file():
        raise HTTPException(404, "Document not found")
    return FileResponse(path, filename=cleaned)


# ---------------------------------------------------------------- complaints

def visible_complaints(user: User):
    query = select(Complaint)
    if user.role == "parlour_manager":
        query = query.where(Complaint.parlour_id == user.parlour_id)
    return query


@app.post("/complaints", response_model=ComplaintOut, status_code=201)
def create_complaint(
    body: ComplaintIn,
    user: User = Depends(require_roles("customer")),
    db: Session = Depends(get_db),
):
    if db.get(Parlour, body.parlour_id) is None:
        raise HTTPException(404, "Parlour not found")
    try:
        body.text.encode()
    except UnicodeEncodeError:
        raise HTTPException(422, "Text is not valid Unicode")
    complaint = Complaint(
        customer_id=user.id, parlour_id=body.parlour_id, text=body.text,
        true_category=None, true_priority=None, created_on=date.today(),
        embedding=json.dumps(mock_desk_ai.mock_embed(body.text)),
        **triage.triage_complaint(body.text),
    )
    db.add(complaint)
    db.commit()
    return complaint


@app.get("/complaints", response_model=list[ComplaintOut])
def list_complaints(
    priority: triage.Priority | None = None,
    user: User = Depends(require_roles("parlour_manager", "admin")),
    db: Session = Depends(get_db),
):
    query = visible_complaints(user)
    if priority is not None:
        query = query.where(Complaint.priority == priority.value)
    # Urgent first (P1, P2, P3), then newest first.
    return list(db.scalars(query.order_by(Complaint.priority, Complaint.id.desc())))


@app.get("/complaints/similar", response_model=list[SimilarOut])
def similar_complaints(
    q: str = Query(min_length=3),
    k: int = Query(3, ge=1, le=10),
    user: User = Depends(require_roles("parlour_manager", "admin")),
    db: Session = Depends(get_db),
):
    query_vector = mock_desk_ai.mock_embed(q)  # only q is embedded here
    scored = [
        SimilarOut(
            id=c.id, text=c.text,
            score=round(triage.cosine_similarity(query_vector, json.loads(c.embedding)), 6),
        )
        for c in db.scalars(visible_complaints(user))
    ]
    scored.sort(key=lambda s: (-s.score, s.id))
    return scored[:k]


app.mount("/console", StaticFiles(directory=STATIC_DIR, html=True), name="console")
