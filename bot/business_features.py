import asyncio
import html
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.order_store import (
    get_customer_by_telegram,
    get_daily_statistics,
    get_latest_customer_order,
    get_products,
    is_admin,
    list_broadcast_recipients,
    mark_broadcast_blocked,
    set_customer_language,
)
from bot.orders import format_price
from bot.telegram_shop import cart_keyboard, cart_message_text, set_cart

router = Router()
logger = logging.getLogger("ur_somsa_bot.business_features")


class BroadcastState(StatesGroup):
    content = State()
    confirm = State()


def _language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="O'zbekcha", callback_data="language:set:uz")],
        [InlineKeyboardButton(text="Русский", callback_data="language:set:ru")],
    ])


@router.message(F.text.in_({"🌐 Til / Язык", "🌐 Язык / Til"}))
async def choose_language(message: Message, database_path: Path) -> None:
    customer = message.from_user
    profile = get_customer_by_telegram(database_path, customer.id) if customer else None
    if profile is None:
        await message.answer("Avval /start orqali ro'yxatdan o'ting.")
        return
    if profile.get("language") == "ru":
        await message.answer("Выберите язык (сейчас: Русский):", reply_markup=_language_keyboard())
    else:
        await message.answer("Tilni tanlang (hozirgi: O'zbekcha):", reply_markup=_language_keyboard())


@router.callback_query(F.data.startswith("language:set:"))
async def save_language(callback: CallbackQuery, database_path: Path) -> None:
    language = (callback.data or "").rsplit(":", 1)[-1]
    profile = get_customer_by_telegram(database_path, callback.from_user.id)
    if profile is None or not set_customer_language(database_path, callback.from_user.id, language):
        await callback.answer("Til sozlamasi saqlanmadi.", show_alert=True)
        return
    await callback.answer("Язык сохранён." if language == "ru" else "Til saqlandi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            "Язык интерфейса сохранён." if language == "ru" else "Interfeys tili saqlandi."
        )


@router.message(F.text.in_({"🔁 Oxirgi buyurtma", "🔁 Повторить заказ"}))
async def repeat_last_order(message: Message, database_path: Path) -> None:
    customer = message.from_user
    profile = get_customer_by_telegram(database_path, customer.id) if customer else None
    if customer is None or profile is None:
        await message.answer("Avval /start orqali ro'yxatdan o'ting.")
        return
    order = get_latest_customer_order(database_path, int(profile["id"]))
    russian = profile.get("language") == "ru"
    if order is None:
        await message.answer("Не найден заказ для повтора." if russian else "Takrorlash uchun buyurtma topilmadi.")
        return
    products = get_products(database_path)
    try:
        items = json.loads(str(order["items_json"]))
    except (TypeError, json.JSONDecodeError):
        items = []
    cart: dict[str, int] = {}
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            product_id = item.get("product_id")
            quantity = item.get("quantity")
            if (
                isinstance(product_id, str)
                and product_id in products
                and isinstance(quantity, int)
                and not isinstance(quantity, bool)
                and 1 <= quantity <= 20
            ):
                cart[product_id] = quantity
    if not cart:
        await message.answer("Товары из последнего заказа сейчас недоступны." if russian else "Oxirgi buyurtmadagi mahsulotlar hozir mavjud emas.")
        return
    set_cart(customer.id, cart)
    await message.answer(
        ("Последний заказ добавлен в корзину. Использованы текущие цены.\n\n" if russian else "Oxirgi buyurtmangiz savatga qo'shildi. Narxlar joriy katalog bo'yicha hisoblandi.\n\n")
        + cart_message_text(cart, products, str(profile.get("language", "uz"))),
        reply_markup=cart_keyboard(cart, products, str(profile.get("language", "uz"))),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin:stats")
async def show_daily_statistics(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    try:
        timezone = ZoneInfo(os.getenv("BUSINESS_TIMEZONE", "Asia/Tashkent"))
    except Exception:
        timezone = ZoneInfo("Asia/Tashkent")
    day = datetime.now(timezone).date().isoformat()
    stats = get_daily_statistics(database_path, day)
    top_product = str(stats["top_product"]) or "Ma'lumot yo'q"
    text = (
        f"📊 <b>{day} statistikasi</b>\n"
        f"Tushum: {format_price(int(stats['revenue']))} so'm\n"
        f"Yetkazilgan buyurtmalar: {int(stats['orders'])}\n"
        f"Mijozlar: {int(stats['customers'])}\n"
        f"Eng ko'p sotilgan: {html.escape(top_product)} ({int(stats['top_product_quantity'])} ta)"
    )
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(text, parse_mode="HTML")


@router.callback_query(F.data == "admin:broadcast")
async def begin_broadcast(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await state.clear()
    await state.set_state(BroadcastState.content)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer("Mijozlarga yuboriladigan matn yoki rasmli xabarni yuboring. /cancel")


@router.message(BroadcastState.content)
async def capture_broadcast(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    if not message.text and not message.photo:
        await message.answer("Faqat matn yoki rasmli xabar yuboring.")
        return
    recipients = list_broadcast_recipients(database_path)
    await state.update_data(chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(BroadcastState.confirm)
    await message.answer(
        f"Xabar {len(recipients)} mijozga navbat bilan yuborilsinmi?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Yuborish", callback_data="admin:broadcast:send"),
            InlineKeyboardButton(text="Bekor qilish", callback_data="admin:broadcast:cancel"),
        ]]),
    )


@router.callback_query(F.data == "admin:broadcast:cancel")
async def cancel_broadcast(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await state.clear()
    await callback.answer("Bekor qilindi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Xabar yuborish bekor qilindi.")


@router.callback_query(F.data == "admin:broadcast:send")
async def send_broadcast(
    callback: CallbackQuery, state: FSMContext, bot: Bot, database_path: Path
) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    data = await state.get_data()
    if not data.get("chat_id") or not data.get("message_id"):
        await callback.answer("Yuboriladigan xabar topilmadi.", show_alert=True)
        return
    recipients = list_broadcast_recipients(database_path)
    sent = blocked = failed = 0
    await callback.answer("Yuborish boshlandi.")
    for index, recipient in enumerate(recipients):
        try:
            await bot.copy_message(
                chat_id=recipient,
                from_chat_id=int(data["chat_id"]),
                message_id=int(data["message_id"]),
            )
            sent += 1
        except TelegramForbiddenError:
            mark_broadcast_blocked(database_path, recipient)
            blocked += 1
        except Exception:
            logger.exception("Broadcast xabari yuborilmadi")
            failed += 1
        if index + 1 < len(recipients):
            await asyncio.sleep(0.05)
    await state.clear()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            f"Yuborish yakunlandi. Yetkazildi: {sent}; bot bloklangan: {blocked}; xato: {failed}."
        )
