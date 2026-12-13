import html
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import TypedDict, cast

from bot.catalog import PRODUCTS
from bot.orders import Order

TENANT_ID = os.getenv("TENANT_ID", "default").strip() or "default"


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
    migrations = {
        **MIGRATIONS,
        "user_id": "INTEGER",
        "order_phone": "TEXT NOT NULL DEFAULT ''",
        "status": "TEXT NOT NULL DEFAULT 'new'",
        "tenant_id": "TEXT NOT NULL DEFAULT 'default'",
        "idempotency_key": "TEXT",
        "lat": "REAL",
        "lng": "REAL",
        "courier_id": "INTEGER",
    }
    for column, definition in migrations.items():
        if column not in columns:
            connection.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
    connection.execute(
        "UPDATE orders SET tenant_id = ? WHERE tenant_id = 'default'",
        (TENANT_ID,),
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_idempotency ON orders(tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    connection.executescript(
        """CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL,
            phone TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'customer',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tenant_id, phone)
        );
        CREATE TABLE IF NOT EXISTS telegram_links (
            telegram_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL, linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(tenant_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS products (
            tenant_id TEXT NOT NULL, product_id TEXT NOT NULL, name TEXT NOT NULL,
            price INTEGER NOT NULL CHECK(price > 0), description TEXT NOT NULL DEFAULT '',
            photo_file_id TEXT NOT NULL DEFAULT '', is_active INTEGER NOT NULL DEFAULT 1,
            created_by INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(tenant_id, product_id)
        );
        CREATE TABLE IF NOT EXISTS onboarding_attempts (
            tenant_id TEXT NOT NULL, telegram_id INTEGER NOT NULL,
            window_started REAL NOT NULL, attempts INTEGER NOT NULL,
            PRIMARY KEY(tenant_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS courier_members (
            tenant_id TEXT NOT NULL, telegram_id INTEGER NOT NULL,
            added_by INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(tenant_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS saved_addresses (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL,
            user_id INTEGER NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL,
            address_text TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL,
            order_id TEXT NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL,
            amount INTEGER NOT NULL, currency TEXT NOT NULL,
            external_id TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tenant_id, provider, external_id)
        );"""
    )
    connection.executemany(
        "INSERT OR IGNORE INTO products (tenant_id, product_id, name, price) VALUES (?, ?, ?, ?)",
        [(TENANT_ID, key, value["name"], value["price"]) for key, value in PRODUCTS.items()],
    )


def _admin_ids() -> set[str]:
    values = [os.getenv("ADMIN_IDS", "")]
    return {value.strip() for group in values for value in group.split(",") if value.strip()}


def is_admin(database_path: Path, telegram_id: int) -> bool:
    if str(telegram_id) in _admin_ids():
        return True
    customer = get_customer_by_telegram(database_path, telegram_id)
    return bool(customer and customer["role"] == "admin")


def get_customer_by_telegram(database_path: Path, telegram_id: int) -> dict[str, object] | None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT u.id, u.phone, u.name, u.role FROM users u JOIN telegram_links l ON l.user_id = u.id WHERE l.telegram_id = ? AND l.tenant_id = ?",
            (telegram_id, TENANT_ID),
        ).fetchone()
        return dict(row) if row else None


def link_customer_phone(database_path: Path, telegram_id: int, phone: str) -> dict[str, object]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT id, name, role FROM users WHERE tenant_id = ? AND phone = ?", (TENANT_ID, phone)
        ).fetchone()
        if row is None:
            role = "admin" if str(telegram_id) in _admin_ids() else "customer"
            inserted_id = connection.execute(
                "INSERT INTO users (tenant_id, phone, role) VALUES (?, ?, ?)",
                (TENANT_ID, phone, role),
            ).lastrowid
            user_id = cast(int, inserted_id)
            name = ""
        else:
            user_id, name = int(row["id"]), str(row["name"])
        connection.execute(
            "DELETE FROM telegram_links WHERE tenant_id = ? AND (user_id = ? OR telegram_id = ?)",
            (TENANT_ID, user_id, telegram_id),
        )
        connection.execute(
            "INSERT INTO telegram_links (telegram_id, user_id, tenant_id) VALUES (?, ?, ?)",
            (telegram_id, user_id, TENANT_ID),
        )
        connection.execute(
            "DELETE FROM onboarding_attempts WHERE tenant_id = ? AND telegram_id = ?",
            (TENANT_ID, telegram_id),
        )
        for order_id, previous_phone in connection.execute(
            "SELECT order_id, phone FROM orders WHERE tenant_id = ? AND user_id IS NULL",
            (TENANT_ID,),
        ):
            digits = re.sub(r"\D", "", str(previous_phone))
            normalized = f"+{digits}" if len(digits) == 12 and digits.startswith("998") else ""
            if normalized == phone:
                connection.execute(
                    "UPDATE orders SET user_id = ?, order_phone = ? WHERE order_id = ?",
                    (user_id, normalized, order_id),
                )
        role = "admin" if str(telegram_id) in _admin_ids() else (str(row["role"]) if row else "customer")
        return {"id": user_id, "phone": phone, "name": name, "role": role}


def set_customer_name(database_path: Path, telegram_id: int, name: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            "UPDATE users SET name = ? WHERE id = (SELECT user_id FROM telegram_links WHERE telegram_id = ? AND tenant_id = ?)",
            (name, telegram_id, TENANT_ID),
        )


def record_onboarding_attempt(database_path: Path, telegram_id: int) -> bool:
    now = time.time()
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        row = connection.execute(
            "SELECT window_started, attempts FROM onboarding_attempts WHERE tenant_id = ? AND telegram_id = ?",
            (TENANT_ID, telegram_id),
        ).fetchone()
        if row is None or now - float(row[0]) >= 600:
            connection.execute(
                "INSERT OR REPLACE INTO onboarding_attempts VALUES (?, ?, ?, 1)",
                (TENANT_ID, telegram_id, now),
            )
            return True
        if int(row[1]) >= 5:
            return False
        connection.execute(
            "UPDATE onboarding_attempts SET attempts = attempts + 1 WHERE tenant_id = ? AND telegram_id = ?",
            (TENANT_ID, telegram_id),
        )
        return True


def get_products(database_path: Path, *, active_only: bool = True) -> dict[str, dict[str, object]]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        query = "SELECT product_id, name, price, description, photo_file_id FROM products WHERE tenant_id = ?"
        if active_only:
            query += " AND is_active = 1"
        return {
            str(row[0]): {"name": str(row[1]), "price": int(row[2]), "description": str(row[3]), "photo_file_id": str(row[4])}
            for row in connection.execute(query + " ORDER BY created_at, product_id", (TENANT_ID,))
        }


def create_product(database_path: Path, name: str, price: int, description: str, photo_file_id: str, created_by: int) -> str:
    product_id = uuid.uuid4().hex[:12]
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            "INSERT INTO products (tenant_id, product_id, name, price, description, photo_file_id, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (TENANT_ID, product_id, name, price, description, photo_file_id, created_by),
        )
    return product_id


def update_product(database_path: Path, product_id: str, field: str, value: str | int) -> bool:
    if field not in {"name", "price", "description", "photo_file_id"}:
        return False
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            f"UPDATE products SET {field} = ?, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND product_id = ? AND is_active = 1",
            (value, TENANT_ID, product_id),
        )
        return cursor.rowcount == 1


def deactivate_product(database_path: Path, product_id: str) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            "UPDATE products SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND product_id = ? AND is_active = 1",
            (TENANT_ID, product_id),
        )
        return cursor.rowcount == 1


def list_customer_orders(database_path: Path, user_id: int, page: int = 0) -> list[dict[str, object]]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            "SELECT order_id, total, status, created_at FROM orders WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT 5 OFFSET ?",
            (TENANT_ID, user_id, max(page, 0) * 5),
        )]


def get_customer_order(database_path: Path, user_id: int, order_id: str) -> dict[str, object] | None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT order_id, total, status, created_at, items_json, order_phone, fulfillment, address, note, payment_method, payment_status FROM orders WHERE tenant_id = ? AND user_id = ? AND order_id = ?",
            (TENANT_ID, user_id, order_id),
        ).fetchone()
        return dict(row) if row else None


def add_courier(database_path: Path, identifier: str, added_by: int) -> int | None:
    value = identifier.strip()
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        if value.isdecimal():
            telegram_id = int(value)
        else:
            digits = re.sub(r"\D", "", value)
            if len(digits) == 9:
                digits = "998" + digits
            phone = f"+{digits}"
            row = connection.execute(
                "SELECT l.telegram_id FROM users u JOIN telegram_links l ON l.user_id = u.id WHERE u.tenant_id = ? AND u.phone = ? AND l.tenant_id = ?",
                (TENANT_ID, phone, TENANT_ID),
            ).fetchone()
            if row is None:
                return None
            telegram_id = int(row[0])
        connection.execute(
            "INSERT OR IGNORE INTO courier_members (tenant_id, telegram_id, added_by) VALUES (?, ?, ?)",
            (TENANT_ID, telegram_id, added_by),
        )
        connection.execute(
            "UPDATE users SET role = 'courier' WHERE id = (SELECT user_id FROM telegram_links WHERE tenant_id = ? AND telegram_id = ?) AND role != 'admin'",
            (TENANT_ID, telegram_id),
        )
        return telegram_id


def remove_courier(database_path: Path, telegram_id: int) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            "DELETE FROM courier_members WHERE tenant_id = ? AND telegram_id = ?",
            (TENANT_ID, telegram_id),
        )
        connection.execute(
            "UPDATE users SET role = 'customer' WHERE id = (SELECT user_id FROM telegram_links WHERE tenant_id = ? AND telegram_id = ?) AND role = 'courier'",
            (TENANT_ID, telegram_id),
        )
        return cursor.rowcount == 1


def is_courier(database_path: Path, telegram_id: int) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        return connection.execute(
            "SELECT 1 FROM courier_members WHERE tenant_id = ? AND telegram_id = ?",
            (TENANT_ID, telegram_id),
        ).fetchone() is not None


def list_couriers(database_path: Path) -> list[dict[str, object]]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            """SELECT c.telegram_id, COALESCE(u.name, '') AS name, COALESCE(u.phone, '') AS phone
               FROM courier_members c
               LEFT JOIN telegram_links l ON l.tenant_id = c.tenant_id AND l.telegram_id = c.telegram_id
               LEFT JOIN users u ON u.id = l.user_id AND u.tenant_id = c.tenant_id
               WHERE c.tenant_id = ? ORDER BY c.created_at""",
            (TENANT_ID,),
        )]


def list_available_delivery_orders(database_path: Path) -> list[dict[str, object]]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            """SELECT order_id, customer_name, order_phone, address, lat, lng, total,
                      items_json, status, payment_method, payment_status, note
               FROM orders WHERE tenant_id = ? AND fulfillment = 'delivery'
                 AND courier_id IS NULL AND status IN ('new', 'confirmed', 'preparing', 'ready')
               ORDER BY created_at, order_id""",
            (TENANT_ID,),
        )]


def list_courier_delivery_orders(database_path: Path, telegram_id: int) -> list[dict[str, object]]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            """SELECT order_id, customer_name, order_phone, address, lat, lng, total,
                      items_json, status, payment_method, payment_status, note
               FROM orders WHERE tenant_id = ? AND courier_id = ?
                 AND status NOT IN ('delivered', 'cancelled') ORDER BY created_at""",
            (TENANT_ID, telegram_id),
        )]


def claim_delivery_order(database_path: Path, order_id: str, telegram_id: int) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            """UPDATE orders SET courier_id = ? WHERE tenant_id = ? AND order_id = ?
                 AND fulfillment = 'delivery' AND courier_id IS NULL
                 AND status IN ('new', 'confirmed', 'preparing', 'ready')""",
            (telegram_id, TENANT_ID, order_id),
        )
        return cursor.rowcount == 1


STATUS_TRANSITIONS = {
    "confirmed": {"new"},
    "preparing": {"confirmed"},
    "ready": {"confirmed", "preparing"},
    "on_the_way": {"confirmed", "preparing", "ready"},
    "delivered": {"on_the_way", "ready"},
    "cancelled": {"new", "confirmed", "preparing", "ready"},
}


def transition_order_status(database_path: Path, order_id: str, status: str) -> dict[str, object] | None:
    allowed_from = STATUS_TRANSITIONS.get(status)
    if not allowed_from:
        return None
    placeholders = ",".join("?" for _ in allowed_from)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            f"UPDATE orders SET status = ? WHERE tenant_id = ? AND order_id = ? AND status IN ({placeholders})",
            (status, TENANT_ID, order_id, *sorted(allowed_from)),
        )
        if cursor.rowcount != 1:
            return None
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """SELECT o.order_id, o.user_id, o.telegram_id, o.status, o.fulfillment,
                      o.courier_id, COALESCE(l.telegram_id, o.telegram_id) AS customer_telegram_id
               FROM orders o LEFT JOIN telegram_links l
                 ON l.tenant_id = o.tenant_id AND l.user_id = o.user_id
               WHERE o.tenant_id = ? AND o.order_id = ?""",
            (TENANT_ID, order_id),
        ).fetchone()
        return dict(row) if row else None


def get_delivery_order(database_path: Path, order_id: str) -> dict[str, object] | None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """SELECT o.*, COALESCE(l.telegram_id, o.telegram_id) AS customer_telegram_id
               FROM orders o LEFT JOIN telegram_links l
                 ON l.tenant_id = o.tenant_id AND l.user_id = o.user_id
               WHERE o.tenant_id = ? AND o.order_id = ?""",
            (TENANT_ID, order_id),
        ).fetchone()
        return dict(row) if row else None


def add_saved_address(
    database_path: Path, user_id: int, lat: float, lng: float, address_text: str, note: str = ""
) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            """INSERT INTO saved_addresses (tenant_id, user_id, lat, lng, address_text, note)
               SELECT ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (
                 SELECT 1 FROM saved_addresses WHERE tenant_id = ? AND user_id = ?
                   AND ABS(lat - ?) < 0.00001 AND ABS(lng - ?) < 0.00001
               )""",
            (TENANT_ID, user_id, lat, lng, address_text, note,
             TENANT_ID, user_id, lat, lng),
        )
        connection.execute(
            """DELETE FROM saved_addresses WHERE tenant_id = ? AND user_id = ?
                 AND id NOT IN (SELECT id FROM saved_addresses WHERE tenant_id = ? AND user_id = ?
                                ORDER BY created_at DESC, id DESC LIMIT 5)""",
            (TENANT_ID, user_id, TENANT_ID, user_id),
        )


def list_saved_addresses(database_path: Path, user_id: int) -> list[dict[str, object]]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            "SELECT id, lat, lng, address_text, note FROM saved_addresses WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC, id DESC LIMIT 5",
            (TENANT_ID, user_id),
        )]


def get_saved_address(database_path: Path, user_id: int, address_id: int) -> dict[str, object] | None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT id, lat, lng, address_text, note FROM saved_addresses WHERE tenant_id = ? AND user_id = ? AND id = ?",
            (TENANT_ID, user_id, address_id),
        ).fetchone()
        return dict(row) if row else None


def get_invoice_order(database_path: Path, order_id: str, telegram_id: int) -> dict[str, object] | None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """SELECT o.order_id, o.user_id, o.total, o.payment_method, o.payment_status, o.status,
                      l.telegram_id AS active_telegram_id
               FROM orders o JOIN telegram_links l ON l.user_id = o.user_id AND l.tenant_id = o.tenant_id
               WHERE o.tenant_id = ? AND o.order_id = ? AND l.telegram_id = ?""",
            (TENANT_ID, order_id, telegram_id),
        ).fetchone()
        return dict(row) if row else None


def mark_telegram_payment_paid(
    database_path: Path, order_id: str, telegram_id: int, amount: int,
    currency: str, expected_currency: str, minor_unit: int, external_id: str,
) -> dict[str, object] | None:
    if currency != expected_currency or not external_id or minor_unit <= 0:
        return None
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        order = connection.execute(
            """SELECT o.total FROM orders o JOIN telegram_links l
                 ON l.user_id = o.user_id AND l.tenant_id = o.tenant_id
               WHERE o.tenant_id = ? AND o.order_id = ? AND l.telegram_id = ?
                 AND o.payment_method = 'telegram' AND o.payment_status = 'unpaid'
                 AND o.status != 'cancelled'""",
            (TENANT_ID, order_id, telegram_id),
        ).fetchone()
        if order is None or amount != int(order["total"]) * minor_unit:
            return None
        cursor = connection.execute(
            "UPDATE orders SET payment_status = 'paid' WHERE tenant_id = ? AND order_id = ? AND payment_status = 'unpaid'",
            (TENANT_ID, order_id),
        )
        if cursor.rowcount != 1:
            return None
        try:
            connection.execute(
                "INSERT INTO payments (tenant_id, order_id, provider, status, amount, currency, external_id) VALUES (?, ?, 'telegram', 'paid', ?, ?, ?)",
                (TENANT_ID, order_id, amount, currency, external_id),
            )
        except sqlite3.IntegrityError:
            connection.rollback()
            return None
        result = connection.execute(
            "SELECT order_id, telegram_id, total, payment_status FROM orders WHERE tenant_id = ? AND order_id = ?",
            (TENANT_ID, order_id),
        ).fetchone()
        return dict(result) if result else None


def save_order(
    order: Order,
    telegram_id: int,
    username: str,
    database_path: Path,
    user_id: int | None = None,
    idempotency_key: str | None = None,
) -> str:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    order_id = uuid.uuid4().hex[:8].upper()
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        if user_id is None:
            row = connection.execute(
                "SELECT user_id FROM telegram_links WHERE telegram_id = ? AND tenant_id = ?",
                (telegram_id, TENANT_ID),
            ).fetchone()
            user_id = int(row[0]) if row else None
        serialized_items = json.dumps(
            [line.__dict__ for line in order.lines], ensure_ascii=False
        )
        connection.execute(
            """INSERT OR IGNORE INTO orders (
                order_id, telegram_id, username, customer_name, phone,
                fulfillment, address, note, items_json, total, payment_method,
                    user_id, order_phone, tenant_id, idempotency_key, lat, lng,
                    courier_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                order_id,
                telegram_id,
                username,
                order.customer_name,
                order.phone,
                order.fulfillment,
                order.address,
                order.note,
                serialized_items,
                order.total,
                order.payment_method,
                user_id,
                order.phone,
                TENANT_ID,
                idempotency_key,
                order.lat,
                order.lng,
                None,
            ),
        )
        if idempotency_key:
            existing = connection.execute(
                """SELECT order_id, customer_name, order_phone, fulfillment, address,
                          note, items_json, total, user_id, payment_method, lat, lng
                   FROM orders WHERE tenant_id = ? AND idempotency_key = ?""",
                (TENANT_ID, idempotency_key),
            ).fetchone()
            if existing:
                actual = tuple(existing[index] for index in range(1, 12))
                expected = (
                    order.customer_name, order.phone, order.fulfillment, order.address,
                    order.note, serialized_items, order.total, user_id,
                    order.payment_method, order.lat, order.lng,
                )
                if actual != expected:
                    raise ValueError("Idempotency key boshqa buyurtma ma'lumotlari bilan ishlatilgan.")
                order_id = str(existing[0])
    return order_id


def set_payment_status(
    database_path: Path, order_id: str, status: str
) -> PaymentStatusOrder | None:
    """Update payment status; return the order row (telegram_id, total, ...) or None."""
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        cursor = connection.execute(
            "UPDATE orders SET payment_status = ? WHERE tenant_id = ? AND order_id = ? AND payment_method = 'click' AND payment_status = 'unpaid' AND status != 'cancelled'",
            (status, TENANT_ID, order_id),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            """SELECT o.order_id, COALESCE(l.telegram_id, o.telegram_id) AS telegram_id,
                    o.total, o.payment_status FROM orders o LEFT JOIN telegram_links l
                ON l.tenant_id = o.tenant_id AND l.user_id = o.user_id
               WHERE o.tenant_id = ? AND o.order_id = ?""",
            (TENANT_ID, order_id),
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