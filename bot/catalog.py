from typing import TypedDict


class Product(TypedDict):
    name: str
    price: int


# Ids and prices MUST match PRODUCTS in webapp/app.js (a test enforces this).
PRODUCTS: dict[str, Product] = {
    "go-shtli": {"name": "Go'shtli somsa", "price": 18000},
    "tandir": {"name": "Tandir somsa", "price": 24000},
    "tovuqli": {"name": "Tovuqli somsa", "price": 17000},
    "qovoqli": {"name": "Qovoqli somsa", "price": 14000},
    "kartoshkali": {"name": "Kartoshkali somsa", "price": 13000},
    "kokatli": {"name": "Ko'katli somsa", "price": 15000},
}
