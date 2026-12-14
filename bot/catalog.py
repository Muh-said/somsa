from typing import TypedDict


class Product(TypedDict):
    name: str
    price: int
    description: str
    image: str


# Ids and prices MUST match PRODUCTS in webapp/app.js (a test enforces this).
PRODUCTS: dict[str, Product] = {
    "go-shtli": {"name": "Go'shtli somsa", "price": 18000, "description": "Yupqa xamir, shirali go'sht va piyoz.", "image": "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85"},
    "tandir": {"name": "Tandir somsa", "price": 24000, "description": "Tandirda qizarib pishgan, to‘yimli somsa.", "image": "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85"},
    "tovuqli": {"name": "Tovuqli somsa", "price": 17000, "description": "Tovuq go'shti, piyoz va mayin ziravorlar.", "image": "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85"},
    "qovoqli": {"name": "Qovoqli somsa", "price": 14000, "description": "Qovoq va piyozli xushbo'y to'ldirma.", "image": "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85"},
    "kartoshkali": {"name": "Kartoshkali somsa", "price": 13000, "description": "Kartoshka, piyoz va uy ziravorlari.", "image": "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85"},
    "kokatli": {"name": "Ko'katli somsa", "price": 15000, "description": "Yangi ko'katlar solingan yengil somsa.", "image": "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85"},
}
