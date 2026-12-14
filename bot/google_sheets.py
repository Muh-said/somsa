import asyncio
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
TASHKENT = ZoneInfo("Asia/Tashkent")
logger = logging.getLogger(__name__)
_sync_lock = asyncio.Lock()
REPORT_HEADERS = {
    "Kunlik hisobot": [
        "Buyurtma ID",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
    ],
    "Haftalik hisobot": [
        "Buyurtma ID",
        "Hafta",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
    ],
    "Oylik hisobot": [
        "Buyurtma ID",
        "Oy",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
    ],
}


class GoogleSheetsConfigurationError(ValueError):
    pass


def build_report_rows(order: dict[str, Any]) -> dict[str, list[str | int]]:
    created_at = datetime.strptime(
        order["created_at"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=timezone.utc).astimezone(TASHKENT)
    week = created_at.isocalendar()
    order_id = str(order["order_id"])
    timestamp = created_at.strftime("%d.%m.%Y %H:%M:%S")
    common = [order_id, timestamp, int(order["total"]), order["customer_name"], order["phone"]]
    return {
        "Kunlik hisobot": common,
        "Haftalik hisobot": [order_id, f"{week.year}-W{week.week:02d}", *common[1:]],
        "Oylik hisobot": [order_id, created_at.strftime("%Y-%m"), *common[1:]],
    }


def _create_session(
    service_account_json: str, credentials_path: str
) -> AuthorizedSession:
    try:
        if service_account_json:
            service_account_info = json.loads(service_account_json)
            credentials = Credentials.from_service_account_info(
                service_account_info, scopes=SCOPES
            )
        elif credentials_path:
            credentials = Credentials.from_service_account_file(
                credentials_path, scopes=SCOPES
            )
        else:
            raise GoogleSheetsConfigurationError(
                "Google service account sozlanmagan; GOOGLE_SERVICE_ACCOUNT_JSON yoki GOOGLE_APPLICATION_CREDENTIALS kerak."
            )
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise GoogleSheetsConfigurationError(
            "Google service account sozlamasi yaroqsiz."
        ) from exc
    return AuthorizedSession(credentials)


def _request(
    session: Any,
    spreadsheet_id: str,
    method: str,
    path: str = "",
    *,
    payload: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = session.request(
        method,
        f"{SHEETS_API}/{quote(spreadsheet_id, safe='')}{path}",
        json=payload,
        params=params,
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def _ensure_report_tabs(session: Any, spreadsheet_id: str) -> None:
    metadata = _request(
        session,
        spreadsheet_id,
        "GET",
        "?fields=sheets.properties.title",
    )
    existing = {
        sheet["properties"]["title"] for sheet in metadata.get("sheets", [])
    }
    missing = [title for title in REPORT_HEADERS if title not in existing]
    if missing:
        _request(
            session,
            spreadsheet_id,
            "POST",
            ":batchUpdate",
            payload={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": title,
                                "gridProperties": {
                                    "rowCount": 1000,
                                    "columnCount": len(REPORT_HEADERS[title]),
                                },
                            }
                        }
                    }
                    for title in missing
                ]
            },
        )


def _range_path(title: str) -> str:
    last_column = chr(ord("A") + len(REPORT_HEADERS[title]) - 1)
    cell_range = f"'{title}'!A:{last_column}"
    return f"/values/{quote(cell_range, safe='')}"


def _append_row(
    session: Any, spreadsheet_id: str, title: str, row: list[str | int]
) -> None:
    _request(
        session,
        spreadsheet_id,
        "POST",
        f"{_range_path(title)}:append",
        payload={"values": [row]},
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
    )


def _mark_synced(database_path: Path, order_id: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            "UPDATE orders SET sheet_synced = 1 WHERE order_id = ?", (order_id,)
        )


def sync_pending_orders(
    database_path: Path,
    spreadsheet_id: str,
    service_account_json: str = "",
    credentials_path: str = "",
    session: Any | None = None,
) -> int:
    if not spreadsheet_id:
        return 0
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        pending = [dict(row) for row in connection.execute(
            "SELECT order_id, customer_name, phone, total, created_at "
            "FROM orders WHERE sheet_synced = 0 ORDER BY created_at, order_id"
        )]
    if not pending:
        return 0

    active_session = session or _create_session(service_account_json, credentials_path)
    _ensure_report_tabs(active_session, spreadsheet_id)
    existing_ids: dict[str, set[str]] = {}
    for title, headers in REPORT_HEADERS.items():
        values = _request(
            active_session,
            spreadsheet_id,
            "GET",
            _range_path(title),
        ).get("values", [])
        if not values:
            _append_row(active_session, spreadsheet_id, title, headers)
            values = [headers]
        existing_ids[title] = {
            str(row[0]) for row in values[1:] if row and row[0]
        }

    synced = 0
    for order in pending:
        rows = build_report_rows(order)
        for title, row in rows.items():
            order_id = str(order["order_id"])
            if order_id not in existing_ids[title]:
                _append_row(active_session, spreadsheet_id, title, row)
                existing_ids[title].add(order_id)
        _mark_synced(database_path, str(order["order_id"]))
        synced += 1
    return synced


async def sync_order_reports(database_path: Path) -> int:
    spreadsheet_id = os.getenv("SHEET_ID", "").strip()
    if not spreadsheet_id:
        return 0
    service_account_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    credentials_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not service_account_json and not credentials_path:
        return 0
    async with _sync_lock:
        try:
            return await asyncio.to_thread(
                sync_pending_orders,
                database_path,
                spreadsheet_id,
                service_account_json,
                credentials_path,
            )
        except Exception:
            logger.exception(
                "Google Sheets hisobotiga buyurtma yozilmadi; keyin qayta uriniladi"
            )
            return 0


async def retry_pending_order_reports(database_path: Path) -> None:
    while True:
        if database_path.exists():
            await sync_order_reports(database_path)
        await asyncio.sleep(60)