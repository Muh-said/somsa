from urllib.parse import urlparse

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo


def main_menu_keyboard(webapp_url: str) -> ReplyKeyboardMarkup:
    buttons = [KeyboardButton(text="🛒 Botda buyurtma")]
    if webapp_url and urlparse(webapp_url).scheme == "https":
        buttons.append(
            KeyboardButton(
                text="Mini App",
                web_app=WebAppInfo(url=webapp_url),
            )
        )
    return ReplyKeyboardMarkup(
        keyboard=[buttons],
        resize_keyboard=True,
        is_persistent=True,
    )