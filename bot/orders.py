import re
from dataclasses import dataclass
from typing import Any

from bot.catalog import PRODUCTS

PAYMENT_METHODS = {"on_receipt", "click"}
PHONE_PATTERN = re.compile(r"^[+0-9()\- ]{9,20}$")


@dataclass(frozen=True)
class OrderLine:
    product_id: str
    name: str
    quantity: int
    unit_price: int


@dataclass(frozen=True)
class Order:
    customer_name: str
    phone: str
    fulfillment: str
    address: str
    note: str
    lines: tuple[OrderLine, ...]
    total: int
    payment_method: str = "on_receipt"


class InvalidOrder(ValueError):
    pass


def build_order(payload: Any, telegram_name: str = "") -> Order:
    if not isinstance(payload, dict):
        raise InvalidOrder("Buyurtma ma'lumotlari noto'g'ri.")

    items = payload.get("items")
    if not isinstance(items, list) or not items or len(items) > len(PRODUCTS):
        raise InvalidOrder("Savat bo'sh yoki mahsulotlar ro'yxati noto'g'ri.")

    lines: list[OrderLine] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise InvalidOrder("Mahsulot ma'lumotlari noto'g'ri.")
        product_id = item.get("id")
        quantity = item.get("quantity")
        if not isinstance(product_id, str) or product_id not in PRODUCTS or product_id in seen:
            raise InvalidOrder("Savatda noma'lum yoki takrorlangan mahsulot bor.")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 20:
            raise InvalidOrder("Mahsulot soni 1 dan 20 gacha bo'lishi kerak.")
        seen.add(product_id)
        product = PRODUCTS[product_id]
        lines.append(
            OrderLine(
                product_id=product_id,
                name=product["name"],
                quantity=quantity,
                unit_price=product["price"],
            )
        )

    customer_name = payload.get("name") or telegram_name
    phone = payload.get("phone")
    fulfillment = payload.get("fulfillment")
    address = payload.get("address", "")
    note = payload.get("note", "")
    payment_method = payload.get("payment_method", "on_receipt")
    if not isinstance(payment_method, str) or payment_method not in PAYMENT_METHODS:
        raise InvalidOrder("To'lov usulini tanlang.")
    if not isinstance(customer_name, str) or not customer_name.strip() or len(customer_name) > 80:
        raise InvalidOrder("Ismni to'g'ri kiriting.")
    if not isinstance(phone, str) or not PHONE_PATTERN.fullmatch(phone.strip()):
        raise InvalidOrder("Telefon raqamni to'g'ri kiriting.")
    if not isinstance(fulfillment, str) or fulfillment not in {"pickup", "delivery"}:
        raise InvalidOrder("Olib ketish yoki yetkazib berishni tanlang.")
    if not isinstance(address, str) or len(address) > 250:
        raise InvalidOrder("Manzil juda uzun.")
    if fulfillment == "delivery" and not address.strip():
        raise InvalidOrder("Yetkazib berish manzilini kiriting.")
    if not isinstance(note, str) or len(note) > 300:
        raise InvalidOrder("Izoh 300 belgidan oshmasligi kerak.")

    total = sum(line.unit_price * line.quantity for line in lines)
    return Order(
        customer_name=customer_name.strip(),
        phone=phone.strip(),
        fulfillment=fulfillment,
        address=address.strip(),
        note=note.strip(),
        lines=tuple(lines),
        total=total,
        payment_method=payment_method,
    )