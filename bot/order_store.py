import html
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bot.catalog import PRODUCTS
from bot.orders import Order, format_price

TENANT_ID = os.getenv("TENANT_ID", "default").strip() or "default"


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL,
            username TEXT NOT NULL, customer_name TEXT NOT NULL, phone TEXT NOT NULL,
            fulfillment TEXT NOT NULL, address TEXT NOT NULL, note TEXT NOT NULL,
            items_json TEXT NOT NULL, total INTEGER NOT NULL,
            sheet_synced INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    migrations = {
        "user_id": "INTEGER",
        "order_phone": "TEXT NOT NULL DEFAULT ''",
        "status": "TEXT NOT NULL DEFAULT 'new'",
        "tenant_id": "TEXT NOT NULL DEFAULT 'default'",
        "idempotency_key": "TEXT",
        "sheet_synced": "INTEGER NOT NULL DEFAULT 0",
        "payment_method": "TEXT NOT NULL DEFAULT 'on_receipt'",
        "payment_status": "TEXT NOT NULL DEFAULT 'unpaid'",
        "lat": "REAL",
        "lng": "REAL",
        "courier_id": "INTEGER",
        "loyalty_reward": "INTEGER NOT NULL DEFAULT 0",
    }
    columns = {row[1] for row in connection.execute("PRAGMA table_info(orders)")}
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
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT NOT NULL,
            phone TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'customer',
            language TEXT NOT NULL DEFAULT 'uz',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tenant_id, phone)
        );
        CREATE TABLE IF NOT EXISTS telegram_links (
            telegram_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL,
            linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(tenant_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS products (
            tenant_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            name TEXT NOT NULL,
            price INTEGER NOT NULL CHECK(price > 0),
            description TEXT NOT NULL DEFAULT '',
            photo_file_id TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            is_available INTEGER NOT NULL DEFAULT 1,
            created_by INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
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
        );
        CREATE TABLE IF NOT EXISTS blocked_broadcast_users (
            tenant_id TEXT NOT NULL, telegram_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(tenant_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS loyalty_reward_claims (
            tenant_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            milestone INTEGER NOT NULL, order_id TEXT NOT NULL,
            PRIMARY KEY(tenant_id, user_id, milestone),
            UNIQUE(tenant_id, order_id)
        );"""
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS app_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
    if "language" not in user_columns:
        connection.execute("ALTER TABLE users ADD COLUMN language TEXT NOT NULL DEFAULT 'uz'")
    product_columns = {row[1] for row in connection.execute("PRAGMA table_info(products)")}
    if "is_available" not in product_columns:
        connection.execute(
            "ALTER TABLE products ADD COLUMN is_available INTEGER NOT NULL DEFAULT 1"
        )
    catalog_rows = [
        (TENANT_ID, key, value["name"], value["price"], value["description"], value["image"])
        for key, value in PRODUCTS.items()
    ]
    connection.executemany(
        "INSERT OR IGNORE INTO products (tenant_id, product_id, name, price, description, photo_file_id) VALUES (?, ?, ?, ?, ?, ?)",
        catalog_rows,
    )
    catalog_migration = "somsa_catalog_restore_v2"
    migration_applied = connection.execute(
        "SELECT 1 FROM app_migrations WHERE migration_id = ?",
        (catalog_migration,),
    ).fetchone()
    if migration_applied is None:
        connection.execute(
            "UPDATE products SET is_active = 1 WHERE tenant_id = ? AND created_by IS NULL AND product_id IN ('go-shtli', 'tandir', 'tovuqli', 'qovoqli', 'kartoshkali', 'kokatli')",
            (TENANT_ID,),
        )
        connection.execute(
            "UPDATE products SET is_active = 0 WHERE tenant_id = ? AND created_by IS NULL AND product_id IN ('espresso', 'americano', 'cappuccino', 'latte', 'iced-latte', 'raf')",
            (TENANT_ID,),
        )
        connection.execute(
            "INSERT INTO app_migrations (migration_id) VALUES (?)",
            (catalog_migration,),
        )
    connection.executemany(
        "UPDATE products SET description = CASE WHEN description = '' THEN ? ELSE description END, photo_file_id = CASE WHEN photo_file_id = '' THEN ? ELSE photo_file_id END WHERE tenant_id = ? AND product_id = ? AND created_by IS NULL",
        [(row[4], row[5], TENANT_ID, row[1]) for row in catalog_rows],
    )


def _admin_ids() -> set[str]:
    values = [os.getenv("ADMIN_IDS", ""), os.getenv("ADMIN_CHAT_ID", "")]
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
            """SELECT u.id, u.phone, u.name, u.role, u.language FROM users u
               JOIN telegram_links l ON l.user_id = u.id
               WHERE l.telegram_id = ? AND l.tenant_id = ?""",
            (telegram_id, TENANT_ID),
        ).fetchone()
        return dict(row) if row else None


def link_customer_phone(database_path: Path, telegram_id: int, phone: str) -> dict[str, object]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT id, phone, name, role FROM users WHERE tenant_id = ? AND phone = ?",
            (TENANT_ID, phone),
        ).fetchone()
        if row is None:
            role = "admin" if str(telegram_id) in _admin_ids() else "customer"
            cursor = connection.execute(
                "INSERT INTO users (tenant_id, phone, role) VALUES (?, ?, ?)",
                (TENANT_ID, phone, role),
            )
            user_id = cursor.lastrowid
            if user_id is None:
                raise sqlite3.DatabaseError("Customer ID was not generated.")
            name = ""
        else:
            user_id = int(row["id"])
            name = str(row["name"])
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
        role = "admin" if str(telegram_id) in _admin_ids() else (
            str(row["role"]) if row else "customer"
        )
        return {"id": user_id, "phone": phone, "name": name, "role": role}


def set_customer_name(database_path: Path, telegram_id: int, name: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            """UPDATE users SET name = ? WHERE id = (
                 SELECT user_id FROM telegram_links WHERE telegram_id = ? AND tenant_id = ?
               )""",
            (name, telegram_id, TENANT_ID),
        )


def register_customer_from_webapp(
    database_path: Path, telegram_id: int, phone: str, name: str
) -> dict[str, object] | None:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 100:
        return None
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection:
        ensure_schema(connection)
        connection.commit()
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")
        try:
            linked = connection.execute(
                "SELECT u.id, u.phone, u.name, u.role, u.language FROM users u JOIN telegram_links l ON l.user_id = u.id WHERE l.telegram_id = ? AND l.tenant_id = ?",
                (telegram_id, TENANT_ID),
            ).fetchone()
            if linked:
                if not str(linked["name"]).strip():
                    connection.execute(
                        "UPDATE users SET name = ? WHERE id = ?",
                        (clean_name, linked["id"]),
                    )
                connection.commit()
                profile = dict(linked)
                profile["name"] = str(linked["name"]).strip() or clean_name
                return profile

            user = connection.execute(
                "SELECT id, role FROM users WHERE tenant_id = ? AND phone = ?",
                (TENANT_ID, phone),
            ).fetchone()
            if user:
                owner = connection.execute(
                    "SELECT 1 FROM telegram_links WHERE tenant_id = ? AND user_id = ? LIMIT 1",
                    (TENANT_ID, user["id"]),
                ).fetchone()
                if owner:
                    connection.rollback()
                    return None
                user_id = int(user["id"])
                role = str(user["role"])
                connection.execute(
                    "UPDATE users SET name = ? WHERE id = ?",
                    (clean_name, user_id),
                )
            else:
                role = "admin" if str(telegram_id) in _admin_ids() else "customer"
                cursor = connection.execute(
                    "INSERT INTO users (tenant_id, phone, name, role) VALUES (?, ?, ?, ?)",
                    (TENANT_ID, phone, clean_name, role),
                )
                inserted_id = cursor.lastrowid
                if inserted_id is None:
                    raise sqlite3.DatabaseError("Customer ID was not generated.")
                user_id = int(inserted_id)
            connection.execute(
                "INSERT INTO telegram_links (telegram_id, user_id, tenant_id) VALUES (?, ?, ?)",
                (telegram_id, user_id, TENANT_ID),
            )
            connection.commit()
            return {
                "id": user_id,
                "phone": phone,
                "name": clean_name,
                "role": role,
                "language": "uz",
            }
        except Exception:
            connection.rollback()
            raise


def set_customer_language(database_path: Path, telegram_id: int, language: str) -> bool:
    if language not in {"uz", "ru"}:
        return False
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            "UPDATE users SET language = ? WHERE id = (SELECT user_id FROM telegram_links WHERE telegram_id = ? AND tenant_id = ?)",
            (language, telegram_id, TENANT_ID),
        )
        return cursor.rowcount == 1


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


def get_products(
    database_path: Path, *, active_only: bool = True, available_only: bool = True
) -> dict[str, dict[str, object]]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        query = "SELECT product_id, name, price, description, photo_file_id, is_available FROM products WHERE tenant_id = ?"
        if active_only:
            query += " AND is_active = 1"
        if available_only:
            query += " AND is_available = 1"
        rows = connection.execute(query + " ORDER BY created_at, product_id", (TENANT_ID,))
        return {
            str(row[0]): {"name": str(row[1]), "price": int(row[2]), "description": str(row[3]), "photo_file_id": str(row[4]), "is_available": bool(row[5])}
            for row in rows
        }


def create_product(database_path: Path, name: str, price: int, description: str, photo_file_id: str, created_by: int) -> str:
    product_id = uuid.uuid4().hex[:12]
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            """INSERT INTO products (tenant_id, product_id, name, price, description, photo_file_id, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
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


def set_product_availability(database_path: Path, product_id: str, available: bool) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        cursor = connection.execute(
            "UPDATE products SET is_available = ?, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND product_id = ? AND is_active = 1",
            (int(available), TENANT_ID, product_id),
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
            "SELECT order_id, total, status, created_at, items_json, order_phone, fulfillment, address, note, payment_method, payment_status, loyalty_reward FROM orders WHERE tenant_id = ? AND user_id = ? AND order_id = ?",
            (TENANT_ID, user_id, order_id),
        ).fetchone()
        return dict(row) if row else None


def get_latest_customer_order(database_path: Path, user_id: int) -> dict[str, object] | None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT order_id, items_json, created_at FROM orders WHERE tenant_id = ? AND user_id = ? AND status != 'cancelled' ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (TENANT_ID, user_id),
        ).fetchone()
        return dict(row) if row else None


def is_loyalty_reward_order(database_path: Path, order_id: str) -> bool:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        row = connection.execute(
            "SELECT loyalty_reward FROM orders WHERE tenant_id = ? AND order_id = ?",
            (TENANT_ID, order_id),
        ).fetchone()
        return bool(row and row[0])


def list_broadcast_recipients(database_path: Path) -> list[int]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        return [int(row[0]) for row in connection.execute(
            """SELECT DISTINCT l.telegram_id FROM telegram_links l
               JOIN users u ON u.id = l.user_id AND u.tenant_id = l.tenant_id
               LEFT JOIN blocked_broadcast_users b
                 ON b.tenant_id = l.tenant_id AND b.telegram_id = l.telegram_id
               WHERE l.tenant_id = ? AND u.role = 'customer' AND b.telegram_id IS NULL
               ORDER BY l.telegram_id""",
            (TENANT_ID,),
        )]


def mark_broadcast_blocked(database_path: Path, telegram_id: int) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.execute(
            "INSERT OR IGNORE INTO blocked_broadcast_users (tenant_id, telegram_id) VALUES (?, ?)",
            (TENANT_ID, telegram_id),
        )


def get_daily_statistics(database_path: Path, day: str) -> dict[str, object]:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        rows = connection.execute(
            "SELECT total, user_id, telegram_id, items_json FROM orders WHERE tenant_id = ? AND status = 'delivered' AND substr(created_at, 1, 10) = ?",
            (TENANT_ID, day),
        ).fetchall()
    product_totals: dict[str, int] = {}
    customer_ids: set[int] = set()
    revenue = 0
    for total, user_id, telegram_id, items_json in rows:
        revenue += int(total)
        customer_ids.add(int(user_id if user_id is not None else telegram_id))
        try:
            items: object = json.loads(str(items_json))
        except (TypeError, json.JSONDecodeError):
            items = []
        if isinstance(items, list):
            for raw_item in items:
                if not isinstance(raw_item, dict):
                    continue
                item = cast(dict[str, Any], raw_item)
                name = str(item.get("name", ""))
                quantity = item.get("quantity", 0)
                if name and isinstance(quantity, int) and not isinstance(quantity, bool):
                    product_totals[name] = product_totals.get(name, 0) + quantity
    top_product = max(product_totals, key=lambda name: product_totals[name]) if product_totals else ""
    return {
        "revenue": revenue,
        "orders": len(rows),
        "customers": len(customer_ids),
        "top_product": top_product,
        "top_product_quantity": product_totals.get(top_product, 0),
    }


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
        if status == "cancelled":
            connection.execute(
                "DELETE FROM loyalty_reward_claims WHERE tenant_id = ? AND order_id = ?",
                (TENANT_ID, order_id),
            )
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
        insert_cursor = connection.execute(
            """INSERT OR IGNORE INTO orders (
                order_id, telegram_id, username, customer_name, phone,
                fulfillment, address, note, items_json, total, user_id,
                order_phone, tenant_id, idempotency_key, payment_method,
                payment_status, lat, lng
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
                user_id,
                order.phone,
                TENANT_ID,
                idempotency_key,
                order.payment_method,
                "unpaid",
                order.lat,
                order.lng,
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
        if insert_cursor.rowcount == 1 and user_id is not None:
            completed = connection.execute(
                "SELECT COUNT(*) FROM orders WHERE tenant_id = ? AND user_id = ? AND status = 'delivered'",
                (TENANT_ID, user_id),
            ).fetchone()[0]
            if int(completed) % 10 == 9:
                milestone = int(completed) + 1
                claim = connection.execute(
                    "INSERT OR IGNORE INTO loyalty_reward_claims (tenant_id, user_id, milestone, order_id) VALUES (?, ?, ?, ?)",
                    (TENANT_ID, user_id, milestone, order_id),
                )
                if claim.rowcount == 1:
                    connection.execute(
                        "UPDATE orders SET total = 0, payment_method = 'on_receipt', payment_status = 'paid', loyalty_reward = 1 WHERE tenant_id = ? AND order_id = ?",
                        (TENANT_ID, order_id),
                    )
    return order_id


def format_order(order_id: str, order: Order, telegram_id: int) -> str:
    items = "\n".join(
        f"• {html.escape(line.name)} × {line.quantity} = "
        f"{format_price(line.unit_price * line.quantity)} so'm"
        for line in order.lines
    )
    fulfillment = "Yetkazib berish" if order.fulfillment == "delivery" else "Olib ketish"
    try:
        timezone = ZoneInfo(os.getenv("BUSINESS_TIMEZONE", "Asia/Tashkent"))
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("Asia/Tashkent")
    payment = {"on_receipt": "Qabul qilganda", "telegram": "Telegram", "click": "Click"}.get(
        order.payment_method, order.payment_method
    )
    details = [
        f"🥟 <b>Yangi buyurtma #{order_id}</b>",
        f"Sana/vaqt: {datetime.now(timezone).strftime('%Y-%m-%d %H:%M:%S %Z')}",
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
    details.extend(["", items, "", f"<b>Jami: {format_price(order.total)} so'm</b>"])
    if order.loyalty_reward:
        details.append("🎁 Har 10-buyurtma bonusi: bepul")
    return "\n".join(details)