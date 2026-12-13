import logging

from aiogram import Bot

from bot.order_store import format_order
from bot.orders import Order
from bot.payments import payment_review_keyboard

logger = logging.getLogger("ur_somsa_bot.notifications")


async def notify_admin(
    bot: Bot,
    admin_chat_id: str,
    order_id: str,
    order: Order,
    telegram_id: int,
) -> bool:
    if not admin_chat_id:
        logger.error(
            "ADMIN_CHAT_ID is empty; order #%s was saved but not sent to an admin.",
            order_id,
        )
        return False

    try:
        chat_id = int(admin_chat_id)
    except ValueError:
        logger.error(
            "ADMIN_CHAT_ID must be a numeric Telegram chat ID; order #%s was not sent.",
            order_id,
        )
        return False

    try:
        await bot.send_message(
            chat_id,
            format_order(order_id, order, telegram_id),
            parse_mode="HTML",
            reply_markup=(
                payment_review_keyboard(order_id)
                if order.payment_method == "click"
                else None
            ),
        )
    except Exception:
        logger.exception(
            "Could not deliver order #%s to ADMIN_CHAT_ID. "
            "Ensure the admin has started this bot and the ID is correct.",
            order_id,
        )
        return False
    return True