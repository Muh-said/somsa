import hashlib
import hmac
import json
import os
import time
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from bot.catalog import PRODUCTS
from bot.business_features import repeat_last_order, send_broadcast
from bot.business_hours import closed_message
from bot.geocoding import reverse_geocode
from bot.keyboards import main_menu_keyboard
from bot.main import InvalidInitData, api_config, api_product_image, api_products, normalize_phone, save_and_notify_order, validate_telegram_init_data, version_webapp_url
from bot.notifications import notify_admin
from bot.orders import build_order, format_delivery_address
from bot.order_store import create_product, get_customer_by_telegram, get_products, is_admin, link_customer_phone, list_customer_orders, save_order, set_customer_name
from bot.telegram_shop import (
    cart_keyboard,
    cart_message_text,
    normalize_order_phone,
    product_menu_keyboard,
)
from bot.telegram_payments import payment_config


def _signed_init_data(telegram_id: int, token: str) -> str:
    pairs = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": telegram_id, "first_name": "Ali"}),
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


class ExternalIntegrationConfigTests(unittest.TestCase):
    def test_telegram_payment_is_hidden_without_provider_credentials(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER_TOKEN": ""}):
            self.assertIsNone(payment_config())


class BusinessHoursTests(unittest.TestCase):
    def test_schedule_allows_orders_inside_opening_hours(self):
        now = datetime(2026, 12, 14, 12, 0, tzinfo=ZoneInfo("UTC"))

        self.assertIsNone(closed_message(schedule="09:00-17:00", timezone_name="UTC", now=now))

    def test_schedule_rejects_orders_at_closing_time(self):
        now = datetime(2026, 12, 14, 17, 0, tzinfo=ZoneInfo("UTC"))

        closed = closed_message(schedule="09:00-17:00", timezone_name="UTC", now=now)
        self.assertIsNotNone(closed)
        self.assertIn("09:00-17:00", closed or "")

    def test_overnight_schedule_and_disabled_schedule(self):
        late_night = datetime(2026, 12, 14, 23, 0, tzinfo=ZoneInfo("UTC"))
        midday = datetime(2026, 12, 14, 12, 0, tzinfo=ZoneInfo("UTC"))

        self.assertIsNone(closed_message(schedule="22:00-06:00", timezone_name="UTC", now=late_night))
        self.assertIsNone(closed_message(schedule="", timezone_name="UTC", now=midday))


class AdminNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_is_sent_to_each_configured_admin(self):
        product_id = next(iter(PRODUCTS))
        order = build_order({
            "items": [{"id": product_id, "quantity": 1}],
            "name": "Ali", "phone": "+998901234567", "fulfillment": "pickup",
            "address": "", "note": "",
        }, products=PRODUCTS)
        bot = SimpleNamespace(send_message=AsyncMock())

        notified = await notify_admin(bot, "9001, 9002", "ORDER2", order, 42)

        self.assertTrue(notified)
        self.assertEqual([call.args[0] for call in bot.send_message.await_args_list], [9001, 9002])
        self.assertIn("Sana/vaqt:", bot.send_message.await_args.args[1])
        self.assertIn("To'lov:", bot.send_message.await_args.args[1])

    async def test_delivery_notification_includes_google_maps_link(self):
        order = build_order({
            "items": [{"id": "go-shtli", "quantity": 1}],
            "name": "Ali", "phone": "+998901234567", "fulfillment": "delivery",
            "address": "Toshkent", "lat": 41.3, "lng": 69.2, "note": "",
        }, products=PRODUCTS)
        bot = SimpleNamespace(send_message=AsyncMock())

        await notify_admin(bot, "9001", "ORDER3", order, 42)

        keyboard = bot.send_message.await_args.kwargs["reply_markup"]
        map_button = next(button for row in keyboard.inline_keyboard for button in row if button.url)
        self.assertEqual(map_button.url, "https://www.google.com/maps/search/?api=1&query=41.3,69.2")


class WebProductApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_product_is_exposed_and_telegram_photo_is_proxied(self):
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "products.sqlite3"
            product_id = create_product(database_path, "New samsa", 21000, "Fresh", "telegram-file", 9001)

            async def download_file(file_path, destination):
                destination.write(b"image-bytes")

            bot = SimpleNamespace(
                get_file=AsyncMock(return_value=SimpleNamespace(file_path="photos/image.jpg")),
                download_file=AsyncMock(side_effect=download_file),
            )
            request = SimpleNamespace(
                app={"bot": bot}, match_info={"product_id": product_id}
            )
            with patch("bot.main.DATABASE_PATH", database_path):
                products_response = await api_products(SimpleNamespace())
                image_response = await api_product_image(request)

            product = next(item for item in json.loads(products_response.text)["products"] if item["id"] == product_id)
            self.assertEqual(product["image"], f"/api/products/{product_id}/image")
            self.assertEqual(image_response.body, b"image-bytes")


class WebProfileApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_config_returns_profile_for_valid_telegram_user(self):
        token = "test-bot-token"
        telegram_id = 9011
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "profile.sqlite3"
            link_customer_phone(database_path, telegram_id, "+998901234567")
            set_customer_name(database_path, telegram_id, "Ali")
            request = SimpleNamespace(headers={
                "X-Telegram-Init-Data": _signed_init_data(telegram_id, token)
            })

            with patch("bot.main.DATABASE_PATH", database_path), patch("bot.main.BOT_TOKEN", token):
                response = await api_config(request)

        self.assertEqual(json.loads(response.text)["profile"], {
            "name": "Ali", "phone": "+998901234567"
        })


class MiniAppProfileRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_mini_app_order_registers_profile_and_persists_order(self):
        telegram_id = 9021
        product_id = next(iter(PRODUCTS))
        payload = {
            "items": [{"id": product_id, "quantity": 1}],
            "name": "Said", "phone": "90 123 45 67", "use_saved_profile": False,
            "fulfillment": "pickup", "payment_method": "on_receipt",
            "address": "", "lat": None, "lng": None, "note": "",
            "idempotency_key": "first-webapp-order",
        }
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "webapp.sqlite3"
            with patch("bot.main.DATABASE_PATH", database_path), \
                 patch("bot.main.closed_message", return_value=None), \
                 patch("bot.main.sync_order_reports", new=AsyncMock()), \
                 patch("bot.main.notify_admin", new=AsyncMock(return_value=True)):
                order_id, total, _, _ = await save_and_notify_order(
                    SimpleNamespace(), payload,
                    {"id": telegram_id, "first_name": "Said", "username": "said"},
                )

            profile = get_customer_by_telegram(database_path, telegram_id)
            self.assertEqual(profile["name"], "Said")
            self.assertEqual(profile["phone"], "+998901234567")
            self.assertEqual(len(list_customer_orders(database_path, int(profile["id"]))), 1)
            self.assertEqual(total, PRODUCTS[product_id]["price"])


class RepeatOrderTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_order_is_restored_to_the_cart(self):
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "orders.sqlite3"
            telegram_id = 1301
            profile = link_customer_phone(database_path, telegram_id, "+998901301301")
            product_id = next(iter(PRODUCTS))
            order = build_order({
                "items": [{"id": product_id, "quantity": 2}],
                "name": "Ali", "phone": "+998901301301", "fulfillment": "pickup",
                "address": "", "note": "",
            }, products=get_products(database_path))
            save_order(order, telegram_id, "ali", database_path, user_id=cast(int, profile["id"]))
            message = SimpleNamespace(
                from_user=SimpleNamespace(id=telegram_id), answer=AsyncMock()
            )

            await repeat_last_order(message, database_path)

            message.answer.assert_awaited_once()
            self.assertIn("so'm", message.answer.await_args.args[0])
            self.assertIsNotNone(message.answer.await_args.kwargs["reply_markup"])


class BroadcastHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_broadcast_copies_message_to_customers(self):
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "orders.sqlite3"
            customer_id = 1401
            link_customer_phone(database_path, customer_id, "+998901401401")
            state = AsyncMock()
            state.get_data.return_value = {"chat_id": 9001, "message_id": 77}
            callback = SimpleNamespace(
                from_user=SimpleNamespace(id=9001), answer=AsyncMock(), message=None
            )
            bot = SimpleNamespace(copy_message=AsyncMock())

            with patch.dict(os.environ, {"ADMIN_IDS": "9001"}), patch(
                "bot.business_features.asyncio.sleep", new=AsyncMock()
            ):
                await send_broadcast(callback, state, bot, database_path)

            bot.copy_message.assert_awaited_once_with(
                chat_id=customer_id, from_chat_id=9001, message_id=77
            )
            state.clear.assert_awaited_once()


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
    def test_comma_separated_admin_chat_ids_receive_admin_permissions(self):
        with patch.dict(os.environ, {"ADMIN_IDS": "", "ADMIN_CHAT_ID": "9001, 9002"}):
            self.assertTrue(is_admin(Path("unused.sqlite3"), 9002))

    def test_phone_normalization_requires_uzbek_number(self):
        self.assertEqual(normalize_phone("90 123 45 67"), "+998901234567")
        with self.assertRaises(ValueError):
            normalize_phone("+1 202 555 0100")
        self.assertEqual(normalize_order_phone("+1 202 555 0100"), "+12025550100")

    def test_delivery_address_includes_house_number(self):
        self.assertEqual(format_delivery_address("Toshkent, Chilonzor", "17/7"), "Toshkent, Chilonzor, uy 17/7")
        with self.assertRaises(ValueError):
            format_delivery_address("Toshkent", "")
        with self.assertRaises(ValueError):
            format_delivery_address("", "17/7")

    def test_webapp_url_busts_telegram_cache_and_preserves_existing_query(self):
        self.assertEqual(
            version_webapp_url("https://coffee.example.uz/?source=bot&ui=old"),
            "https://coffee.example.uz/?source=bot&ui=somsa-ui-1",
        )

    def test_persistent_main_keyboard_keeps_only_chat_order_button(self):
        keyboard = main_menu_keyboard("https://coffee.example.uz")
        buttons = [button for row in keyboard.keyboard for button in row]

        self.assertTrue(keyboard.is_persistent)
        self.assertEqual(
            [button.text for button in buttons],
            ["🛒 Botda buyurtma", "📦 Buyurtmalarim", "🔁 Oxirgi buyurtma", "🌐 Til / Язык"],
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

    def test_russian_menu_uses_russian_customer_actions(self):
        keyboard = main_menu_keyboard("", language="ru")
        buttons = [button.text for row in keyboard.keyboard for button in row]

        self.assertEqual(buttons[:3], ["🛒 Заказать в боте", "📦 Мои заказы", "🔁 Повторить заказ"])

    def test_product_menu_contains_every_catalog_product(self):
        keyboard = product_menu_keyboard({})
        callback_data = [button.callback_data for row in keyboard.inline_keyboard for button in row]

        self.assertEqual(
            {data for data in callback_data if data and data.startswith("shop:add:")},
            {f"shop:add:{product_id}" for product_id in PRODUCTS},
        )
        self.assertIn("shop:cart", callback_data)

    def test_product_menu_is_paginated_for_large_catalogs(self):
        products: dict[str, dict[str, Any]] = {f"product-{index}": {"name": f"Product {index}", "price": 1000} for index in range(12)}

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
        self.assertIn("36 000 so'm", summary)

    def test_russian_cart_uses_russian_labels(self):
        summary = cart_message_text({"go-shtli": 1}, language="ru")
        keyboard = cart_keyboard({"go-shtli": 1}, language="ru")
        labels = [button.text for row in keyboard.inline_keyboard for button in row]

        self.assertIn("Ваша корзина", summary)
        self.assertIn("Итого", summary)
        self.assertIn("✅ Оформить заказ", labels)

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
            hash_index = init_data.index("hash=") + len("hash=")
            tampered_init_data = init_data[:hash_index] + ("0" if init_data[hash_index] != "0" else "1") + init_data[hash_index + 1:]
            with self.assertRaises(InvalidInitData):
                validate_telegram_init_data(tampered_init_data)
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