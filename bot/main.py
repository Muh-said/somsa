import asyncio
import hashlib
import hmac
from io import BytesIO
import json
import logging
import os
import time
from dataclasses import replace
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from aiohttp import web
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from dotenv import load_dotenv
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

from bot.keyboards import main_menu_keyboard
from bot.catalog import PRODUCTS
from bot.business_hours import closed_message
from bot.business_features import router as business_features_router
from bot.customer_features import router as customer_features_router
from bot.google_sheets import retry_pending_order_reports, sync_order_reports
from bot.notifications import notify_admin, parse_admin_chat_ids
from bot.orders import InvalidOrder, build_order, format_delivery_address, format_price
from bot.order_store import (
    add_saved_address,
    get_customer_by_telegram,
    get_products,
    is_admin,
    is_courier,
    is_loyalty_reward_order,
    link_customer_phone,
    register_customer_from_webapp,
    record_onboarding_attempt,
    save_order,
    set_customer_language,
    set_customer_name,
)
from bot.telegram_shop import router as shop_router
from bot.operations import router as operations_router
from bot.telegram_payments import (
    payment_config,
    router as telegram_payments_router,
    send_order_invoice,
)

logger = logging.getLogger("coffee_bot")
router = Router()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_BASE_URL = os.getenv("WEBAPP_URL", "").strip() or (
    f"https://{os.getenv('RENDER_EXTERNAL_HOSTNAME', '').strip()}"
    if os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
    else ""
)
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "").strip()
PORT = int(os.getenv("PORT", "8080"))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(ROOT / "coffee_orders.sqlite3")))


def version_webapp_url(url: str) -> str:
    if not url:
        return ""
    parsed_url = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parsed_url.query, keep_blank_values=True)
        if key != "ui"
    ]
    query.append(("ui", "somsa-ui-1"))
    return urlunsplit(parsed_url._replace(query=urlencode(query)))


WEBAPP_URL = version_webapp_url(WEBAPP_BASE_URL)


class RegistrationState(StatesGroup):
    contact = State()
    name = State()


def normalize_phone(phone: str) -> str:
    digits = "".join(character for character in phone if character.isdigit())
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) != 12 or not digits.startswith("998"):
        raise ValueError("Telefon raqam +998XXXXXXXXX formatida bo'lishi kerak.")
    return "+" + digits


class InvalidInitData(ValueError):
    pass


def validate_telegram_init_data(init_data: str) -> dict[str, Any]:
    if not BOT_TOKEN:
        raise InvalidInitData("BOT_TOKEN sozlanmagan.")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", "")
    if not received_hash:
        raise InvalidInitData("Telegram imzosi topilmadi.")

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(pairs.items())
    )
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256
    ).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise InvalidInitData("Telegram imzosi noto'g'ri.")

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except (TypeError, ValueError) as exc:
        raise InvalidInitData("Telegram sessiyasi yaroqsiz.") from exc
    if auth_date <= 0 or time.time() - auth_date > 86400:
        raise InvalidInitData("Telegram sessiyasi eskirgan.")

    try:
        parsed_user: Any = json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise InvalidInitData("Telegram foydalanuvchisi aniqlanmadi.") from exc

    if not isinstance(parsed_user, dict):
        raise InvalidInitData("Telegram foydalanuvchisi aniqlanmadi.")
    user: dict[str, Any] = cast(dict[str, Any], parsed_user)
    user_id = user.get("id")
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise InvalidInitData("Telegram foydalanuvchisi aniqlanmadi.")
    return user


@router.message(CommandStart())
async def show_menu(message: Message, state: FSMContext, database_path: Path) -> None:
    customer = message.from_user
    if customer is None:
        return
    courier = is_courier(database_path, customer.id)
    admin = is_admin(database_path, customer.id)
    if courier:
        await state.clear()
        await message.answer(
            "Xush kelibsiz, kuryer!",
            reply_markup=main_menu_keyboard(WEBAPP_URL, is_admin=admin, is_courier=True),
        )
        return
    profile = get_customer_by_telegram(database_path, customer.id)
    language = str(profile.get("language", "uz")) if profile else (
        "ru" if customer.language_code == "ru" else "uz"
    )
    if profile is None:
        await state.set_state(RegistrationState.contact)
        await message.answer(
            "Поделитесь номером телефона для регистрации." if language == "ru" else "Ro'yxatdan o'tish uchun telefon raqamingizni ulashing.",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="📱 Raqamni ulashish", request_contact=True)]],
                resize_keyboard=True,
                one_time_keyboard=True,
            ),
        )
        return
    if not profile["name"]:
        await state.set_state(RegistrationState.name)
        await message.answer("Введите имя (1–100 символов)." if language == "ru" else "Ismingizni yuboring (1-100 belgi).")
        return
    await state.clear()
    await message.answer(
        f"Добро пожаловать, {profile['name']}! Выберите действие в меню." if language == "ru" else f"Xush kelibsiz, {profile['name']}! Buyurtma uchun quyidagi tugmalardan foydalaning.",
        reply_markup=main_menu_keyboard(WEBAPP_URL, is_admin=admin, is_courier=courier, language=language),
    )


@router.message(RegistrationState.contact)
async def receive_registration_contact(
    message: Message, state: FSMContext, database_path: Path
) -> None:
    customer = message.from_user
    contact = message.contact
    if customer is None:
        return
    if not record_onboarding_attempt(database_path, customer.id):
        await message.answer("Urinishlar limiti tugadi. 10 daqiqadan keyin qayta urinib ko'ring.")
        return
    if (
        contact is None
        or contact.user_id != customer.id
        or message.forward_origin is not None
    ):
        await message.answer("Faqat o'zingizning raqamingizni tugma orqali ulashing.")
        return
    try:
        phone = normalize_phone(contact.phone_number)
    except ValueError as exc:
        await message.answer(str(exc))
        return
    profile = link_customer_phone(database_path, customer.id, phone)
    if not profile.get("name") and customer.language_code == "ru":
        set_customer_language(database_path, customer.id, "ru")
        profile["language"] = "ru"
    language = str(profile.get("language", "uz"))
    if profile["name"]:
        await state.clear()
        await message.answer(
            f"Добро пожаловать, {profile['name']}!" if language == "ru" else f"Xush kelibsiz, {profile['name']}!",
            reply_markup=main_menu_keyboard(
                WEBAPP_URL,
                is_admin=is_admin(database_path, customer.id),
                is_courier=is_courier(database_path, customer.id),
                language=language,
            ),
        )
    else:
        await state.set_state(RegistrationState.name)
        await message.answer("Введите имя (1–100 символов)." if language == "ru" else "Ismingizni yuboring (1-100 belgi).")


@router.message(RegistrationState.name, F.text)
async def receive_registration_name(
    message: Message, state: FSMContext, database_path: Path
) -> None:
    customer = message.from_user
    name = (message.text or "").strip()
    if customer is None:
        return
    if not name or len(name) > 100:
        await message.answer("Ism 1 dan 100 belgigacha bo'lishi kerak. Qayta kiriting.")
        return
    set_customer_name(database_path, customer.id, name)
    profile = get_customer_by_telegram(database_path, customer.id)
    language = str(profile.get("language", "uz")) if profile else "uz"
    await state.clear()
    await message.answer(
        f"Добро пожаловать, {name}! Выберите действие в меню." if language == "ru" else f"Xush kelibsiz, {name}! Buyurtma uchun quyidagi tugmalardan foydalaning.",
        reply_markup=main_menu_keyboard(
            WEBAPP_URL,
            is_admin=is_admin(database_path, customer.id),
            is_courier=is_courier(database_path, customer.id),
            language=language,
        ),
    )


@router.message(Command("myid"))
async def show_telegram_id(message: Message) -> None:
    customer = message.from_user
    if customer is None:
        return
    await message.answer(f"Telegram ID raqamingiz: {customer.id}")


async def save_and_notify_order(
    bot: Bot,
    payload: dict[str, Any],
    telegram_user: dict[str, Any],
) -> tuple[str, int, bool, bool]:
    telegram_id = telegram_user.get("id")
    if isinstance(telegram_id, bool) or not isinstance(telegram_id, int):
        raise InvalidInitData("Telegram foydalanuvchisi aniqlanmadi.")
    first_name = telegram_user.get("first_name", "")
    last_name = telegram_user.get("last_name", "")
    telegram_name = " ".join(
        value
        for value in (first_name, last_name)
        if isinstance(value, str) and value
    )
    username = telegram_user.get("username", "")
    if not isinstance(username, str):
        username = ""
    profile = get_customer_by_telegram(DATABASE_PATH, telegram_id)
    unavailable_message = closed_message()
    if unavailable_message:
        raise InvalidOrder(unavailable_message)
    use_saved_profile = payload.pop(
        "use_saved_profile", bool(profile and profile.get("name"))
    )
    if not isinstance(use_saved_profile, bool):
        raise InvalidOrder("Profil tanlovi noto'g'ri.")
    if use_saved_profile:
        if profile is None or not profile.get("name") or not profile.get("phone"):
            raise InvalidOrder("Botdagi profil topilmadi. Ism va telefonni kiriting.")
        payload["name"] = profile["name"]
        payload["phone"] = profile["phone"]
    else:
        phone = payload.get("phone")
        if not isinstance(phone, str):
            raise InvalidOrder("Telefon raqamni to'g'ri kiriting.")
        try:
            payload["phone"] = normalize_phone(phone)
        except ValueError as exc:
            raise InvalidOrder(str(exc)) from exc
    if payload.get("fulfillment") == "delivery":
        try:
            payload["address"] = format_delivery_address(
                payload.get("address", ""), payload.get("house_number", "")
            )
        except ValueError as exc:
            raise InvalidOrder(str(exc)) from exc
    order = build_order(payload, telegram_name=telegram_name, products=get_products(DATABASE_PATH))
    if profile is None:
        profile = register_customer_from_webapp(
            DATABASE_PATH, telegram_id, order.phone, order.customer_name
        )
        if profile is None:
            raise InvalidOrder(
                "Bu telefon raqam boshqa Telegram profiliga ulangan. Botda /start orqali ro'yxatdan o'ting."
            )
    elif not profile.get("name"):
        set_customer_name(DATABASE_PATH, telegram_id, order.customer_name)
        profile = get_customer_by_telegram(DATABASE_PATH, telegram_id)
        if profile is None:
            raise InvalidOrder("Mijoz profili saqlanmadi. Qayta urinib ko'ring.")
    raw_idempotency_key = cast(Any, payload).get("idempotency_key")
    idempotency_key = (
        f"{profile['id']}:{raw_idempotency_key}"
        if isinstance(raw_idempotency_key, str) and 1 <= len(raw_idempotency_key) <= 100
        else None
    )
    if order.payment_method == "telegram" and payment_config() is None:
        raise InvalidOrder("Telegram to'lovi hozircha sozlanmagan.")
    if order.fulfillment == "delivery" and (order.lat is None or order.lng is None):
        raise InvalidOrder("Yetkazib berish uchun xaritada joylashuvingizni yuboring.")
    order_id = save_order(
        order,
        telegram_id,
        username,
        DATABASE_PATH,
        user_id=cast(int, profile["id"]),
        idempotency_key=idempotency_key,
    )
    if is_loyalty_reward_order(DATABASE_PATH, order_id):
        order = replace(order, total=0, payment_method="on_receipt", loyalty_reward=True)
    await sync_order_reports(DATABASE_PATH)
    admin_notified = await notify_admin(
        bot, ADMIN_CHAT_ID, order_id, order, telegram_id
    )
    if order.lat is not None and order.lng is not None:
        add_saved_address(
            DATABASE_PATH,
            cast(int, profile["id"]),
            order.lat,
            order.lng,
            order.address,
        )
    invoice_sent = False
    if order.payment_method == "telegram":
        try:
            invoice_sent = await send_order_invoice(
                bot, DATABASE_PATH, order_id, telegram_id, order.total
            )
        except Exception:
            logger.exception("Telegram invoice yuborilmadi (#%s)", order_id)
    return order_id, order.total, admin_notified, invoice_sent


@router.message(F.web_app_data)
async def receive_order(message: Message, bot: Bot) -> None:
    customer = message.from_user
    web_app_data = message.web_app_data
    if customer is None or web_app_data is None:
        return
    try:
        raw_data = web_app_data.data
        if len(raw_data) > 4096:
            raise InvalidOrder("Buyurtma ma'lumotlari juda katta.")
        raw_payload = json.loads(raw_data)
        if not isinstance(raw_payload, dict):
            raise InvalidOrder("Buyurtma ma'lumotlari noto'g'ri.")
        payload = cast(dict[str, Any], raw_payload)
        profile = get_customer_by_telegram(DATABASE_PATH, customer.id)
        if profile is None or not profile["name"]:
            raise InvalidOrder("Buyurtma berish uchun avval botda /start orqali ro'yxatdan o'ting.")
        payload["name"] = profile["name"]
        payload["phone"] = profile["phone"]
        if payload.get("fulfillment") == "delivery":
            try:
                payload["address"] = format_delivery_address(
                    payload.get("address", ""), payload.get("house_number", "")
                )
            except ValueError as exc:
                raise InvalidOrder(str(exc)) from exc
        raw_idempotency_key = cast(Any, payload).get("idempotency_key")
        idempotency_key = (
            f"{profile['id']}:{raw_idempotency_key}"
            if isinstance(raw_idempotency_key, str) and 1 <= len(raw_idempotency_key) <= 100
            else None
        )
        order = build_order(payload, telegram_name=customer.full_name, products=get_products(DATABASE_PATH))
        if order.fulfillment == "delivery" and (order.lat is None or order.lng is None):
            raise InvalidOrder("Yetkazib berish uchun xaritada joylashuvingizni yuboring.")
        if order.payment_method == "telegram" and payment_config() is None:
            raise InvalidOrder("Telegram to'lovi hozircha sozlanmagan.")
    except (json.JSONDecodeError, InvalidOrder) as exc:
        await message.answer(str(exc) or "Buyurtmani tekshirib qayta yuboring.")
        return
    order_id = save_order(
        order,
        customer.id,
        customer.username or "",
        DATABASE_PATH,
        user_id=cast(int, profile["id"]),
        idempotency_key=idempotency_key,
    )
    if order.lat is not None and order.lng is not None:
        add_saved_address(
            DATABASE_PATH,
            cast(int, profile["id"]),
            order.lat,
            order.lng,
            order.address,
        )
    await sync_order_reports(DATABASE_PATH)
    admin_notified = await notify_admin(
        bot, ADMIN_CHAT_ID, order_id, order, customer.id
    )
    if order.payment_method == "telegram":
        try:
            await send_order_invoice(bot, DATABASE_PATH, order_id, customer.id, order.total)
        except Exception:
            logger.exception("Telegram invoice yuborilmadi (#%s)", order_id)

    if admin_notified:
        response = (
            f"Buyurtmangiz qabul qilindi! Raqami: #{order_id}. "
            f"Jami: {format_price(order.total)} so'm. Tez orada siz bilan bog'lanamiz."
        )
    else:
        response = (
            f"Buyurtma #{order_id} saqlandi, ammo admin'ga xabar yetkazilmadi. "
            "Iltimos, do'kon bilan boshqa usulda bog'laning."
        )
    await message.answer(response)


async def health(request: web.Request) -> web.Response:
    return web.json_response(
        {"status": "ok", "service": request.app["service_name"]}
    )


async def api_config(request: web.Request) -> web.Response:
    config = payment_config()
    profile_data = None
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if init_data:
        try:
            telegram_user = validate_telegram_init_data(init_data)
            telegram_id = telegram_user["id"]
            if isinstance(telegram_id, int) and not isinstance(telegram_id, bool):
                profile = get_customer_by_telegram(DATABASE_PATH, telegram_id)
                if profile and profile.get("name") and profile.get("phone"):
                    profile_data = {"name": profile["name"], "phone": profile["phone"]}
        except InvalidInitData:
            profile_data = None
    return web.json_response({
        "telegram_payment_enabled": config is not None,
        "currency": config[1] if config else "UZS",
        "profile": profile_data,
    })


async def api_products(request: web.Request) -> web.Response:
    products = get_products(DATABASE_PATH)
    response_products: list[dict[str, object]] = []
    for product_id, product in products.items():
        photo = str(product.get("photo_file_id", ""))
        default_image = PRODUCTS[product_id]["image"] if product_id in PRODUCTS else ""
        image = photo if photo.startswith("https://") else (
            f"/api/products/{product_id}/image" if photo else default_image
        )
        response_products.append({
            "id": product_id,
            "name": str(product["name"]),
            "price": int(cast(int, product["price"])),
            "description": str(product.get("description", "")),
            "image": image,
            "is_available": bool(product.get("is_available", True)),
        })
    return web.json_response({"products": response_products})


async def api_product_image(request: web.Request) -> web.Response:
    product = get_products(DATABASE_PATH).get(request.match_info["product_id"])
    photo_id = str(product.get("photo_file_id", "")) if product else ""
    if not photo_id or photo_id.startswith("https://"):
        raise web.HTTPNotFound()
    bot = request.app["bot"]
    telegram_file = await bot.get_file(photo_id)
    if not telegram_file.file_path:
        raise web.HTTPNotFound()
    image = BytesIO()
    await bot.download_file(telegram_file.file_path, destination=image)
    return web.Response(
        body=image.getvalue(),
        content_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(request.app["index_path"])


async def api_create_order(request: web.Request) -> web.Response:
    bot = request.app["bot"]
    try:
        raw_payload = await request.json()
        if not isinstance(raw_payload, dict):
            raise InvalidOrder("Buyurtma ma'lumotlari noto'g'ri.")
        payload = cast(dict[str, Any], raw_payload)
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        telegram_user = validate_telegram_init_data(init_data)
        order_id, total, admin_status, invoice_sent = await save_and_notify_order(
            bot, payload, telegram_user
        )
        return web.json_response(
            {
                "ok": True,
                "order_id": order_id,
                "total": total,
                "admin_notified": admin_status,
                "payment": {
                    "method": payload.get("payment_method", "on_receipt"),
                    "invoice_sent": invoice_sent,
                },
            }
        )
    except (InvalidInitData, InvalidOrder, json.JSONDecodeError) as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except Exception:
        logger.exception("Mini App buyurtmasini qabul qilib bo'lmadi")
        return web.json_response(
            {"ok": False, "error": "Buyurtmani saqlab bo'lmadi. Qayta urinib ko'ring."},
            status=500,
        )


async def serve_webapp(runner: web.AppRunner) -> None:
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info("Mini App server http://localhost:%s manzilda ishga tushdi", PORT)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN .env faylida ko'rsatilishi kerak.")
    if not ADMIN_CHAT_ID:
        logger.warning("ADMIN_CHAT_ID is empty; order notifications are disabled.")
    elif not parse_admin_chat_ids(ADMIN_CHAT_ID):
        logger.error("ADMIN_CHAT_ID contains no valid numeric chat IDs.")
    else:
        try:
            int(ADMIN_CHAT_ID)
        except ValueError:
            logger.error("ADMIN_CHAT_ID must be a numeric Telegram chat ID.")
    if os.getenv("SHEET_ID", "").strip() and not (
        os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    ):
        logger.warning(
            "SHEET_ID is configured, but Google service-account credentials are missing."
        )

    bot = Bot(token=BOT_TOKEN)
    dispatcher = Dispatcher(
        database_path=DATABASE_PATH,
        admin_chat_id=ADMIN_CHAT_ID,
        webapp_url=WEBAPP_URL,
    )
    dispatcher.include_routers(
        router, shop_router, customer_features_router, business_features_router, operations_router,
        telegram_payments_router,
    )

    app = web.Application()
    app["bot"] = bot
    app["service_name"] = "coffee_bot"
    app["index_path"] = ROOT / "webapp" / "index.html"
    app.router.add_get("/health", health)
    app.router.add_get("/api/config", api_config)
    app.router.add_get("/api/products", api_products)
    app.router.add_get("/api/products/{product_id}/image", api_product_image)
    app.router.add_post("/api/orders", api_create_order)
    app.router.add_static("/assets/", ROOT / "webapp", show_index=False)
    app.router.add_get("/", index)
    runner = web.AppRunner(app)
    await serve_webapp(runner)
    sheets_retry_task = asyncio.create_task(
        retry_pending_order_reports(DATABASE_PATH)
    )

    if WEBAPP_URL and urlparse(WEBAPP_URL).scheme == "https":
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Mini App",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            )
        except Exception:
            logger.exception("Telegram Mini App menyu tugmasini sozlab bo'lmadi")
    elif WEBAPP_URL:
        logger.warning("WEBAPP_URL HTTPS bo'lishi kerak; Telegram tugmasi sozlanmadi")

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        polling_runner = cast(
            Callable[..., Awaitable[None]],
            getattr(dispatcher, "start_polling"),
        )
        await polling_runner(bot)
    finally:
        sheets_retry_task.cancel()
        await asyncio.gather(sheets_retry_task, return_exceptions=True)
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass