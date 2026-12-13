import asyncio
import json
import logging
import os
import sqlite3
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from bot.order_store import ensure_schema, payment_label

SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
TASHKENT = ZoneInfo("Asia/Tashkent")
logger = logging.getLogger(__name__)
_sync_lock = asyncio.Lock()
_warned_missing_credentials = False
REPORT_HEADERS = {
    "Kunlik hisobot": [
        "Buyurtma ID",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
        "To'lov",
    ],
    "Haftalik hisobot": [
        "Buyurtma ID",
        "Hafta",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
        "To'lov",
    ],
    "Oylik hisobot": [
        "Buyurtma ID",
        "Oy",
        "Olingan vaqt",
        "Narxi (so'm)",
        "Mijoz ismi",
        "Telefon raqami",
        "To'lov",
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
    label = payment_label(
        order.get("payment_method", "on_receipt"),
        order.get("payment_status", "unpaid"),
    )
    common = [
        order_id,
        timestamp,
        int(order["total"]),
        order["customer_name"],
        order["phone"],
        label,
    ]
    return {
        "Kunlik hisobot": common,
        "Haftalik hisobot": [order_id, f"{week.year}-W{week.week:02d}", *common[1:]],
        "Oylik hisobot": [order_id, created_at.strftime("%Y-%m"), *common[1:]],
    }


def _create_session(service_account_json: str, credentials_path: str) -> Any:
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials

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
    cell_range = f"'{title}'!A:F"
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
        params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
    )


def _mark_synced(database_path: Path, order_id: str, label: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            "UPDATE orders SET sheet_synced = 1, sheet_payment = ? WHERE order_id = ?",
            (label, order_id),
        )


def _column_letter(index: int) -> str:
    return chr(ord("A") + index)


def _update_cell(
    session: Any, spreadsheet_id: str, title: str, cell: str, value: str
) -> None:
    cell_range = quote(f"'{title}'!{cell}", safe="")
    _request(
        session,
        spreadsheet_id,
        "PUT",
        f"/values/{cell_range}",
        payload={"values": [[value]]},
        params={"valueInputOption": "RAW"},
    )


def _pending_orders(database_path: Path) -> list[dict[str, Any]]:
    """Orders never written to the report, or whose payment label changed since."""
    with closing(sqlite3.connect(database_path)) as connection, connection:
        ensure_schema(connection)
        connection.row_factory = sqlite3.Row
        candidates = [dict(row) for row in connection.execute(
            "SELECT order_id, customer_name, phone, total, created_at, "
            "payment_method, payment_status, sheet_synced, sheet_payment "
            "FROM orders WHERE sheet_synced = 0 OR payment_method = 'click' "
            "ORDER BY created_at, order_id"
        )]
    return [
        order for order in candidates
        if not order["sheet_synced"]
        or order["sheet_payment"]
        != payment_label(order["payment_method"], order["payment_status"])
    ]


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    """POST JSON to an Apps Script web app (it answers via a 302 -> GET redirect)."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def sync_pending_orders_webhook(
    database_path: Path, url: str, secret: str, post: Any = None
) -> int:
    """Key-less mode: send each order to the Google Apps Script bound to the sheet."""
    if not url:
        return 0
    send = post or _post_json
    synced = 0
    for order in _pending_orders(database_path):
        items = [
            {"tab": title, "headers": REPORT_HEADERS[title], "row": row}
            for title, row in build_report_rows(order).items()
        ]
        result = send(url, {"secret": secret, "items": items})
        if not result.get("ok"):
            raise RuntimeError(f"Apps Script xatosi: {result.get('error', result)}")
        _mark_synced(
            database_path,
            str(order["order_id"]),
            payment_label(order["payment_method"], order["payment_status"]),
        )
        synced += 1
    return synced


def sync_pending_orders(
    database_path: Path,
    spreadsheet_id: str,
    service_account_json: str = "",
    credentials_path: str = "",
    session: Any | None = None,
) -> int:
    """Write new orders to all three report tabs and refresh changed payment labels."""
    if not spreadsheet_id:
        return 0
    pending = _pending_orders(database_path)
    if not pending:
        return 0

    active_session = session or _create_session(service_account_json, credentials_path)
    _ensure_report_tabs(active_session, spreadsheet_id)
    row_numbers: dict[str, dict[str, int]] = {}
    for title, headers in REPORT_HEADERS.items():
        values = _request(
            active_session, spreadsheet_id, "GET", _range_path(title)
        ).get("values", [])
        if not values:
            _append_row(active_session, spreadsheet_id, title, headers)
            values = [headers]
        elif list(values[0]) != headers:
            _update_cell(
                active_session, spreadsheet_id, title,
                f"{_column_letter(len(headers) - 1)}1", headers[-1],
            )
        row_numbers[title] = {
            str(row[0]): number
            for number, row in enumerate(values, start=1)
            if number > 1 and row and row[0]
        }

    synced = 0
    for order in pending:
        order_id = str(order["order_id"])
        label = payment_label(order["payment_method"], order["payment_status"])
        for title, row in build_report_rows(order).items():
            known_row = row_numbers[title].get(order_id)
            if known_row is None:
                _append_row(active_session, spreadsheet_id, title, row)
                row_numbers[title][order_id] = -1
            elif known_row > 0:
                column = _column_letter(len(REPORT_HEADERS[title]) - 1)
                _update_cell(
                    active_session, spreadsheet_id, title,
                    f"{column}{known_row}", label,
                )
        _mark_synced(database_path, order_id, label)
        synced += 1
    return synced


async def sync_order_reports(database_path: Path) -> int:
    webhook_url = os.getenv("SHEET_WEBHOOK_URL", "").strip()
    spreadsheet_id = os.getenv("SHEET_ID", "").strip()
    service_account_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    credentials_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if webhook_url:
        secret = os.getenv("SHEET_WEBHOOK_SECRET", "").strip()
        job: Any = (sync_pending_orders_webhook, database_path, webhook_url, secret)
    elif spreadsheet_id and (service_account_json or credentials_path):
        job = (
            sync_pending_orders, database_path, spreadsheet_id,
            service_account_json, credentials_path,
        )
    else:
        global _warned_missing_credentials
        if not _warned_missing_credentials:
            _warned_missing_credentials = True
            logger.warning(
                "Excel hisoboti sozlanmagan (SHEET_WEBHOOK_URL yoki service account yo'q). "
                "Buyurtmalar Google Sheet'ga YOZILMAYAPTI."
            )
        return 0
    async with _sync_lock:
        try:
            return await asyncio.to_thread(*job)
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