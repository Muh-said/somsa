import html
import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import TypedDict

from bot.orders import Order


class PaymentStatusOrder(TypedDict):
    order_id: str
    telegram_id: int
    total: int
    payment_status: str


SCHEMA = """CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    telegram_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    fulfillment TEXT NOT NULL,
    address TEXT NOT NULL,
    note TEXT NOT NULL,
    items_json TEXT NOT NULL,
    total INTEGER NOT NULL,
    sheet_synced INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)"""
MIGRATIONS = {
    "sheet_synced": "INTEGER NOT NULL DEFAULT 0",
    "payment_method": "TEXT NOT NULL DEFAULT 'on_receipt'",
    "payment_status": "TEXT NOT NULL DEFAULT 'unpaid'",
    "sheet_payment": "TEXT NOT NULL DEFAULT ''",
}


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(orders)")}
    for column, definition in MIGRATIONS.items():
        if column not in columns:
            connection.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")


def save_order(
    order: Order,
    telegram_id: int,
    username: str,
    database_path: Path,
) -> str:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    order_id = uuid.uuid4().hex[:8].upper()
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            """INSERT INTO orders (
                order_id, telegram_id, username, customer_name, phone,
                fulfillment, address, note, items_json, total, payment_method
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                order_id,
                telegram_id,
                username,
                order.customer_name,
                order.phone,
                order.fulfillment,
                order.address,
                order.note,
                json.dumps([line.__dict__ for line in order.lines], ensure_ascii=False),
                order.total,
                order.payment_method,
            ),
        )
    return order_id


def set_payment_status(
    database_path: Path, order_id: str, status: str
) -> PaymentStatusOrder | None:
    """Update payment status; return the order row (telegram_id, total, ...) or None."""
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        cursor = connection.execute(
            "UPDATE orders SET payment_status = ? WHERE order_id = ? AND payment_method = 'click'",
            (status, order_id),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            "SELECT order_id, telegram_id, total, payment_status FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "order_id": str(row["order_id"]),
            "telegram_id": int(row["telegram_id"]),
            "total": int(row["total"]),
            "payment_status": str(row["payment_status"]),
        }


PAYMENT_LABELS = {
    ("on_receipt", "unpaid"): "Qabul qilganda",
    ("on_receipt", "paid"): "Qabul qilganda (to'langan)",
    ("click", "unpaid"): "Click - kutilmoqda",
    ("click", "paid"): "Click - to'langan",
    ("click", "cancelled"): "Click - bekor qilingan",
}


def payment_label(method: str, status: str) -> str:
    return PAYMENT_LABELS.get((method, status), f"{method} - {status}")


def format_order(order_id: str, order: Order, telegram_id: int) -> str:
    items = "\n".join(
        f"• {html.escape(line.name)} × {line.quantity} = "
        f"{line.unit_price * line.quantity:,} so'm"
        for line in order.lines
    )
    payment = payment_label(order.payment_method, "unpaid")
    fulfillment = "Yetkazib berish" if order.fulfillment == "delivery" else "Olib ketish"
    details = [
        f"🥟 <b>Yangi buyurtma #{order_id}</b>",
        f"Mijoz: {html.escape(order.customer_name)}",
        f"Telefon: {html.escape(order.phone)}",
        f"Telegram ID: <code>{telegram_id}</code>",
        f"Turi: {fulfillment}",
        f"To'lov: {payment}",
    ]
    if order.address:
        details.append(f"Manzil: {html.escape(order.address)}")
    if order.note:
        details.append(f"Izoh: {html.escape(order.note)}")
    details.extend(["", items, "", f"<b>Jami: {order.total:,} so'm</b>"])
    return "\n".join(details)