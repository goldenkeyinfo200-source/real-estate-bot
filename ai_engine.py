import re

async def parse_query(text: str) -> dict:
    text_l = text.lower()
    data = {}

    rooms_match = re.search(r"(\d+)\s*(хона|xon|xona|хонали)", text_l)
    if rooms_match:
        data["rooms"] = int(rooms_match.group(1))

    floor_match = re.search(r"(\d+)\s*(қават|qavat|этаж)", text_l)
    if floor_match:
        data["floor"] = int(floor_match.group(1))

    price_match = re.search(r"(\d{2,})\s*(\$|usd|dollar|доллар)?", text_l)
    if price_match:
        data["price_max"] = int(price_match.group(1))

    return data


async def sales_message(user_text: str, item: dict) -> str:
    return "Бу вариант сизнинг талабингизга мос келиши мумкин. Хоҳласангиз, агент билан тез боғлантириб берамиз."


async def closing_message() -> str:
    return "Агар ушбу вариантлардан бири сизга маъқул бўлса, ID рақамини юборинг ёки учрашув белгилаш тугмасини босинг."
