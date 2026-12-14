import re
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from bot.catalog import PRODUCTS

PAYMENT_METHODS = {"on_receipt", "click", "telegram"}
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
    lat: float | None = None
    lng: float | None = None
    loyalty_reward: bool = False


class InvalidOrder(ValueError):
    pass


def format_price(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def format_delivery_address(address: Any, house_number: Any) -> str:
    if not isinstance(address, str) or not isinstance(house_number, str):
        raise ValueError("Manzil va uy raqamini matn ko'rinishida kiriting.")
    address = address.strip()
    house_number = house_number.strip()
    if not address:
        raise ValueError("Ko'cha, mahalla va mo'ljalni kiriting.")
    if not 1 <= len(house_number) <= 30:
        raise ValueError("Uy raqamini 1 dan 30 belgigacha kiriting.")
    result = f"{address}, uy {house_number}" if address else f"Uy {house_number}"
    if len(result) > 250:
        raise ValueError("Manzil 250 belgidan oshmasligi kerak.")
    return result


def build_order(
    payload: Any,
    telegram_name: str = "",
    products: Mapping[str, Any] | None = None,
) -> Order:
    if not isinstance(payload, dict):
        raise InvalidOrder("Buyurtma ma'lumotlari noto'g'ri.")

    items = payload.get("items")
    catalog = products if products is not None else PRODUCTS
    if not isinstance(items, list) or not items or len(items) > len(catalog):
        raise InvalidOrder("Savat bo'sh yoki mahsulotlar ro'yxati noto'g'ri.")

    lines: list[OrderLine] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise InvalidOrder("Mahsulot ma'lumotlari noto'g'ri.")
        product_id = item.get("id")
        quantity = item.get("quantity")
        if not isinstance(product_id, str) or product_id not in catalog or product_id in seen:
            raise InvalidOrder("Savatda noma'lum yoki takrorlangan mahsulot bor.")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 20:
            raise InvalidOrder("Mahsulot soni 1 dan 20 gacha bo'lishi kerak.")
        seen.add(product_id)
        product = catalog[product_id]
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
    lat = payload.get("lat")
    lng = payload.get("lng")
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
    if (lat is None) != (lng is None):
        raise InvalidOrder("Joylashuv koordinatalari to'liq emas.")
    if lat is not None and (
        isinstance(lat, bool) or isinstance(lng, bool)
        or not isinstance(lat, (int, float)) or not isinstance(lng, (int, float))
        or not math.isfinite(lat) or not math.isfinite(lng)
        or not -90 <= lat <= 90 or not -180 <= lng <= 180
    ):
        raise InvalidOrder("Joylashuv koordinatalari noto'g'ri.")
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
        lat=float(lat) if lat is not None else None,
        lng=float(lng) if lng is not None else None,
    )