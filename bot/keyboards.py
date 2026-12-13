from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def main_menu_keyboard(
    webapp_url: str, *, is_admin: bool = False, is_courier: bool = False
) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🛒 Botda buyurtma")],
        [KeyboardButton(text="📦 Buyurtmalarim")],
    ]
    if is_admin:
        rows.append([KeyboardButton(text="⚙️ Mahsulotlar")])
    if is_courier:
        rows.append([KeyboardButton(text="🚚 Kuryer menyusi")])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
    )