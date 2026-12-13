from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def main_menu_keyboard(
    webapp_url: str, *, is_admin: bool = False, is_courier: bool = False,
    language: str = "uz",
) -> ReplyKeyboardMarkup:
    is_russian = language == "ru"
    rows = [
        [KeyboardButton(text="🛒 Заказать в боте" if is_russian else "🛒 Botda buyurtma")],
        [KeyboardButton(text="📦 Мои заказы" if is_russian else "📦 Buyurtmalarim")],
        [KeyboardButton(text="🔁 Повторить заказ" if is_russian else "🔁 Oxirgi buyurtma")],
        [KeyboardButton(text="🌐 Язык / Til" if is_russian else "🌐 Til / Язык")],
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