"""Click payment: customer transfers to the cafe's Click card, admin confirms."""
import logging
import os
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.google_sheets import sync_order_reports
from bot.notifications import parse_admin_chat_ids
from bot.order_actions import admin_order_keyboard
from bot.order_store import is_admin, set_payment_status

logger = logging.getLogger("ur_somsa_bot.payments")
router = Router()


def click_card() -> dict[str, str] | None:
    """Card details from .env, or None when Click is not configured."""
    number = "".join(ch for ch in os.getenv("CLICK_CARD_NUMBER", "") if ch.isdigit())
    if len(number) < 16:
        return None
    return {
        "number": " ".join(number[i : i + 4] for i in range(0, len(number), 4)),
        "holder": os.getenv("CLICK_CARD_HOLDER", "").strip(),
    }


def payment_review_keyboard(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ To'lov tushdi", callback_data=f"pay:ok:{order_id}"),
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"pay:no:{order_id}"),
            ]
        ]
    )


@router.callback_query(F.data.startswith("pay:"))
async def review_payment(
    callback: CallbackQuery, bot: Bot, database_path: Path, admin_chat_id: str
) -> None:
    message = callback.message
    if (
        not admin_chat_id
        or not isinstance(message, Message)
        or message.chat.id not in parse_admin_chat_ids(admin_chat_id)
        or not is_admin(database_path, callback.from_user.id)
    ):
        await callback.answer("Ruxsat yo'q.", show_alert=True)
        return
    _, action, order_id = (callback.data or "").split(":", 2)
    if action not in {"ok", "no"}:
        await callback.answer("To'lov amali noto'g'ri.", show_alert=True)
        return
    status = "paid" if action == "ok" else "cancelled"
    order = set_payment_status(database_path, order_id, status)
    if order is None:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    await callback.answer("Saqlandi.")
    verdict = "✅ To'lov tasdiqlandi" if status == "paid" else "❌ To'lov bekor qilindi"
    previous_text = message.html_text or ""
    await message.edit_text(
        f"{previous_text}\n\n<b>{verdict}</b>",
        parse_mode="HTML",
        reply_markup=admin_order_keyboard(order_id),
    )
    text = (
        f"✅ #{order_id} buyurtma uchun to'lov qabul qilindi. Rahmat!"
        if status == "paid"
        else f"❌ #{order_id} buyurtma uchun to'lov tasdiqlanmadi. Iltimos, do'kon bilan bog'laning."
    )
    try:
        await bot.send_message(order["telegram_id"], text)
    except Exception:
        logger.exception("Mijozga to'lov xabari yuborilmadi (#%s)", order_id)
    await sync_order_reports(database_path)
