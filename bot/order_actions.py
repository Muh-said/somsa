from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def admin_order_keyboard(order_id: str, *, click_payment: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="Qabul qildim", callback_data=f"order:status:{order_id}:confirmed"),
            InlineKeyboardButton(text="Tayyor", callback_data=f"order:status:{order_id}:ready"),
        ],
        [
            InlineKeyboardButton(text="Yetkazildi", callback_data=f"order:status:{order_id}:delivered"),
            InlineKeyboardButton(text="Bekor qilish", callback_data=f"order:status:{order_id}:cancelled"),
        ],
    ]
    if click_payment:
        rows.append([
            InlineKeyboardButton(text="✅ To'lov tushdi", callback_data=f"pay:ok:{order_id}"),
            InlineKeyboardButton(text="❌ To'lov bekor", callback_data=f"pay:no:{order_id}"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)