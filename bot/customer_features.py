import html
import json
from pathlib import Path
from typing import Any, cast

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.order_store import (
    create_product,
    deactivate_product,
    get_customer_by_telegram,
    get_customer_order,
    get_products,
    is_admin,
    list_customer_orders,
    set_product_availability,
    update_product,
)
from bot.orders import format_price

router = Router()
PAGE_SIZE = 5
PRODUCT_PAGE_SIZE = 10
STATUS_LABELS = {
    "new": "Yangi",
    "confirmed": "Tasdiqlangan",
    "preparing": "Tayyorlanmoqda",
    "ready": "Tayyor",
    "on_the_way": "Yo'lda",
    "delivered": "Yetkazildi",
    "cancelled": "Bekor qilingan",
}
STATUS_LABELS_RU = {
    "new": "Новый", "confirmed": "Подтверждён", "preparing": "Готовится",
    "ready": "Готов", "on_the_way": "В пути", "delivered": "Доставлен",
    "cancelled": "Отменён",
}
EDIT_FIELDS = {
    "name": "Nomi",
    "price": "Narxi",
    "description": "Tavsifi",
    "photo_file_id": "Rasmi",
}


def _status_label(status: str, language: str) -> str:
    labels = STATUS_LABELS_RU if language == "ru" else STATUS_LABELS
    return labels.get(status, status)


class AddProductState(StatesGroup):
    name = State()
    price = State()
    description = State()
    photo = State()


class EditProductState(StatesGroup):
    value = State()
    confirm = State()


def _admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Mahsulot qo'shish", callback_data="admin:add")],
        [InlineKeyboardButton(text="Mahsulotlar ro'yxati", callback_data="admin:products:0")],
        [InlineKeyboardButton(text="Tahrirlash", callback_data="admin:edit:0")],
        [InlineKeyboardButton(text="O'chirish", callback_data="admin:delete:0")],
        [InlineKeyboardButton(text="Mahsulot mavjudligi", callback_data="admin:stock:0")],
        [InlineKeyboardButton(text="Bugungi statistika", callback_data="admin:stats")],
        [InlineKeyboardButton(text="Mijozlarga xabar", callback_data="admin:broadcast")],
        [InlineKeyboardButton(text="Kuryerlarni boshqarish", callback_data="ops:couriers")],
    ])


async def _edit_admin_message(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if not isinstance(callback.message, Message):
        return
    if callback.message.photo:
        await callback.message.edit_caption(
            caption=text, reply_markup=reply_markup, parse_mode="HTML"
        )
    else:
        await callback.message.edit_text(
            text, reply_markup=reply_markup, parse_mode="HTML"
        )


def _product_picker(products: dict[str, dict[str, Any]], action: str, page: int) -> InlineKeyboardMarkup:
    entries = list(products.items())
    start = page * PRODUCT_PAGE_SIZE
    rows = [[InlineKeyboardButton(
        text=("✅ " if item.get("is_available", True) else "⛔ ")
        + f"{item['name']} · {format_price(int(item['price']))} so'm",
        callback_data=f"admin:select:{action}:{product_id}",
    )] for product_id, item in entries[start:start + PRODUCT_PAGE_SIZE]]
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="⬅️", callback_data=f"admin:{action}:{page - 1}"))
    if start + PRODUCT_PAGE_SIZE < len(entries):
        navigation.append(InlineKeyboardButton(text="➡️", callback_data=f"admin:{action}:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(text="Menyu", callback_data="admin:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == "📦 Buyurtmalarim")
@router.message(F.text == "📦 Мои заказы")
async def show_order_history(message: Message, database_path: Path) -> None:
    customer = message.from_user
    if customer is None:
        return
    profile = get_customer_by_telegram(database_path, customer.id)
    if profile is None:
        await message.answer("Avval /start orqali ro'yxatdan o'ting.")
        return
    russian = profile.get("language") == "ru"
    orders = list_customer_orders(database_path, cast(int, profile["id"]))
    if not orders:
        await message.answer("Пока заказов нет." if russian else "Hozircha buyurtmalaringiz yo'q.")
        return
    rows = [[InlineKeyboardButton(
        text=f"#{order['order_id']} · {format_price(cast(int, order['total']))} so'm · {_status_label(str(order['status']), 'ru' if russian else 'uz')}",
        callback_data=f"history:show:{order['order_id']}",
    )] for order in orders]
    if len(orders) == PAGE_SIZE:
        rows.append([InlineKeyboardButton(text="Далее ➡️" if russian else "Keyingi ➡️", callback_data="history:page:1")])
    await message.answer("📦 <b>Ваши заказы</b>" if russian else "📦 <b>Buyurtmalaringiz</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


@router.callback_query(F.data.startswith("history:page:"))
async def show_order_history_page(callback: CallbackQuery, database_path: Path) -> None:
    customer = get_customer_by_telegram(database_path, callback.from_user.id)
    if customer is None or callback.data is None or not isinstance(callback.message, Message):
        await callback.answer("Avval /start orqali ro'yxatdan o'ting.", show_alert=True)
        return
    russian = customer.get("language") == "ru"
    page = max(0, int(callback.data.rsplit(":", 1)[-1]))
    orders = list_customer_orders(database_path, cast(int, customer["id"]), page)
    rows = [[InlineKeyboardButton(
        text=f"#{order['order_id']} · {format_price(cast(int, order['total']))} so'm · {_status_label(str(order['status']), 'ru' if russian else 'uz')}",
        callback_data=f"history:show:{order['order_id']}",
    )] for order in orders]
    navigation: list[InlineKeyboardButton] = []
    if page:
        navigation.append(InlineKeyboardButton(text="⬅️ Назад" if russian else "⬅️ Oldingi", callback_data=f"history:page:{page - 1}"))
    if len(orders) == PAGE_SIZE:
        navigation.append(InlineKeyboardButton(text="Далее ➡️" if russian else "Keyingi ➡️", callback_data=f"history:page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    await callback.answer()
    await callback.message.edit_text("📦 <b>Ваши заказы</b>" if russian else "📦 <b>Buyurtmalaringiz</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


@router.callback_query(F.data.startswith("history:show:"))
async def show_order_detail(callback: CallbackQuery, database_path: Path) -> None:
    customer = get_customer_by_telegram(database_path, callback.from_user.id)
    order_id = (callback.data or "").rsplit(":", 1)[-1]
    order = get_customer_order(database_path, cast(int, customer["id"]), order_id) if customer else None
    if order is None or not isinstance(callback.message, Message):
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    russian = customer.get("language") == "ru" if customer else False
    try:
        parsed_items = json.loads(str(order["items_json"]))
    except (TypeError, json.JSONDecodeError):
        parsed_items = []
    items = cast(list[dict[str, Any]], parsed_items) if isinstance(parsed_items, list) else []
    lines = [f"• {html.escape(str(item['name']))} × {int(item['quantity'])} — {format_price(int(item['unit_price']) * int(item['quantity']))} so'm" for item in items]
    body = [
        f"<b>Buyurtma #{html.escape(order_id)}</b>",
        f"{'Дата' if russian else 'Sana'}: {html.escape(str(order['created_at']))}",
        f"{'Статус' if russian else 'Holati'}: {_status_label(str(order['status']), 'ru' if russian else 'uz')}",
        f"{'Оплата' if russian else 'To\'lov'}: {str(order['payment_method'])} · {str(order['payment_status'])}",
        f"{'Телефон' if russian else 'Telefon'}: {html.escape(str(order['order_phone']))}",
        f"{'Получение' if russian else 'Turi'}: {'Доставка' if russian and order['fulfillment'] == 'delivery' else 'Самовывоз' if russian else 'Yetkazib berish' if order['fulfillment'] == 'delivery' else 'Olib ketish'}",
    ]
    if order["address"]:
        body.append(f"{'Адрес' if russian else 'Manzil'}: {html.escape(str(order['address']))}")
    if order["note"]:
        body.append(f"{'Комментарий' if russian else 'Izoh'}: {html.escape(str(order['note']))}")
    body.extend(["", *lines, "", f"<b>Jami: {format_price(cast(int, order['total']))} so'm</b>"])
    await callback.answer()
    await callback.message.edit_text("\n".join(body), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ Заказы" if russian else "⬅️ Buyurtmalar", callback_data="history:page:0")
    ]]), parse_mode="HTML")


@router.message(F.text == "⚙️ Mahsulotlar")
async def open_admin_panel(message: Message, database_path: Path) -> None:
    customer = message.from_user
    if customer is None or not is_admin(database_path, customer.id):
        await message.answer("Bu bo'lim faqat admin uchun.")
        return
    await message.answer("Mahsulotlarni boshqarish:", reply_markup=_admin_menu())


@router.callback_query(F.data.regexp(r"^admin:products:\d+$"))
async def show_admin_products(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    page = int((callback.data or "admin:products:0").rsplit(":", 1)[-1])
    products = list(get_products(database_path, available_only=False).items())
    page_size = 5
    start = page * page_size
    if start >= len(products) and page:
        page = max(0, (len(products) - 1) // page_size)
        start = page * page_size
    await callback.answer()
    if not isinstance(callback.message, Message):
        return
    for product_id, product in products[start:start + page_size]:
        name = html.escape(str(product["name"]))
        description = html.escape(str(product.get("description", ""))[:500])
        stock = "Mavjud" if product.get("is_available", True) else "Tugagan"
        caption = f"<b>{name}</b> · {format_price(int(product['price']))} so'm\n{description}\n{stock}"
        actions = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Tahrirlash", callback_data=f"admin:select:edit:{product_id}"),
            InlineKeyboardButton(text="O'chirish", callback_data=f"admin:select:delete:{product_id}"),
        ]])
        photo = str(product.get("photo_file_id", ""))
        if photo:
            await callback.message.answer_photo(
                photo=photo, caption=caption, reply_markup=actions, parse_mode="HTML"
            )
        else:
            await callback.message.answer(
                caption, reply_markup=actions, parse_mode="HTML"
            )
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="⬅️", callback_data=f"admin:products:{page - 1}"))
    if start + page_size < len(products):
        navigation.append(InlineKeyboardButton(text="➡️", callback_data=f"admin:products:{page + 1}"))
    rows = [navigation] if navigation else []
    rows.append([InlineKeyboardButton(text="Menyu", callback_data="admin:menu")])
    await _edit_admin_message(
        callback,
        f"Mahsulotlar ro'yxati · {page + 1}/{max(1, (len(products) + page_size - 1) // page_size)}",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "admin:menu")
async def return_admin_menu(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await _edit_admin_message(callback, "Mahsulotlarni boshqarish:", _admin_menu())


@router.callback_query(F.data == "admin:add")
async def begin_add_product(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AddProductState.name)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer("Mahsulot nomi (1-100 belgi): /cancel")


@router.message(AddProductState.name)
async def add_product_name(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    name = (message.text or "").strip()
    if not 1 <= len(name) <= 100:
        await message.answer("Nom 1 dan 100 belgigacha bo'lishi kerak.")
        return
    await state.update_data(name=name)
    await state.set_state(AddProductState.price)
    await message.answer("Narxini musbat butun son bilan yuboring (so'm).")


@router.message(AddProductState.price)
async def add_product_price(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    try:
        price = int((message.text or "").strip().replace(" ", ""))
    except ValueError:
        price = 0
    if price <= 0:
        await message.answer("Narx musbat butun son bo'lishi kerak.")
        return
    await state.update_data(price=price)
    await state.set_state(AddProductState.description)
    await message.answer("Tavsifini yuboring (maksimum 1000 belgi, bo'lmasa -).")


@router.message(AddProductState.description)
async def add_product_description(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    description = (message.text or "").strip()
    if len(description) > 1000:
        await message.answer("Tavsif 1000 belgidan oshmasligi kerak.")
        return
    await state.update_data(description="" if description == "-" else description)
    await state.set_state(AddProductState.photo)
    await message.answer("Mahsulot rasmini yuboring.")


@router.message(AddProductState.photo)
async def add_product_photo(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    if not message.photo:
        await message.answer("Telegram orqali rasm yuboring.")
        return
    data = await state.get_data()
    await state.update_data(photo_file_id=message.photo[-1].file_id)
    await state.set_state(AddProductState.photo)
    await message.answer_photo(
        photo=message.photo[-1].file_id,
        caption=f"<b>{html.escape(str(data['name']))}</b> · {format_price(int(data['price']))} so'm\n{html.escape(str(data['description']))}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Tasdiqlash", callback_data="admin:add:confirm"),
            InlineKeyboardButton(text="Bekor qilish", callback_data="admin:cancel"),
        ]]),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin:add:confirm")
async def confirm_add_product(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    data = await state.get_data()
    if not data.get("photo_file_id") or not data.get("name") or not data.get("price"):
        await callback.answer("Mahsulot ma'lumotlari to'liq emas.", show_alert=True)
        return
    create_product(database_path, str(data["name"]), int(data["price"]), str(data["description"]), str(data["photo_file_id"]), callback.from_user.id)
    await state.clear()
    await callback.answer("Mahsulot qo'shildi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Mahsulot qo'shildi.", reply_markup=_admin_menu())


@router.callback_query(F.data.regexp(r"^admin:edit:\d+$"))
async def choose_product_to_edit(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    page = int((callback.data or "admin:edit:0").rsplit(":", 1)[-1])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Tahrirlash uchun mahsulotni tanlang:", reply_markup=_product_picker(get_products(database_path), "edit", page))


@router.callback_query(F.data.regexp(r"^admin:delete:\d+$"))
async def choose_product_to_delete(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    page = int((callback.data or "admin:delete:0").rsplit(":", 1)[-1])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text("O'chirish uchun mahsulotni tanlang:", reply_markup=_product_picker(get_products(database_path), "delete", page))


@router.callback_query(F.data.regexp(r"^admin:stock:\d+$"))
async def choose_product_stock_page(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    page = int((callback.data or "admin:stock:0").rsplit(":", 1)[-1])
    products = get_products(database_path, available_only=False)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            "Mavjudligi o'zgartiriladigan mahsulotni tanlang:",
            reply_markup=_product_picker(products, "stock", page),
        )


@router.callback_query(F.data.startswith("admin:select:stock:"))
async def toggle_product_stock(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    product_id = (callback.data or "").rsplit(":", 1)[-1]
    products = get_products(database_path, available_only=False)
    product = products.get(product_id)
    if product is None:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    available = not bool(product.get("is_available", True))
    if not set_product_availability(database_path, product_id, available):
        await callback.answer("Mahsulot holati o'zgartirilmadi.", show_alert=True)
        return
    await callback.answer("Mavjud" if available else "Tugagan")
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            "Mahsulot holati yangilandi:",
            reply_markup=_product_picker(
                get_products(database_path, available_only=False), "stock", 0
            ),
        )


@router.callback_query(F.data.startswith("admin:select:edit:"))
async def choose_edit_field(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    product_id = (callback.data or "").rsplit(":", 1)[-1]
    product = get_products(database_path).get(product_id)
    if product is None:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    await state.update_data(product_id=product_id)
    rows = [[InlineKeyboardButton(text=label, callback_data=f"admin:field:{field}:{product_id}")] for field, label in EDIT_FIELDS.items()]
    await callback.answer()
    if isinstance(callback.message, Message):
        await _edit_admin_message(callback, f"{html.escape(str(product['name']))}: qaysi maydonni tahrirlaymiz?", InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("admin:field:"))
async def request_product_field(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    _, _, field, product_id = (callback.data or "").split(":", 3)
    if field not in EDIT_FIELDS or product_id not in get_products(database_path):
        await callback.answer("Mahsulot yoki maydon topilmadi.", show_alert=True)
        return
    await state.update_data(product_id=product_id, field=field)
    await state.set_state(EditProductState.value)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer("Yangi rasm yuboring." if field == "photo_file_id" else f"Yangi {EDIT_FIELDS[field].lower()} qiymatini yuboring.")


@router.message(EditProductState.value)
async def receive_product_field(message: Message, state: FSMContext, database_path: Path) -> None:
    if message.from_user is None or not is_admin(database_path, message.from_user.id):
        await message.answer("Bu amal faqat admin uchun.")
        return
    data = await state.get_data()
    field = str(data.get("field", ""))
    value: str | int
    if field == "photo_file_id":
        if not message.photo:
            await message.answer("Telegram orqali rasm yuboring.")
            return
        value = message.photo[-1].file_id
    else:
        text = (message.text or "").strip()
        if field == "name" and not 1 <= len(text) <= 100:
            await message.answer("Nom 1 dan 100 belgigacha bo'lishi kerak.")
            return
        if field == "description" and len(text) > 1000:
            await message.answer("Tavsif 1000 belgidan oshmasligi kerak.")
            return
        if field == "price":
            try:
                value = int(text.replace(" ", ""))
            except ValueError:
                value = 0
            if value <= 0:
                await message.answer("Narx musbat butun son bo'lishi kerak.")
                return
        else:
            value = text
    await state.update_data(value=value)
    await state.set_state(EditProductState.confirm)
    await message.answer("O'zgarishni tasdiqlaysizmi?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Tasdiqlash", callback_data="admin:edit:confirm"),
        InlineKeyboardButton(text="Bekor qilish", callback_data="admin:cancel"),
    ]]))


@router.callback_query(F.data == "admin:edit:confirm")
async def confirm_product_edit(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    data = await state.get_data()
    if not update_product(database_path, str(data.get("product_id", "")), str(data.get("field", "")), data.get("value", "")):
        await callback.answer("Mahsulot yangilanmadi.", show_alert=True)
        return
    await state.clear()
    await callback.answer("Mahsulot yangilandi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Mahsulot yangilandi.", reply_markup=_admin_menu())


@router.callback_query(F.data.startswith("admin:select:delete:"))
async def confirm_product_delete_prompt(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    product_id = (callback.data or "").rsplit(":", 1)[-1]
    product = get_products(database_path).get(product_id)
    if product is None:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await _edit_admin_message(
            callback,
            f"Aniq o'chirilsinmi: <b>{html.escape(str(product['name']))}</b>?",
            InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Ha, o'chirish", callback_data=f"admin:delete:confirm:{product_id}"),
                InlineKeyboardButton(text="Bekor qilish", callback_data="admin:menu"),
            ]]),
        )


@router.callback_query(F.data.startswith("admin:delete:confirm:"))
async def soft_delete_product(callback: CallbackQuery, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    product_id = (callback.data or "").rsplit(":", 1)[-1]
    if not deactivate_product(database_path, product_id):
        await callback.answer("Mahsulot o'chirilmadi.", show_alert=True)
        return
    await callback.answer("Mahsulot o'chirildi.")
    if isinstance(callback.message, Message):
        await _edit_admin_message(callback, "Mahsulot o'chirildi.", _admin_menu())


@router.callback_query(F.data == "admin:cancel")
async def cancel_admin_action(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    if not is_admin(database_path, callback.from_user.id):
        await callback.answer("Bu amal faqat admin uchun.", show_alert=True)
        return
    await state.clear()
    await callback.answer("Bekor qilindi.")
    if isinstance(callback.message, Message):
        await _edit_admin_message(callback, "Mahsulotlarni boshqarish:", _admin_menu())