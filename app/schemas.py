"""Request and response models."""
import re
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ID = 2**63 - 1  # largest SQLite integer; larger input would otherwise cause a 500
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
DbId = Annotated[int, Field(ge=-MAX_ID, le=MAX_ID)]


class RegisterIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=80)
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=64)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("Invalid email address")
        return value.lower()

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        if len(value.encode()) > 72:
            raise ValueError("Password must be at most 72 bytes in UTF-8")
        if "\x00" in value:
            raise ValueError("Password must not contain a NUL character")
        return value


class LoginIn(BaseModel):
    email: str  # deliberately no format validation
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    email: str
    role: str
    parlour_id: int | None


class OrderStatus(str, Enum):
    """Statuses a client may request through PATCH."""

    accepted = "accepted"
    preparing = "preparing"
    ready = "ready"
    collected = "collected"
    cancelled = "cancelled"


class OrderLineIn(BaseModel):
    product_id: DbId
    quantity: int = Field(ge=1, le=5)


class OrderIn(BaseModel):
    parlour_id: DbId
    pickup_slot: Literal["09:00", "11:00", "13:00", "16:00", "18:00"]
    items: list[OrderLineIn] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def no_duplicate_products(self):
        ids = [line.product_id for line in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("The same product_id must not appear twice")
        return self


class StatusIn(BaseModel):
    status: OrderStatus


class OrderItemOut(BaseModel):
    product_id: int
    name: str
    quantity: int
    unit_price_inr: int


class OrderOut(BaseModel):
    id: int
    customer_id: int
    parlour_id: int
    pickup_slot: str
    status: str
    placed_on: str
    total_inr: int
    items: list[OrderItemOut]


class ParlourAnalyticsOut(BaseModel):
    parlour_id: int
    name: str
    completed_orders: int
    completed_revenue_inr: int
    avg_order_value_inr: float | None


class DocumentOut(BaseModel):
    filename: str
    size: int


class ComplaintIn(BaseModel):
    parlour_id: DbId
    text: str = Field(min_length=10, max_length=500)


class ComplaintOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    parlour_id: int
    text: str
    category: str
    priority: str
    sentiment: str
    summary: str
    needs_review: bool


class SimilarOut(BaseModel):
    id: int
    score: float
    text: str
