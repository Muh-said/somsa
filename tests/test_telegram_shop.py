import hashlib
import hmac
import time
import unittest
from typing import Any, cast
from unittest.mock import AsyncMock

from aiogram.types import WebAppInfo

from bot.catalog import PRODUCTS
from bot.keyboards import main_menu_keyboard
from bot.main import InvalidInitData, validate_telegram_init_data, version_webapp_url
from bot.notifications import notify_admin
from bot.orders import build_order
from bot.telegram_shop import cart_keyboard, cart_message_text, product_menu_keyboard


class TelegramShopKeyboardTests(unittest.TestCase):
    def test_webapp_url_busts_telegram_cache_and_preserves_existing_query(self):
        self.assertEqual(
            version_webapp_url("https://coffee.example.uz/?source=bot&ui=old"),
            "https://coffee.example.uz/?source=bot&ui=ur-somsa-ui-1",
        )

    def test_persistent_main_keyboard_has_chat_order_and_mini_app_buttons(self):
        keyboard = main_menu_keyboard("https://coffee.example.uz")
        buttons = keyboard.keyboard[0]

        self.assertTrue(keyboard.is_persistent)
        self.assertEqual(buttons[0].text, "🛒 Botda buyurtma")
        self.assertEqual(buttons[1].text, "Mini App")
        self.assertEqual(
            cast(WebAppInfo, buttons[1].web_app).url,
            "https://coffee.example.uz",
        )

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