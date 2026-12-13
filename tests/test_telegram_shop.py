import hashlib
import hmac
import os
import time
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

from bot.catalog import PRODUCTS
from bot.geocoding import reverse_geocode
from bot.keyboards import main_menu_keyboard
from bot.main import InvalidInitData, normalize_phone, validate_telegram_init_data, version_webapp_url
from bot.notifications import notify_admin
from bot.orders import build_order
from bot.telegram_shop import (
    cart_keyboard,
    cart_message_text,
    normalize_order_phone,
    product_menu_keyboard,
)
from bot.telegram_payments import payment_config


class ExternalIntegrationConfigTests(unittest.TestCase):
    def test_telegram_payment_is_hidden_without_provider_credentials(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER_TOKEN": ""}):
            self.assertIsNone(payment_config())


class ReverseGeocodingTests(unittest.IsolatedAsyncioTestCase):
    async def test_google_failure_falls_back_to_nominatim(self):
        with patch.dict(os.environ, {"GOOGLE_GEOCODING_API_KEY": "test-key"}):
            with patch("bot.geocoding._google_reverse_geocode", new=AsyncMock(return_value=None)) as google:
                with patch("bot.geocoding._nominatim_reverse_geocode", new=AsyncMock(return_value="Tashkent")) as nominatim:
                    address = await reverse_geocode(41.3, 69.2)

        self.assertEqual(address, "Tashkent")
        google.assert_awaited_once()
        nominatim.assert_awaited_once()

    async def test_google_success_skips_nominatim(self):
        with patch.dict(os.environ, {"GOOGLE_GEOCODING_API_KEY": "test-key"}):
            with patch("bot.geocoding._google_reverse_geocode", new=AsyncMock(return_value="Tashkent")):
                with patch("bot.geocoding._nominatim_reverse_geocode", new=AsyncMock()) as nominatim:
                    address = await reverse_geocode(41.3, 69.2)

        self.assertEqual(address, "Tashkent")
        nominatim.assert_not_awaited()

    def test_telegram_payment_config_validates_currency_and_minor_unit(self):
        with patch.dict(os.environ, {
            "PAYMENT_PROVIDER_TOKEN": "test-provider-token",
            "PAYMENT_CURRENCY": "UZS",
            "PAYMENT_MINOR_UNIT": "100",
        }):
            self.assertEqual(payment_config(), ("test-provider-token", "UZS", 100))
        with patch.dict(os.environ, {
            "PAYMENT_PROVIDER_TOKEN": "test-provider-token",
            "PAYMENT_CURRENCY": "UZS",
            "PAYMENT_MINOR_UNIT": "0",
        }):
            self.assertIsNone(payment_config())


class TelegramShopKeyboardTests(unittest.TestCase):
    def test_phone_normalization_requires_uzbek_number(self):
        self.assertEqual(normalize_phone("90 123 45 67"), "+998901234567")
        with self.assertRaises(ValueError):
            normalize_phone("+1 202 555 0100")
        self.assertEqual(normalize_order_phone("+1 202 555 0100"), "+12025550100")

    def test_webapp_url_busts_telegram_cache_and_preserves_existing_query(self):
        self.assertEqual(
            version_webapp_url("https://coffee.example.uz/?source=bot&ui=old"),
            "https://coffee.example.uz/?source=bot&ui=ur-somsa-ui-2",
        )

    def test_persistent_main_keyboard_keeps_only_chat_order_button(self):
        keyboard = main_menu_keyboard("https://coffee.example.uz")
        buttons = [button for row in keyboard.keyboard for button in row]

        self.assertTrue(keyboard.is_persistent)
        self.assertEqual(
            [button.text for button in buttons],
            ["🛒 Botda buyurtma", "📦 Buyurtmalarim"],
        )
        self.assertNotIn("Mini App", [button.text for button in buttons])

    def test_admin_keyboard_exposes_product_management_only_for_admin(self):
        customer = main_menu_keyboard("", is_admin=False)
        admin = main_menu_keyboard("", is_admin=True)

        self.assertNotIn("⚙️ Mahsulotlar", [button.text for row in customer.keyboard for button in row])
        self.assertIn("⚙️ Mahsulotlar", [button.text for row in admin.keyboard for button in row])

    def test_main_keyboard_keeps_chat_order_when_webapp_is_not_configured(self):
        keyboard = main_menu_keyboard("")

        self.assertEqual(
            [button.text for button in keyboard.keyboard[0]],
            ["🛒 Botda buyurtma"],
        )

    def test_product_menu_contains_every_catalog_product(self):
        keyboard = product_menu_keyboard({})
        callback_data = [button.callback_data for row in keyboard.inline_keyboard for button in row]

        self.assertEqual(
            {data for data in callback_data if data and data.startswith("shop:add:")},
            {f"shop:add:{product_id}" for product_id in PRODUCTS},
        )
        self.assertIn("shop:cart", callback_data)

    def test_product_menu_is_paginated_for_large_catalogs(self):
        products = {f"product-{index}": {"name": f"Product {index}", "price": 1000} for index in range(12)}

        first_page = product_menu_keyboard({}, products)
        second_page = product_menu_keyboard({}, products, page=1)
        first_callbacks = [button.callback_data for row in first_page.inline_keyboard for button in row]
        second_callbacks = [button.callback_data for row in second_page.inline_keyboard for button in row]

        self.assertIn("shop:products:page:1", first_callbacks)
        self.assertIn("shop:products:page:0", second_callbacks)
        self.assertEqual(sum(data.startswith("shop:add:") for data in first_callbacks if data), 10)

    def test_cart_summary_uses_catalog_prices(self):
        summary = cart_message_text({"go-shtli": 2})

        self.assertIn(PRODUCTS["go-shtli"]["name"], summary)
        self.assertIn("36,000 so'm", summary)

    def test_cart_keyboard_exposes_quantity_and_checkout_actions(self):
        keyboard = cart_keyboard({"go-shtli": 1})
        callback_data = [button.callback_data for row in keyboard.inline_keyboard for button in row]

        self.assertIn("shop:inc:go-shtli", callback_data)
        self.assertIn("shop:dec:go-shtli", callback_data)
        self.assertIn("shop:checkout", callback_data)


class TelegramInitDataTests(unittest.TestCase):
    def signed_init_data(self, token: str) -> str:
        pairs = {
            "auth_date": str(int(time.time())),
            "user": '{"id":9001,"first_name":"Admin"}',
        }
        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(pairs.items())
        )
        secret_key = hmac.new(
            b"WebAppData", token.encode("utf-8"), hashlib.sha256
        ).digest()
        pairs["hash"] = hmac.new(
            secret_key,
            data_check_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return "&".join(f"{key}={value}" for key, value in pairs.items())

    def test_valid_init_data_returns_telegram_user(self):
        import bot.main as main_module

        original = main_module.BOT_TOKEN
        main_module.BOT_TOKEN = "123456:test-token"
        try:
            user: dict[str, Any] = validate_telegram_init_data(
                self.signed_init_data("123456:test-token")
            )
        finally:
            main_module.BOT_TOKEN = original

        self.assertEqual(user["id"], 9001)

    def test_rejected_when_hash_is_tampered(self):
        import bot.main as main_module

        original = main_module.BOT_TOKEN
        main_module.BOT_TOKEN = "123456:test-token"
        try:
            init_data = self.signed_init_data("123456:test-token")
            with self.assertRaises(InvalidInitData):
                validate_telegram_init_data(init_data[:-1] + "0")
        finally:
            main_module.BOT_TOKEN = original


class MiniAppFrontendTests(unittest.TestCase):
    def test_submit_uses_api_not_send_data(self):
        from pathlib import Path

        app_js = (
            Path(__file__).resolve().parents[1] / "webapp" / "app.js"
        ).read_text(encoding="utf-8")

        self.assertIn('fetch("/api/orders"', app_js)
        self.assertIn("X-Telegram-Init-Data", app_js)
        self.assertNotIn("telegram.sendData", app_js)


    def test_js_prices_match_server_catalog(self):
        import re
        from pathlib import Path

        app_js = (Path(__file__).resolve().parents[1] / "webapp" / "app.js").read_text(encoding="utf-8")
        found = {m[0]: int(m[1]) for m in re.findall(r'id: "([\w-]+)".*?price: (\d+)', app_js)}
        self.assertEqual(found, {k: v["price"] for k, v in PRODUCTS.items()})


class AdminNotificationTests(unittest.IsolatedAsyncioTestCase):
    def make_order(self):
        return build_order(
            {
                "items": [{"id": "go-shtli", "quantity": 1}],
                "name": "Ali",
                "phone": "+998 90 123 45 67",
                "fulfillment": "pickup",
                "address": "",
                "note": "",
            }
        )

    async def test_missing_admin_id_does_not_claim_notification_succeeded(self):
        bot = AsyncMock()

        sent = await notify_admin(bot, "", "ORDER1", self.make_order(), 123)

        self.assertFalse(sent)
        bot.send_message.assert_not_awaited()

    async def test_non_numeric_admin_id_is_rejected(self):
        bot = AsyncMock()

        sent = await notify_admin(
            bot, "@coffee_admin", "ORDER1", self.make_order(), 123
        )

        self.assertFalse(sent)
        bot.send_message.assert_not_awaited()

    async def test_admin_gets_html_formatted_order(self):
        bot = AsyncMock()

        sent = await notify_admin(bot, "9001", "ORDER1", self.make_order(), 123)

        self.assertTrue(sent)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 9001)
        self.assertEqual(bot.send_message.await_args.kwargs["parse_mode"], "HTML")
        self.assertIn("ORDER1", bot.send_message.await_args.args[1])


if __name__ == "__main__":
    unittest.main()