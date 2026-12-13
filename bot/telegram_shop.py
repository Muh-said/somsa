import html
import uuid
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from bot.catalog import PRODUCTS
from bot.google_sheets import sync_order_reports
from bot.keyboards import main_menu_keyboard
from bot.notifications import notify_admin
from bot.order_store import (
    add_saved_address,
    get_customer_by_telegram,
    get_saved_address,
    get_products,
    is_admin,
    is_courier,
    list_saved_addresses,
    save_order,
)
from bot.orders import InvalidOrder, build_order
from bot.geocoding import reverse_geocode
from bot.payments import click_card
from bot.telegram_payments import payment_config, send_order_invoice

router = Router()
_carts: dict[int, dict[str, int]] = {}


def normalize_order_phone(phone: str) -> str:
    digits = "".join(character for character in phone if character.isdigit())
    if len(digits) == 9:
        digits = "998" + digits
    if not 9 <= len(digits) <= 15:
        raise ValueError("Telefon raqamni 9 dan 15 tagacha raqam bilan kiriting.")
    return "+" + digits


class CheckoutState(StatesGroup):
    name = State()
    phone = State()
    phone_confirm = State()
    fulfillment = State()
    address = State()
    address_text = State()
    note = State()
    payment = State()


@router.message(StateFilter(None), Command("menu"))
@router.message(StateFilter(None), F.text == "🛒 Botda buyurtma")
async def open_product_menu(message: Message, database_path: Path) -> None:
    customer = message.from_user
    if customer is None:
        return
    cart = _carts.get(customer.id, {})
    await message.answer(
        "🥟 <b>Somsani tanlang</b>\nNarxlar so'mda. Tanlaganlaringiz savatga qo'shiladi.",
        reply_markup=product_menu_keyboard(cart, get_products(database_path)),
        parse_mode="HTML",
    )


def product_menu_keyboard(
    cart: dict[str, int],
    products: dict[str, dict[str, Any]] | None = None,
    page: int = 0,
) -> InlineKeyboardMarkup:
    catalog = products if products is not None else PRODUCTS
    entries = list(catalog.items())
    start = max(page, 0) * 10
    rows: list[list[Any]] = [
        [
            InlineKeyboardButton(
                text=(
                    f"{product['name']} · {product['price']:,} so'm"
                    + (f" ({cart[product_id]} ta)" if cart.get(product_id) else "")
                ),
                callback_data=f"shop:add:{product_id}",
            )
        ]
        for product_id, product in entries[start:start + 10]
    ]
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="⬅️", callback_data=f"shop:products:page:{page - 1}"))
    if start + 10 < len(entries):
        navigation.append(InlineKeyboardButton(text="➡️", callback_data=f"shop:products:page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append(
        [
            InlineKeyboardButton(
                text=f"🛒 Savat ({sum(cart.values())} ta)",
                callback_data="shop:cart",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cart_message_text(
    cart: dict[str, int], products: dict[str, dict[str, Any]] | None = None
) -> str:
    if not cart:
        return "Savat hozircha bo'sh. Menyudan mahsulot tanlang."

    catalog = products if products is not None else PRODUCTS
    lines: list[str] = []
    total = 0
    for product_id, quantity in cart.items():
        product = catalog[product_id]
        line_total = product["price"] * quantity
        total += line_total
        lines.append(f"• {html.escape(str(product['name']), quote=False)} × {quantity} — {line_total:,} so'm")
    return "🛒 <b>Savatingiz</b>\n\n" + "\n".join(lines) + f"\n\n<b>Jami: {total:,} so'm</b>"


def cart_keyboard(
    cart: dict[str, int], products: dict[str, dict[str, Any]] | None = None
) -> InlineKeyboardMarkup:
    catalog = products if products is not None else PRODUCTS
    rows: list[list[Any]] = []
    for product_id in cart:
        name = catalog[product_id]["name"]
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"− {name}", callback_data=f"shop:dec:{product_id}"
                ),
                InlineKeyboardButton(
                    text=f"+ {name}", callback_data=f"shop:inc:{product_id}"
                ),
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text="⬅️ Menyu", callback_data="shop:menu"),
            InlineKeyboardButton(text="✅ Buyurtma berish", callback_data="shop:checkout"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("cancel"), StateFilter("*"))
async def cancel_checkout(
    message: Message, state: FSMContext, webapp_url: str, database_path: Path
) -> None:
    await state.clear()
    await message.answer(
        "Buyurtma bekor qilindi.",
        reply_markup=main_menu_keyboard(
            webapp_url, is_admin=is_admin(database_path, message.from_user.id)
        ) if message.from_user else main_menu_keyboard(webapp_url),
    )


@router.callback_query(F.data == "shop:menu")
async def show_product_menu(callback: CallbackQuery, database_path: Path) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        cart = _carts.get(callback.from_user.id, {})
        await callback.message.edit_text(
            "🥟 <b>Somsani tanlang</b>\nNarxlar so'mda. Tanlaganlaringiz savatga qo'shiladi.",
            reply_markup=product_menu_keyboard(cart, get_products(database_path)),
            parse_mode="HTML",
        )


@router.callback_query(F.data.regexp(r"^shop:products:page:\d+$"))
async def show_product_menu_page(callback: CallbackQuery, database_path: Path) -> None:
    if callback.data is None:
        await callback.answer()
        return
    page = int(callback.data.rsplit(":", 1)[-1])
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_reply_markup(
            reply_markup=product_menu_keyboard(
                _carts.get(callback.from_user.id, {}), get_products(database_path), page
            )
        )


@router.callback_query(F.data.startswith("shop:add:"))
async def add_product(callback: CallbackQuery, database_path: Path) -> None:
    if callback.data is None:
        await callback.answer()
        return
    product_id = callback.data.rsplit(":", 1)[-1]
    products = get_products(database_path)
    if product_id not in products:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return

    cart = _carts.setdefault(callback.from_user.id, {})
    if cart.get(product_id, 0) >= 20:
        await callback.answer("Bir mahsulotdan 20 tagacha buyurtma berish mumkin.", show_alert=True)
        return
    cart[product_id] = cart.get(product_id, 0) + 1
    await callback.answer("Savatga qo'shildi.")
    if isinstance(callback.message, Message):
        await callback.message.edit_reply_markup(reply_markup=product_menu_keyboard(cart, products))


@router.callback_query(F.data == "shop:cart")
async def show_cart(callback: CallbackQuery, database_path: Path) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        cart = _carts.get(callback.from_user.id, {})
        products = get_products(database_path)
        await callback.message.edit_text(
            cart_message_text(cart, products), reply_markup=cart_keyboard(cart, products), parse_mode="HTML"
        )


@router.callback_query(F.data.startswith(("shop:inc:", "shop:dec:")))
async def change_cart_quantity(callback: CallbackQuery, database_path: Path) -> None:
    if callback.data is None:
        await callback.answer()
        return
    action, product_id = callback.data.split(":")[1:]
    cart = _carts.get(callback.from_user.id, {})
    products = get_products(database_path)
    if product_id not in products or product_id not in cart:
        cart.pop(product_id, None)
        await callback.answer("Savat yangilandi.")
        return

    if action == "inc" and cart[product_id] < 20:
        cart[product_id] += 1
    elif action == "dec":
        cart[product_id] -= 1
        if cart[product_id] == 0:
            del cart[product_id]
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            cart_message_text(cart, products), reply_markup=cart_keyboard(cart, products), parse_mode="HTML"
        )


@router.callback_query(F.data == "shop:checkout")
async def begin_checkout(
    callback: CallbackQuery, state: FSMContext, database_path: Path
) -> None:
    cart = _carts.get(callback.from_user.id, {})
    if not cart:
        await callback.answer("Avval menyudan mahsulot tanlang.", show_alert=True)
        return

    profile = get_customer_by_telegram(database_path, callback.from_user.id)
    if profile is None or not profile["name"]:
        await callback.answer("Avval /start orqali ro'yxatdan o'ting.", show_alert=True)
        return

    await callback.answer()
    await state.update_data(
        name=profile["name"],
        phone=profile["phone"],
        user_id=profile["id"],
        idempotency_key=uuid.uuid4().hex,
    )
    await state.set_state(CheckoutState.fulfillment)
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Buyurtmani qanday olasiz?",
            reply_markup=ReplyKeyboardRemove(),
        )


@router.message(CheckoutState.phone, F.text)
async def receive_alternate_phone(
    message: Message,
    state: FSMContext,
    bot: Bot,
    database_path: Path,
    admin_chat_id: str,
    webapp_url: str,
) -> None:
    if message.text is None:
        return
    try:
        phone = normalize_order_phone(message.text.strip())
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await place_order(
        message, state, bot, database_path, admin_chat_id, webapp_url, phone
    )


@router.callback_query(F.data == "shop:phone:other")
async def request_alternate_phone(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(CheckoutState.phone)
    if isinstance(callback.message, Message):
        await callback.message.answer("Faqat shu buyurtma uchun boshqa raqamni yuboring.")


@router.callback_query(F.data == "shop:phone:yes")
async def confirm_saved_phone(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    database_path: Path,
    admin_chat_id: str,
    webapp_url: str,
) -> None:
    data = await state.get_data()
    await callback.answer()
    if isinstance(callback.message, Message):
        await place_order(
            callback.message,
            state,
            bot,
            database_path,
            admin_chat_id,
            webapp_url,
            str(data.get("phone", "")),
        )


@router.message(CheckoutState.fulfillment, F.text)
async def receive_fulfillment(
    message: Message, state: FSMContext, database_path: Path
) -> None:
    if message.text == "Olib ketaman":
        await state.update_data(fulfillment="pickup", address="")
        await state.set_state(CheckoutState.note)
        await message.answer(
            "Buyurtmaga izoh bormi? Bo'lmasa «Izohsiz» tugmasini bosing.",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="Izohsiz")]],
                resize_keyboard=True,
                one_time_keyboard=True,
            ),
        )
    elif message.text == "Yetkazib berish":
        await state.update_data(fulfillment="delivery")
        await state.set_state(CheckoutState.address)
        data = await state.get_data()
        addresses = list_saved_addresses(database_path, int(data["user_id"]))
        if addresses:
            rows = [[InlineKeyboardButton(
                text=str(address["address_text"])[:50],
                callback_data=f"shop:address:saved:{address['id']}",
            )] for address in addresses]
            rows.append([InlineKeyboardButton(text="Yangi joylashuv yuborish", callback_data="shop:address:new")])
            await message.answer("Saqlangan manzilni tanlang yoki yangisini yuboring:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        else:
            await request_customer_location(message, state)
    else:
        await message.answer("Tugmalardan birini tanlang: Olib ketaman yoki Yetkazib berish.")


async def request_customer_location(message: Message, state: FSMContext) -> None:
    await state.set_state(CheckoutState.address)
    await message.answer(
        "Xaritada joylashuvingizni yuboring.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="📍 Joylashuvni yuborish", request_location=True)]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )


@router.callback_query(F.data == "shop:address:new")
async def request_new_address(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await request_customer_location(callback.message, state)


@router.callback_query(F.data.startswith("shop:address:saved:"))
async def choose_saved_address(callback: CallbackQuery, state: FSMContext, database_path: Path) -> None:
    address_id = int((callback.data or "").rsplit(":", 1)[-1])
    data = await state.get_data()
    address = get_saved_address(database_path, int(data["user_id"]), address_id)
    if address is None:
        await callback.answer("Saqlangan manzil topilmadi.", show_alert=True)
        return
    await state.update_data(address=address["address_text"], lat=address["lat"], lng=address["lng"])
    await callback.answer()
    if isinstance(callback.message, Message):
        await ask_for_order_note(callback.message, state)


@router.message(CheckoutState.address, F.location)
async def receive_customer_location(message: Message, state: FSMContext) -> None:
    location = message.location
    if location is None:
        return
    latitude, longitude = location.latitude, location.longitude
    address = await reverse_geocode(latitude, longitude)
    await state.update_data(lat=latitude, lng=longitude)
    if not address:
        await state.set_state(CheckoutState.address_text)
        await message.answer("Manzilni aniqlay olmadim. Ko'cha, uy va mo'ljalni yozing.", reply_markup=ReplyKeyboardRemove())
        return
    await state.update_data(address=address)
    await message.answer(
        f"Yetkazish manzili:\n<b>{html.escape(address)}</b>\n\nTasdiqlaysizmi?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Tasdiqlash", callback_data="shop:location:confirm"),
            InlineKeyboardButton(text="Qayta yuborish", callback_data="shop:location:retry"),
        ]]),
        parse_mode="HTML",
    )


@router.message(CheckoutState.address)
async def require_location(message: Message) -> None:
    await message.answer("Manzilni olish uchun 📍 Joylashuvni yuborish tugmasini bosing.")


@router.message(CheckoutState.address_text, F.text)
async def receive_address_text(message: Message, state: FSMContext) -> None:
    address = (message.text or "").strip()
    if not 1 <= len(address) <= 250:
        await message.answer("Manzil 1 dan 250 belgigacha bo'lishi kerak.")
        return
    await state.update_data(address=address)
    await ask_for_order_note(message, state)


@router.callback_query(F.data == "shop:location:confirm")
async def confirm_customer_location(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await ask_for_order_note(callback.message, state)


@router.callback_query(F.data == "shop:location:retry")
async def retry_customer_location(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await request_customer_location(callback.message, state)


async def ask_for_order_note(message: Message | None, state: FSMContext) -> None:
    if not isinstance(message, Message):
        return
    await state.set_state(CheckoutState.note)
    await message.answer(
        "Buyurtmaga izoh bormi? Bo'lmasa «Izohsiz» tugmasini bosing.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="Izohsiz")]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )


@router.message(CheckoutState.note, F.text)
async def finish_checkout(
    message: Message,
    state: FSMContext,
    bot: Bot,
    database_path: Path,
    admin_chat_id: str,
    webapp_url: str,
) -> None:
    customer = message.from_user
    if message.text is None or customer is None:
        return
    note = "" if message.text.strip() == "Izohsiz" else message.text.strip()
    await state.update_data(note=note)
    await state.set_state(CheckoutState.payment)
    rows = [[InlineKeyboardButton(text="Qabul qilganda", callback_data="shop:payment:on_receipt")]]
    if click_card() is not None:
        rows.append([InlineKeyboardButton(text="Click kartaga", callback_data="shop:payment:click")])
    if payment_config() is not None:
        rows.append([InlineKeyboardButton(text="Telegram orqali to'lash", callback_data="shop:payment:telegram")])
    await message.answer("To'lov usulini tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("shop:payment:"))
async def choose_payment_method(callback: CallbackQuery, state: FSMContext) -> None:
    method = (callback.data or "").rsplit(":", 1)[-1]
    if method == "click" and click_card() is None:
        await callback.answer("Click sozlanmagan.", show_alert=True)
        return
    if method == "telegram" and payment_config() is None:
        await callback.answer("Telegram to'lovi sozlanmagan.", show_alert=True)
        return
    if method not in {"on_receipt", "click", "telegram"}:
        await callback.answer("To'lov usuli yaroqsiz.", show_alert=True)
        return
    await state.update_data(payment_method=method)
    data = await state.get_data()
    await state.set_state(CheckoutState.phone_confirm)
    phone = str(data.get("phone", ""))
    masked = f"+998 ** *** ** {phone[-2:]}"
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Buyurtma {masked} raqamiga yozilsinmi?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Ha", callback_data="shop:phone:yes"),
                InlineKeyboardButton(text="Boshqa raqam", callback_data="shop:phone:other"),
            ]]),
        )


async def place_order(
    message: Message,
    state: FSMContext,
    bot: Bot,
    database_path: Path,
    admin_chat_id: str,
    webapp_url: str,
    order_phone: str,
) -> None:
    customer = message.from_user
    if customer is None:
        return
    cart = _carts.get(customer.id, {})
    data = await state.get_data()
    payload: dict[str, Any] = {
        "items": [
            {"id": product_id, "quantity": quantity}
            for product_id, quantity in cart.items()
        ],
        "name": data.get("name", ""),
        "phone": order_phone,
        "fulfillment": data.get("fulfillment", ""),
        "address": data.get("address", ""),
        "note": data.get("note", ""),
        "payment_method": data.get("payment_method", "on_receipt"),
        "lat": data.get("lat"),
        "lng": data.get("lng"),
    }
    try:
        products = get_products(database_path)
        order = build_order(payload, telegram_name=customer.full_name, products=products)
    except InvalidOrder as exc:
        await state.clear()
        await message.answer(
            f"Buyurtmani tekshirishda muammo: {exc} Qaytadan boshlash uchun /menu yuboring.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    order_id = save_order(
        order,
        customer.id,
        customer.username or "",
        database_path,
        user_id=int(data["user_id"]),
        idempotency_key=str(data["idempotency_key"]),
    )
    if order.lat is not None and order.lng is not None:
        add_saved_address(
            database_path, int(data["user_id"]), order.lat, order.lng, order.address
        )
    await sync_order_reports(database_path)
    admin_notified = await notify_admin(
        bot, admin_chat_id, order_id, order, customer.id
    )

    _carts.pop(customer.id, None)
    await state.clear()
    payment_sent = False
    if order.payment_method == "telegram":
        try:
            payment_sent = await send_order_invoice(
                bot, database_path, order_id, customer.id, order.total
            )
        except Exception:
            payment_sent = False
    card = click_card() if order.payment_method == "click" else None
    if payment_sent:
        response = f"Buyurtma #{order_id} saqlandi. Telegram to'lov oynasini to'ldiring."
    elif order.payment_method == "telegram":
        response = f"Buyurtma #{order_id} saqlandi, ammo invoice yuborilmadi. Admin bilan bog'laning."
    elif card:
        response = (
            f"Buyurtma #{order_id} saqlandi. Click orqali {order.total:,} so'm o'tkazing. "
            f"Karta: {card['number']}. Izohga #{order_id} yozing."
        )
    elif admin_notified:
        response = (
            f"Buyurtmangiz qabul qilindi! Raqami: #{order_id}. "
            f"Jami: {order.total:,} so'm. Tez orada siz bilan bog'lanamiz."
        )
    else:
        response = (
            f"Buyurtma #{order_id} saqlandi, ammo admin'ga xabar yetkazilmadi. "
            "Iltimos, do'kon bilan boshqa usulda bog'laning."
        )
    await message.answer(
        response,
        reply_markup=main_menu_keyboard(
            webapp_url,
            is_admin=is_admin(database_path, customer.id),
            is_courier=is_courier(database_path, customer.id),
        ),
    )
    if order.payment_method == "telegram" and not payment_sent:
        await message.answer(
            "To'lov invoice'ini qayta yuborish:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Invoice qayta yuborish", callback_data=f"payment:invoice:{order_id}")
            ]]),
        )