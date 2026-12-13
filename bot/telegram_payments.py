import os
import re
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from bot.google_sheets import sync_order_reports
from bot.order_store import get_invoice_order, mark_telegram_payment_paid

router = Router()
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


def payment_config() -> tuple[str, str, int] | None:
    token = os.getenv("PAYMENT_PROVIDER_TOKEN", "").strip()
    currency = os.getenv("PAYMENT_CURRENCY", "UZS").strip().upper()
    try:
        minor_unit = int(os.getenv("PAYMENT_MINOR_UNIT", "100"))
    except ValueError:
        return None
    if not token or not _CURRENCY_PATTERN.fullmatch(currency) or minor_unit <= 0:
        return None
    return token, currency, minor_unit


async def send_order_invoice(
    bot: Bot, database_path: Path, order_id: str, telegram_id: int, total: int
) -> bool:
    config = payment_config()
    order = get_invoice_order(database_path, order_id, telegram_id)
    if config is None or order is None or order["status"] == "cancelled" or order["payment_method"] != "telegram" or order["payment_status"] != "unpaid" or int(order["total"]) != total:
        return False
    token, currency, minor_unit = config
    await bot.send_invoice(
        chat_id=telegram_id,
        title="Buyurtma to'lovi",
        description=f"Buyurtma #{order_id}",
        payload=f"order:{order_id}",
        provider_token=token,
        currency=currency,
        prices=[LabeledPrice(label=f"Buyurtma #{order_id}", amount=total * minor_unit)],
    )
    return True


@router.callback_query(F.data.startswith("payment:invoice:"))
async def retry_order_invoice(callback: CallbackQuery, bot: Bot, database_path: Path) -> None:
    order_id = (callback.data or "").rsplit(":", 1)[-1]
    order = get_invoice_order(database_path, order_id, callback.from_user.id)
    if order is None or order["payment_status"] != "unpaid" or order["status"] == "cancelled":
        await callback.answer("To'lov buyurtmasi topilmadi yoki allaqachon to'langan.", show_alert=True)
        return
    try:
        sent = await send_order_invoice(
            bot, database_path, order_id, callback.from_user.id, int(order["total"])
        )
    except Exception:
        sent = False
    await callback.answer(
        "Invoice yuborildi." if sent else "Invoice hozir yuborilmadi. Keyinroq qayta urinib ko'ring.",
        show_alert=not sent,
    )


@router.pre_checkout_query()
async def confirm_pre_checkout(query: PreCheckoutQuery, bot: Bot, database_path: Path) -> None:
    config = payment_config()
    payload = query.invoice_payload
    order_id = payload.removeprefix("order:") if payload.startswith("order:") else ""
    order = get_invoice_order(database_path, order_id, query.from_user.id) if order_id else None
    valid = bool(
        config
        and order
        and order["payment_method"] == "telegram"
        and order["payment_status"] == "unpaid"
        and order["status"] != "cancelled"
        and query.currency == config[1]
        and query.total_amount == int(order["total"]) * config[2]
    )
    await query.answer(
        ok=valid,
        error_message=None if valid else "Buyurtma yoki to'lov ma'lumotlari eskirgan. Botdan yangi to'lov so'rang.",
    )


@router.message(F.successful_payment)
async def record_successful_payment(message: Message, database_path: Path) -> None:
    customer = message.from_user
    payment = message.successful_payment
    config = payment_config()
    if customer is None or payment is None or config is None:
        return
    payload = payment.invoice_payload
    if not payload.startswith("order:"):
        return
    order_id = payload.removeprefix("order:")
    result = mark_telegram_payment_paid(
        database_path,
        order_id,
        customer.id,
        payment.total_amount,
        payment.currency,
        config[1],
        config[2],
        payment.provider_payment_charge_id,
    )
    if result is None:
        await message.answer("To'lovni bog'lay olmadim. Buyurtma raqamini admin'ga yuboring.")
        return
    await sync_order_reports(database_path)
    await message.answer(f"✅ #{order_id} buyurtma uchun to'lov qabul qilindi. Rahmat!")