import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote
from unittest.mock import Mock

from bot.google_sheets import REPORT_HEADERS, _range_path, build_report_rows, sync_pending_orders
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
        self.assertEqual(rows["Kunlik hisobot"][1], "12.12.2026 08:47:00")
        self.assertEqual(rows["Kunlik hisobot"][2:], [30000, "Ali", "+998 90 123 45 67"])
        self.assertEqual(rows["Haftalik hisobot"][1], "2026-W50")
        self.assertEqual(rows["Oylik hisobot"][1], "2026-12")

    def test_report_ranges_include_every_header_column(self):
        for title, headers in REPORT_HEADERS.items():
            expected_column = chr(ord("A") + len(headers) - 1)
            self.assertTrue(_range_path(title).endswith(f"A%3A{expected_column}"))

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


if __name__ == "__main__":
    unittest.main()