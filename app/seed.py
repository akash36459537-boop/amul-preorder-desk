"""Seed loader.  Run:  python -m app.seed seed_data"""
import csv
import json
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import func, select

import mock_desk_ai
from app import triage
from app.database import Base, SessionLocal, engine
from app.models import Complaint, Order, OrderItem, Parlour, Product, User
from app.security import hash_password

DEMO_PASSWORD = "Amul@2606"  # seed data only


def _read(seed_dir: str, name: str) -> list[dict]:
    with open(Path(seed_dir) / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _ints(row: dict, *keys: str) -> dict:
    return {**row, **{key: int(row[key]) for key in keys}}


def _complaint(row: dict) -> Complaint:
    """Seed rows use the same triage and embedding path as POST /complaints."""
    result = triage.triage_complaint(row["text"])
    return Complaint(
        id=int(row["id"]),
        customer_id=int(row["customer_id"]),
        parlour_id=int(row["parlour_id"]),
        text=row["text"],
        true_category=row["true_category"],
        true_priority=row["true_priority"],
        created_on=date.fromisoformat(row["created_on"]),
        embedding=json.dumps(mock_desk_ai.mock_embed(row["text"])),
        **result,
    )


def load(seed_dir: str) -> None:
    """Drop and recreate all tables, load the six CSV files, print row counts."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    password_hash = hash_password(DEMO_PASSWORD)  # hashed once, reused for all users

    # Parents come before children so that foreign keys are always satisfied.
    batches = [
        (Parlour, [Parlour(**_ints(r, "id")) for r in _read(seed_dir, "parlours.csv")]),
        (User, [
            User(
                id=int(r["id"]), full_name=r["full_name"], email=r["email"], role=r["role"],
                parlour_id=int(r["parlour_id"]) if r["parlour_id"] else None,
                hashed_password=password_hash,
            )
            for r in _read(seed_dir, "users.csv")
        ]),
        (Product, [
            Product(**_ints(r, "id", "parlour_id", "price_inr", "stock"))
            for r in _read(seed_dir, "products.csv")
        ]),
        (Order, [
            Order(**{
                **_ints(r, "id", "customer_id", "parlour_id", "total_inr"),
                "placed_on": date.fromisoformat(r["placed_on"]),
            })
            for r in _read(seed_dir, "orders.csv")
        ]),
        (OrderItem, [
            OrderItem(**_ints(r, "order_id", "product_id", "quantity", "unit_price_inr"))
            for r in _read(seed_dir, "order_items.csv")
        ]),
        (Complaint, [_complaint(r) for r in _read(seed_dir, "complaints.csv")]),
    ]

    with SessionLocal() as db:
        for _, rows in batches:
            db.add_all(rows)
            db.flush()
        db.commit()
        for model, _ in batches:
            count = db.scalar(select(func.count()).select_from(model))
            print(f"{model.__tablename__} {count}")


if __name__ == "__main__":
    load(sys.argv[1] if len(sys.argv) > 1 else "seed_data")
