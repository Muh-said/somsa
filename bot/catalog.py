from typing import TypedDict


class Product(TypedDict):
    name: str
    price: int
    description: str
    image: str


PRODUCTS: dict[str, Product] = {
    "go-shtli": {"name": "Go‘shtli somsa", "price": 18000, "description": "Mol go‘shti va piyozli klassik somsa. Tandirda pishgan.", "image": ""},
    "tandir": {"name": "Tandir somsa", "price": 22000, "description": "Qo‘y go‘shti va dumba bilan, qatlama tandir somsa.", "image": ""},
    "tovuqli": {"name": "Tovuqli somsa", "price": 16000, "description": "Tovuq go‘shti, piyoz va ziravorlar bilan yengil somsa.", "image": ""},
    "qovoqli": {"name": "Qovoqli somsa", "price": 14000, "description": "Shirin qovoq va piyozli, yumshoq somsa.", "image": ""},
    "kartoshkali": {"name": "Kartoshkali somsa", "price": 12000, "description": "Kartoshka, piyoz va qora murch bilan.", "image": ""},
    "kokatli": {"name": "Ko‘katli somsa", "price": 12000, "description": "Yangi ko‘katlar va piyozli yengil somsa.", "image": ""},
}
