import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote
from unittest.mock import Mock

from bot.google_sheets import (
    REPORT_HEADERS,
    build_report_rows,
    sync_pending_orders,
    sync_pending_orders_webhook,
)
from bot.order_store import save_order
from bot.orders import build_order


class FakeSheetsSession:
    def __init__(self):
        self.tabs = {title: [headers] for title, headers in REPORT_HEADERS.items()}
        self.fail_once_on = "Haftalik hisobot"
        self.failed = False

    def request(self, method, url, json=None, params=None, timeout=None):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {}
        if method == "GET" and "?fields=" in url:
            response.json.return_value = {
                "sheets": [
                    {"properties": {"title": title}} for title in self.tabs
                ]
            }
        elif method == "GET" and "/values/" in url:
            title = unquote(url.split("/values/", 1)[1]).split("!", 1)[0].strip("'")
            response.json.return_value = {"values": self.tabs[title]}
        elif method == "POST" and "/values/" in url:
            title = unquote(url.split("/values/", 1)[1].split(":append", 1)[0]).split("!", 1)[0].strip("'")
            if title == self.fail_once_on and not self.failed:
                self.failed = True
                raise RuntimeError("temporary Sheets failure")
            self.tabs[title].extend(json["values"])
        return response


class GoogleSheetsSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "orders.sqlite3"
        self.order = build_order(
            {
                "items": [{"id": "go-shtli", "quantity": 1}],
                "name": "Ali",
                "phone": "+998 90 123 45 67",
                "fulfillment": "pickup",
                "address": "",
                "note": "",
            }
        )
        self.order_id = save_order(self.order, 123, "ali", self.database_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_build_report_rows_includes_customer_and_period_fields(self):
        rows = build_report_rows(
            {
                "order_id": "ORDER1",
                "created_at": "2026-12-12 03:47:00",
                "total": 30000,
                "customer_name": "Ali",
                "phone": "+998 90 123 45 67",
            }
        )

        self.assertEqual(rows["Kunlik hisobot"][0], "ORDER1")
        self.assertEqual(
            rows["Kunlik hisobot"][2:],
            [30000, "Ali", "+998 90 123 45 67", "Qabul qilganda"],
        )
        self.assertEqual(rows["Haftalik hisobot"][1], "2026-W50")
        self.assertEqual(rows["Oylik hisobot"][1], "2026-12")

    def test_partial_failure_retries_without_duplicate_rows(self):
        session = FakeSheetsSession()

        with self.assertRaisesRegex(RuntimeError, "temporary Sheets failure"):
            sync_pending_orders(self.database_path, "sheet-id", session=session)

        self.assertEqual(sync_pending_orders(self.database_path, "sheet-id", session=session), 1)
        self.assertEqual(sync_pending_orders(self.database_path, "sheet-id", session=session), 0)
        self.assertTrue(all(len(rows) == 2 for rows in session.tabs.values()))
        connection = sqlite3.connect(self.database_path)
        try:
            synced = connection.execute(
                "SELECT sheet_synced FROM orders WHERE order_id = ?", (self.order_id,)
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(synced, 1)

    def test_click_payment_label_is_updated_in_all_tabs_without_new_rows(self):
        from bot.order_store import set_payment_status
        from bot.orders import build_order as build

        click_order = build({**{"items": [{"id": "go-shtli", "quantity": 1}], "name": "Vali",
                                "phone": "+998 91 000 00 00", "fulfillment": "pickup"},
                             "payment_method": "click"})
        click_id = save_order(click_order, 5, "vali", self.database_path)
        session = FakeSheetsSession()
        session.fail_once_on = ""
        session.updates = []
        original = session.request

        def request(method, url, json=None, params=None, timeout=None):
            if method == "PUT":
                session.updates.append((unquote(url.split("/values/", 1)[1]), json["values"][0][0]))
                response = Mock()
                response.json.return_value = {}
                return response
            return original(method, url, json=json, params=params, timeout=timeout)

        session.request = request
        self.assertEqual(sync_pending_orders(self.database_path, "sheet-id", session=session), 2)
        self.assertTrue(all(len(rows) == 3 for rows in session.tabs.values()))
        click_row = next(r for r in session.tabs["Kunlik hisobot"] if r[0] == click_id)
        self.assertEqual(click_row[-1], "Click - kutilmoqda")

        set_payment_status(self.database_path, click_id, "paid")
        self.assertEqual(sync_pending_orders(self.database_path, "sheet-id", session=session), 1)
        self.assertEqual(len(session.updates), 3)
        self.assertTrue(all(label == "Click - to'langan" for _, label in session.updates))
        self.assertEqual(sync_pending_orders(self.database_path, "sheet-id", session=session), 0)

    def test_webhook_mode_sends_all_tabs_once_and_resends_on_payment_change(self):
        from bot.order_store import set_payment_status

        calls = []

        def post(url, payload):
            calls.append(payload)
            return {"ok": True}

        self.assertEqual(sync_pending_orders_webhook(self.database_path, "https://x", "s3", post), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["secret"], "s3")
        self.assertEqual([i["tab"] for i in calls[0]["items"]], list(REPORT_HEADERS))
        self.assertEqual(calls[0]["items"][0]["row"][0], self.order_id)
        self.assertEqual(sync_pending_orders_webhook(self.database_path, "https://x", "s3", post), 0)

        click = build_order({"items": [{"id": "go-shtli", "quantity": 1}], "name": "Vali",
                             "phone": "+998 91 000 00 00", "fulfillment": "pickup",
                             "payment_method": "click"})
        click_id = save_order(click, 5, "vali", self.database_path)
        sync_pending_orders_webhook(self.database_path, "https://x", "s3", post)
        set_payment_status(self.database_path, click_id, "paid")
        self.assertEqual(sync_pending_orders_webhook(self.database_path, "https://x", "s3", post), 1)
        self.assertEqual(calls[-1]["items"][0]["row"][-1], "Click - to'langan")

    def test_webhook_rejection_keeps_order_pending(self):
        def post(url, payload):
            return {"ok": False, "error": "unauthorized"}

        with self.assertRaisesRegex(RuntimeError, "unauthorized"):
            sync_pending_orders_webhook(self.database_path, "https://x", "bad", post)
        self.assertEqual(
            sync_pending_orders_webhook(self.database_path, "https://x", "ok", lambda u, p: {"ok": True}), 1
        )


if __name__ == "__main__":
    unittest.main()