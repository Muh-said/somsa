import logging

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.order_store import format_order
from bot.order_actions import admin_order_keyboard
from bot.orders import Order

logger = logging.getLogger("ur_somsa_bot.notifications")


def parse_admin_chat_ids(admin_chat_ids: str) -> list[int]:
    parsed: list[int] = []
    for value in admin_chat_ids.split(","):
        value = value.strip()
        if not value:
            continue
        try:
            chat_id = int(value)
        except ValueError:
            logger.error("Ignoring non-numeric ADMIN_CHAT_ID entry.")
            continue
        if chat_id not in parsed:
            parsed.append(chat_id)
    return parsed


def _order_keyboard(order_id: str, order: Order) -> InlineKeyboardMarkup:
    keyboard = admin_order_keyboard(
        order_id, click_payment=order.payment_method == "click"
    )
    rows = [list(row) for row in keyboard.inline_keyboard]
    if order.fulfillment == "delivery" and order.lat is not None and order.lng is not None:
        rows.append([InlineKeyboardButton(
            text="📍 Google Maps",
            url=f"https://www.google.com/maps/search/?api=1&query={order.lat},{order.lng}",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def notify_admin(
    bot: Bot,
    admin_chat_id: str,
    order_id: str,
    order: Order,
    telegram_id: int,
) -> bool:
    chat_ids = parse_admin_chat_ids(admin_chat_id)
    if not chat_ids:
        logger.error(
            "ADMIN_CHAT_ID has no valid entries; order #%s was saved but not sent to an admin.",
            order_id,
        )
        return False

    all_notified = True
    for chat_id in chat_ids:
        try:
            await bot.send_message(
                chat_id,
                format_order(order_id, order, telegram_id),
                parse_mode="HTML",
                reply_markup=_order_keyboard(order_id, order),
            )
        except Exception:
            all_notified = False
            logger.exception(
                "Could not deliver order #%s to one configured admin chat. "
                "Ensure the admin has started this bot and the ID is correct.",
                order_id,
            )
    return all_notified