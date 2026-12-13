import unittest
from typing import Any, TypedDict, cast

from bot.catalog import PRODUCTS
from bot.orders import InvalidOrder, build_order


class TestItem(TypedDict):
    id: str
    quantity: int


class TestPayload(TypedDict):
    items: list[TestItem]
    name: str
    phone: str
    fulfillment: str
    address: str
    note: str


class BuildOrderTests(unittest.TestCase):
    def valid_payload(self) -> TestPayload:
        return {
            "items": [{"id": "go-shtli", "quantity": 2}],
            "name": "Ali",
            "phone": "+998 90 123 45 67",
            "fulfillment": "pickup",
            "address": "",
            "note": "",
        }

    def test_total_comes_from_server_catalog(self):
        payload = self.valid_payload()
        cast(Any, payload["items"][0])["price"] = 1
        order = build_order(payload)

        self.assertEqual(order.total, PRODUCTS["go-shtli"]["price"] * 2)
        self.assertEqual(order.lines[0].unit_price, PRODUCTS["go-shtli"]["price"])

    def test_telegram_name_is_used_when_name_is_blank(self):
        payload = self.valid_payload()
        payload["name"] = ""

        self.assertEqual(build_order(payload, "Telegram User").customer_name, "Telegram User")

    def test_delivery_requires_address(self):
        payload = self.valid_payload()
        payload["fulfillment"] = "delivery"

        with self.assertRaises(InvalidOrder):
            build_order(payload)

    def test_unknown_products_are_rejected(self):
        payload = self.valid_payload()
        payload["items"] = [{"id": "free-coffee", "quantity": 1}]

        with self.assertRaises(InvalidOrder):
            build_order(payload)

    def test_invalid_quantities_are_rejected(self):
        payload = self.valid_payload()
        payload["items"][0]["quantity"] = True

        with self.assertRaises(InvalidOrder):
            build_order(payload)

    def test_duplicate_products_are_rejected(self):
        payload = self.valid_payload()
        payload["items"].append({"id": "go-shtli", "quantity": 1})

        with self.assertRaises(InvalidOrder):
            build_order(payload)

    def test_unhashable_product_id_and_fulfillment_are_rejected(self):
        payload = self.valid_payload()
        cast(Any, payload["items"][0])["id"] = []

        with self.assertRaises(InvalidOrder):
            build_order(payload)

        payload = self.valid_payload()
        cast(Any, payload)["fulfillment"] = []

        with self.assertRaises(InvalidOrder):
            build_order(payload)


class PaymentMethodTests(unittest.TestCase):
    def payload(self, method):
        return {"items": [{"id": "go-shtli", "quantity": 1}], "name": "Ali",
                "phone": "+998 90 123 45 67", "fulfillment": "pickup",
                "address": "", "note": "", "payment_method": method}

    def test_click_and_cash_are_accepted_and_default_is_cash(self):
        self.assertEqual(build_order(self.payload("click")).payment_method, "click")
        payload = self.payload("on_receipt")
        del payload["payment_method"]
        self.assertEqual(build_order(payload).payment_method, "on_receipt")

    def test_unknown_payment_method_is_rejected(self):
        with self.assertRaises(InvalidOrder):
            build_order(self.payload("bitcoin"))


if __name__ == "__main__":
    unittest.main()