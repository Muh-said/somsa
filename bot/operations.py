import html
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.order_actions import admin_order_keyboard
from bot.orders import format_price
from bot.order_store import (
    add_courier,
    claim_delivery_order,
    get_delivery_order,
    is_admin,
    is_courier,
    list_available_delivery_orders,
    list_courier_delivery_orders,
    list_couriers,
    remove_courier,
    transition_order_status,
)

router = Router()
logger = logging.getLogger("coffee_bot.operations")
STATUS_LABELS = {
    "new": "Yangi", "confirmed": "Qabul qilindi", "preparing": "Tayyorlanmoqda",
    "ready": "Tayyor", "on_the_way": "Yo'lda", "delivered": "Yetkazildi",
    "cancelled": "Bekor qilindi",
}


class CourierAdminState(StatesGroup):
    identifier = State()


def courier_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Kuryer qo'shish", callback_data="ops:courier:add")],
        [InlineKeyboardButton(text="Kuryerni olib tashlash", callback_data="ops:courier:remove")],
    ])


def courier_menu_keyboard(new_count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Yangi buyurtmalar ({new_count})", callback_data="ops:courier:new")],
        [InlineKeyboardButton(text="Mening buyurtmalarim", callback_data="ops:courier:mine")],
    ])


def _order_text(order: dict[str, Any]) -> str:
    try:
        raw_items = json.loads(str(order.get("items_json", "[]")))
    except (TypeError, json.JSONDecodeError):
        raw_items = []
    items = []
    if isinstance(raw_items, list):
        for item in raw_items:
            if isinstance(item, dict):
                items.append(
                    f"• {html.escape(str(item.get('name', '')))} × {int(item.get('quantity', 0))}"
                )
    lines = [
        f"<b>Buyurtma #{html.escape(str(order['order_id']))}</b>",
        f"Holati: {STATUS_LABELS.get(str(order.get('status')), str(order.get('status')))}",
        f"Mijoz: {html.escape(str(order.get('customer_name', '')))}",
        f"Telefon: {html.escape(str(order.get('order_phone') or order.get('phone', '')))}",
        f"Jami: {format_price(int(order.get('total', 0)))} so'm",
        f"To'lov: {html.escape(str(order.get('payment_status', 'unpaid')))}",
        f"Manzil: {html.escape(str(order.get('address', '')))}",
    ]
    if order.get("note"):
        lines.append(f"Izoh: {html.escape(str(order['note']))}")
    lines.extend(["", *items])
    return "\n".join(lines)


def _courier_order_keyboard(order: dict[str, Any]) -> InlineKeyboardMarkup:
    order_id = str(order["order_id"])
    rows = []
    lat, lng = order.get("lat"), order.get("lng")
    if lat is not None and lng is not None:
        coordinates = f"{lat},{lng}"
        rows.append([
            InlineKeyboardButton(
                text="Google Maps", url=f"https://www.google.com/maps/search/?api=1&query={quote(coordinates)}"
            ),
            InlineKeyboardButton(
                text="Yo'nalish", url=f"https://www.google.com/maps/dir/?api=1&destination={quote(coordinates)}"
            ),
        ])
    rows.append([
        InlineKeyboardButton(text="Yo'ldaman", callback_data=f"ops:courier:status:{order_id}:on_the_way"),
        InlineKeyboardButton(text="Yetkazildi", callback_data=f"ops:courier:status:{order_id}:delivered"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _notify_customer(bot: Bot, order: dict[str, Any], status: str) -> None:
    customer_id = order.get("customer_telegram_id")
    if not isinstance(customer_id, int):
        return
    try:
        await bot.send_message(
            customer_id,
            f"Buyurtma #{order['order_id']} holati: {STATUS_LABELS.get(status, status)}.",
        )
    except Exception:
        logger.exception("Buyurtma holati mijozga yetkazilmadi (#%s)", order.get("order_id"))


async def _show_courier_order(
    bot: Bot, chat_id: int, order: dict[str, Any], *, message: Message | None = None
) -> None:
    text = _order_text(order)
    keyboard = _courier_order_keyboard(order)
    if message is not None:
        await message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    else:
        await bot.send_message(chat_id, text, reply_markup=keyboard, parse_mode="HTML")
    lat, lng = order.get("lat"), order.get("lng")
    if lat is not None and lng is not None:
        await bot.send_location(chat_id, latitude=float(lat), longitude=float(lng))


@router.callback_query(F.data == "ops:couriers")
async def show_courier_admin_menu(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Kuryerlarni boshqarish:", reply_markup=courier_admin_keyboard())


@router.callback_query(F.data == "ops:courier:add")
async def begin_add_courier(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await state.set_state(CourierAdminState.identifier)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer("Kuryerning Telegram ID raqami yoki ro'yxatdan o'tgan telefonini yuboring.")


@router.message(CourierAdminState.identifier)
async def save_courier(message: Message, state: FSMContext, database_path: Path) -> None:
    admin = message.from_user
    if admin is None or not is_admin(database_path, admin.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    identifier = (message.text or "").strip()
    courier_id = add_courier(database_path, identifier, admin.id) if identifier else None
    if courier_id is None:
        await message.answer("Kuryer topilmadi. Telegram ID yoki ro'yxatdan o'tgan telefonni tekshiring.")
        return
    await state.clear()
    await message.answer(f"Kuryer {courier_id} qo'shildi.", reply_markup=courier_admin_keyboard())


@router.callback_query(F.data == "ops:courier:remove")
async def choose_courier_to_remove(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    rows = [[InlineKeyboardButton(
        text=f"{item['name'] or item['phone'] or item['telegram_id']} · {item['telegram_id']}",
        callback_data=f"ops:courier:remove:{item['telegram_id']}",
    )] for item in list_couriers(database_path)]
    rows.append([InlineKeyboardButton(text="Orqaga", callback_data="ops:couriers")])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Olib tashlash uchun kuryerni tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.regexp(r"^ops:courier:remove:\d+$"))
async def remove_courier_handler(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    courier_id = int((callback.data or "").rsplit(":", 1)[-1])
    if not remove_courier(database_path, courier_id):
        await callback.answer("Kuryer ro'yxatda topilmadi.", show_alert=True)
        return
    await callback.answer("Kuryer olib tashlandi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Kuryer olib tashlandi.", reply_markup=courier_admin_keyboard())


@router.message(F.text == "🚚 Kuryer menyusi")
async def open_courier_menu(message: Message, database_path: Path) -> None:
    user = message.from_user
    if user is None or not is_courier(database_path, user.id):
        await message.answer("Kuryerlar uchun ruxsat yo'q.")
        return
    count = len(list_available_delivery_orders(database_path))
    await message.answer("Kuryer buyurtmalari:", reply_markup=courier_menu_keyboard(count))


@router.callback_query(F.data == "ops:courier:new")
async def show_available_orders(callback: CallbackQuery, database_path: Path) -> None:
    if not is_courier(database_path, callback.from_user.id):
        await callback.answer("Kuryerlar uchun ruxsat yo'q.", show_alert=True)
        return
    orders = list_available_delivery_orders(database_path)
    rows = [[InlineKeyboardButton(
        text=f"#{order['order_id']} · {order['customer_name']} · {format_price(int(order['total']))} so'm",
        callback_data=f"ops:courier:claim:{order['order_id']}",
    )] for order in orders]
    rows.append([InlineKeyboardButton(text="Mening buyurtmalarim", callback_data="ops:courier:mine")])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            f"Yangi yetkazmalar: {len(orders)}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )


@router.callback_query(F.data.startswith("ops:courier:claim:"))
async def claim_order(callback: CallbackQuery, bot: Bot, database_path: Path) -> None:
    if not is_courier(database_path, callback.from_user.id):
        await callback.answer("Kuryerlar uchun ruxsat yo'q.", show_alert=True)
        return
    order_id = (callback.data or "").rsplit(":", 1)[-1]
    if not claim_delivery_order(database_path, order_id, callback.from_user.id):
        await callback.answer("Buyurtmani boshqa kuryer oldi yoki u endi mavjud emas.", show_alert=True)
        return
    order = get_delivery_order(database_path, order_id)
    if order and order["status"] == "new":
        changed = transition_order_status(database_path, order_id, "confirmed")
        if changed:
            await _notify_customer(bot, changed, "confirmed")
    await callback.answer("Buyurtma sizga biriktirildi.")
    if order and isinstance(callback.message, Message):
        updated = get_delivery_order(database_path, order_id) or order
        await _show_courier_order(bot, callback.message.chat.id, updated, message=callback.message)


@router.callback_query(F.data == "ops:courier:mine")
async def show_my_orders(callback: CallbackQuery, database_path: Path) -> None:
    if not is_courier(database_path, callback.from_user.id):
        await callback.answer("Kuryerlar uchun ruxsat yo'q.", show_alert=True)
        return
    orders = list_courier_delivery_orders(database_path, callback.from_user.id)
    rows = [[InlineKeyboardButton(
        text=f"#{order['order_id']} · {STATUS_LABELS.get(str(order['status']), str(order['status']))}",
        callback_data=f"ops:courier:open:{order['order_id']}",
    )] for order in orders]
    rows.append([InlineKeyboardButton(text="Yangi buyurtmalar", callback_data="ops:courier:new")])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Mening buyurtmalarim:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("ops:courier:open:"))
async def open_my_order(callback: CallbackQuery, bot: Bot, database_path: Path) -> None:
    if not is_courier(database_path, callback.from_user.id):
        await callback.answer("Kuryerlar uchun ruxsat yo'q.", show_alert=True)
        return
    order_id = (callback.data or "").rsplit(":", 1)[-1]
    order = get_delivery_order(database_path, order_id)
    if order is None or order["courier_id"] != callback.from_user.id:
        await callback.answer("Buyurtma sizga biriktirilmagan.", show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await _show_courier_order(bot, callback.message.chat.id, order, message=callback.message)


@router.callback_query(F.data.startswith("ops:courier:status:"))
async def courier_update_status(callback: CallbackQuery, bot: Bot, database_path: Path) -> None:
    if not is_courier(database_path, callback.from_user.id):
        await callback.answer("Kuryerlar uchun ruxsat yo'q.", show_alert=True)
        return
    _, _, _, order_id, status = (callback.data or "").split(":", 4)
    order = get_delivery_order(database_path, order_id)
    if order is None or order["courier_id"] != callback.from_user.id:
        await callback.answer("Buyurtma sizga biriktirilmagan.", show_alert=True)
        return
    changed = transition_order_status(database_path, order_id, status)
    if changed is None:
        await callback.answer("Bu holatga o'tish mumkin emas yoki holat allaqachon yangilangan.", show_alert=True)
        return
    await _notify_customer(bot, changed, status)
    await callback.answer("Holat yangilandi.")
    if isinstance(callback.message, Message):
        updated = get_delivery_order(database_path, order_id) or order
        await _show_courier_order(bot, callback.message.chat.id, updated, message=callback.message)


@router.callback_query(F.data.startswith("order:status:"))
async def admin_update_order_status(callback: CallbackQuery, bot: Bot, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    _, _, order_id, status = (callback.data or "").split(":", 3)
    changed = transition_order_status(database_path, order_id, status)
    if changed is None:
        await callback.answer("Bu status o'zgarishi allaqachon bajarilgan yoki ruxsat etilmagan.")
        return
    await _notify_customer(bot, changed, status)
    await callback.answer("Buyurtma holati yangilandi.")
    if isinstance(callback.message, Message):
        order = get_delivery_order(database_path, order_id)
        await callback.message.edit_reply_markup(
            reply_markup=admin_order_keyboard(
                order_id,
                click_payment=bool(
                    order
                    and order.get("payment_method") == "click"
                    and order.get("payment_status") == "unpaid"
                ),
            )
        )