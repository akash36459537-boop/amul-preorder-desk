"""The six tables. Money is whole INR stored as an integer."""
from datetime import date

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Parlour(Base):
    __tablename__ = "parlours"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    city: Mapped[str] = mapped_column(String(60), nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="parlour")
    orders: Mapped[list["Order"]] = relationship(back_populates="parlour")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('customer', 'parlour_manager', 'admin')", name="ck_user_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(80), nullable=False)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    parlour_id: Mapped[int | None] = mapped_column(ForeignKey("parlours.id"), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(100), nullable=False)

    orders: Mapped[list["Order"]] = relationship(back_populates="customer")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_inr > 0", name="ck_price_pos"),
        CheckConstraint("stock >= 0", name="ck_stock_nonneg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parlour_id: Mapped[int] = mapped_column(ForeignKey("parlours.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    price_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=False)

    parlour: Mapped["Parlour"] = relationship(back_populates="products")
    order_items: Mapped[list["OrderItem"]] = relationship(back_populates="product")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    parlour_id: Mapped[int] = mapped_column(ForeignKey("parlours.id"), nullable=False)
    pickup_slot: Mapped[str] = mapped_column(String(5), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    placed_on: Mapped[date] = mapped_column(Date, nullable=False)
    total_inr: Mapped[int] = mapped_column(Integer, nullable=False)

    customer: Mapped["User"] = relationship(back_populates="orders")
    parlour: Mapped["Parlour"] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.product_id"
    )


class OrderItem(Base):
    """Many-to-many junction between orders and products."""

    __tablename__ = "order_items"

    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_inr: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped["Order"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship(back_populates="order_items")


class Complaint(Base):
    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    parlour_id: Mapped[int] = mapped_column(ForeignKey("parlours.id"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    true_category: Mapped[str | None] = mapped_column(String(10), nullable=True)
    true_priority: Mapped[str | None] = mapped_column(String(2), nullable=True)
    created_on: Mapped[date] = mapped_column(Date, nullable=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    priority: Mapped[str] = mapped_column(String(2), nullable=False)
    sentiment: Mapped[str] = mapped_column(String(10), nullable=False)
    summary: Mapped[str] = mapped_column(String(200), nullable=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    embedding: Mapped[str] = mapped_column(Text, nullable=False)  # JSON list of floats
