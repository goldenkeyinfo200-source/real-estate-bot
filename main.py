import asyncio
import logging
from datetime import datetime, timedelta

import gspread
from aiogram import Bot, Dispatcher, F, types
from aiogram.enums import ParseMode
from aiogram.types import (
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from oauth2client.service_account import ServiceAccountCredentials

from config import BOT_TOKEN
from ai_engine import parse_query, sales_message, closing_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/1SHx48U98tTg2ArvZ7jOziB2TEGn9cCMQEQWoTdM9mss/edit?gid=0#gid=0"

ADMIN_IDS = {
    7985104542,
}

scope = [
    "https://spreadsheets.google.com/feeds",
    "https://www.googleapis.com/auth/drive",
]

creds = ServiceAccountCredentials.from_json_keyfile_name("creds.json", scope)
gc = gspread.authorize(creds)
spreadsheet = gc.open_by_url(SPREADSHEET_URL)

properties_sheet = spreadsheet.sheet1

try:
    clients_sheet = spreadsheet.worksheet("Clients")
except Exception:
    clients_sheet = spreadsheet.add_worksheet(title="Clients", rows=1000, cols=10)
    clients_sheet.append_row(["client_id", "telegram_id", "name", "phone", "created_at"])

try:
    history_sheet = spreadsheet.worksheet("Client_History")
except Exception:
    history_sheet = spreadsheet.add_worksheet(title="Client_History", rows=3000, cols=10)
    history_sheet.append_row(["client_id", "telegram_id", "property_id", "action", "date"])

try:
    meetings_sheet = spreadsheet.worksheet("Meetings")
except Exception:
    meetings_sheet = spreadsheet.add_worksheet(title="Meetings", rows=3000, cols=12)
    meetings_sheet.append_row([
        "client_id",
        "telegram_id",
        "name",
        "phone",
        "property_id",
        "meeting_date",
        "meeting_time",
        "status",
        "created_at",
    ])

try:
    agents_sheet = spreadsheet.worksheet("Agents")
except Exception:
    agents_sheet = spreadsheet.add_worksheet(title="Agents", rows=1000, cols=6)
    agents_sheet.append_row(["chat_id", "username", "name", "created_at", "is_active", "leads_taken"])

try:
    settings_sheet = spreadsheet.worksheet("Settings")
except Exception:
    settings_sheet = spreadsheet.add_worksheet(title="Settings", rows=50, cols=5)
    settings_sheet.append_row(["key", "value"])
    settings_sheet.append_row(["last_agent_index", "-1"])

try:
    leads_sheet = spreadsheet.worksheet("Leads")
except Exception:
    leads_sheet = spreadsheet.add_worksheet(title="Leads", rows=5000, cols=12)
    leads_sheet.append_row([
        "lead_id",
        "client_id",
        "agent_id",
        "property_id",
        "status",
        "created_at",
        "telegram_id",
        "client_name",
        "client_phone",
    ])

user_data: dict[int, dict] = {}

ALLOWED_LEAD_STATUSES = {"new", "taken", "rejected", "contacted", "meeting", "deal", "lost"}

STATUS_LABELS = {
    "new": "🆕 Янги",
    "taken": "✅ Олинган",
    "rejected": "❌ Рад этилган",
    "contacted": "📞 Алоқа қилинган",
    "meeting": "📅 Учрашув",
    "deal": "🎯 Бажарилган",
    "lost": "📌 Ёпилган",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_client_id(telegram_id: int) -> str:
    return f"C{telegram_id}{datetime.now().strftime('%H%M%S')}"


def make_lead_id() -> str:
    return f"L{datetime.now().strftime('%H%M%S%f')}"


def normalize_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def normalize_status(value) -> str:
    return normalize_text(value).lower()


def safe_int(value, default=None):
    try:
        if value is None or value == "":
            return default
        text = str(value).replace(" ", "").replace(",", "")
        return int(float(text))
    except Exception:
        return default


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def parse_dt_safe(dt_text: str):
    try:
        return datetime.strptime(dt_text.strip(), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def ensure_agents_header():
    try:
        header = agents_sheet.row_values(1)
        expected = ["chat_id", "username", "name", "created_at", "is_active", "leads_taken"]
        if len(header) < 6:
            header = header + [""] * (6 - len(header))
        changed = False
        for i, value in enumerate(expected, start=1):
            current = header[i - 1] if i - 1 < len(header) else ""
            if current != value:
                agents_sheet.update_cell(1, i, value)
                changed = True
        if changed:
            print("[AGENTS HEADER FIXED] Header updated automatically")
    except Exception as e:
        print(f"[AGENTS HEADER FIX ERROR] {type(e).__name__}: {e}")


def ensure_leads_header():
    try:
        header = leads_sheet.row_values(1)
        expected = [
            "lead_id", "client_id", "agent_id", "property_id", "status", "created_at",
            "telegram_id", "client_name", "client_phone",
        ]
        if len(header) < len(expected):
            header = header + [""] * (len(expected) - len(header))
        changed = False
        for i, value in enumerate(expected, start=1):
            current = header[i - 1] if i - 1 < len(header) else ""
            if current != value:
                leads_sheet.update_cell(1, i, value)
                changed = True
        if changed:
            print("[LEADS HEADER FIXED] Header updated automatically")
    except Exception as e:
        print(f"[LEADS HEADER FIX ERROR] {type(e).__name__}: {e}")


def get_property_value(item: dict, possible_keys: list[str], default=""):
    for key in possible_keys:
        if key in item and item[key] not in (None, ""):
            return item[key]
    return default


def get_setting_value(key: str, default: str = "") -> str:
    rows = settings_sheet.get_all_records()
    for row in rows:
        if str(row.get("key")) == key:
            return str(row.get("value", default))
    return default


def set_setting_value(key: str, value: str):
    rows = settings_sheet.get_all_records()
    for i, row in enumerate(rows, start=2):
        if str(row.get("key")) == key:
            settings_sheet.update_cell(i, 2, str(value))
            return
    settings_sheet.append_row([key, str(value)])


def get_active_agents() -> list[dict]:
    ensure_agents_header()
    rows = agents_sheet.get_all_values()
    result = []
    seen = set()
    if len(rows) < 2:
        return result
    for row in rows[1:]:
        chat_id = str(row[0]).strip() if len(row) > 0 else ""
        username = str(row[1]).strip() if len(row) > 1 else ""
        name = str(row[2]).strip() if len(row) > 2 else ""
        created_at = str(row[3]).strip() if len(row) > 3 else ""
        is_active = str(row[4]).strip() if len(row) > 4 else "0"
        leads_taken = str(row[5]).strip() if len(row) > 5 else "0"
        if not chat_id:
            continue
        agent = {
            "chat_id": chat_id,
            "username": username,
            "name": name,
            "created_at": created_at,
            "is_active": is_active,
            "leads_taken": leads_taken,
        }
        if is_active == "1" and chat_id not in seen:
            result.append(agent)
            seen.add(chat_id)
    return result


def get_next_agent_round_robin() -> dict | None:
    agents = get_active_agents()
    if not agents:
        return None
    raw = get_setting_value("last_agent_index", "-1")
    try:
        last_index = int(raw)
    except Exception:
        last_index = -1
    next_index = (last_index + 1) % len(agents)
    set_setting_value("last_agent_index", str(next_index))
    return agents[next_index]


def increase_agent_leads_taken(agent_chat_id: int):
    rows = agents_sheet.get_all_values()
    for i, row in enumerate(rows[1:], start=2):
        chat_id = str(row[0]).strip() if len(row) > 0 else ""
        if chat_id == str(agent_chat_id):
            current = str(row[5]).strip() if len(row) > 5 else "0"
            current_val = safe_int(current, 0) or 0
            agents_sheet.update_cell(i, 6, str(current_val + 1))
            return


def create_lead(user_id: int, client_id: str, property_id: str) -> str:
    ensure_leads_header()
    session = user_data.get(user_id, {})
    lead_id = make_lead_id()
    leads_sheet.append_row([
        lead_id,
        client_id,
        "",
        property_id,
        "new",
        now_str(),
        str(user_id),
        session.get("name", ""),
        session.get("phone", ""),
    ])
    return lead_id


def get_lead_row(lead_id: str):
    ensure_leads_header()
    rows = leads_sheet.get_all_values()
    if len(rows) < 2:
        return None, None
    for i, row in enumerate(rows[1:], start=2):
        row_lead_id = str(row[0]).strip() if len(row) > 0 else ""
        client_id = str(row[1]).strip() if len(row) > 1 else ""
        agent_id = str(row[2]).strip() if len(row) > 2 else ""
        property_id = str(row[3]).strip() if len(row) > 3 else ""
        status = str(row[4]).strip().lower() if len(row) > 4 else ""
        created_at = str(row[5]).strip() if len(row) > 5 else ""
        telegram_id = str(row[6]).strip() if len(row) > 6 else ""
        client_name = str(row[7]).strip() if len(row) > 7 else ""
        client_phone = str(row[8]).strip() if len(row) > 8 else ""
        if row_lead_id == str(lead_id).strip():
            return i, {
                "lead_id": row_lead_id,
                "client_id": client_id,
                "agent_id": agent_id,
                "property_id": property_id,
                "status": status,
                "created_at": created_at,
                "telegram_id": telegram_id,
                "client_name": client_name,
                "client_phone": client_phone,
            }
    return None, None


def get_agent_leads(agent_id: int) -> list[dict]:
    ensure_leads_header()
    rows = leads_sheet.get_all_values()
    result = []
    for row in rows[1:]:
        row_agent_id = str(row[2]).strip() if len(row) > 2 else ""
        if row_agent_id == str(agent_id):
            result.append({
                "lead_id": str(row[0]).strip() if len(row) > 0 else "",
                "client_id": str(row[1]).strip() if len(row) > 1 else "",
                "agent_id": row_agent_id,
                "property_id": str(row[3]).strip() if len(row) > 3 else "",
                "status": str(row[4]).strip().lower() if len(row) > 4 else "",
                "created_at": str(row[5]).strip() if len(row) > 5 else "",
                "telegram_id": str(row[6]).strip() if len(row) > 6 else "",
                "client_name": str(row[7]).strip() if len(row) > 7 else "",
                "client_phone": str(row[8]).strip() if len(row) > 8 else "",
            })
    return result


def get_all_leads() -> list[dict]:
    ensure_leads_header()
    rows = leads_sheet.get_all_values()
    result = []
    for row in rows[1:]:
        result.append({
            "lead_id": str(row[0]).strip() if len(row) > 0 else "",
            "client_id": str(row[1]).strip() if len(row) > 1 else "",
            "agent_id": str(row[2]).strip() if len(row) > 2 else "",
            "property_id": str(row[3]).strip() if len(row) > 3 else "",
            "status": str(row[4]).strip().lower() if len(row) > 4 else "",
            "created_at": str(row[5]).strip() if len(row) > 5 else "",
            "telegram_id": str(row[6]).strip() if len(row) > 6 else "",
            "client_name": str(row[7]).strip() if len(row) > 7 else "",
            "client_phone": str(row[8]).strip() if len(row) > 8 else "",
        })
    return result


def get_agent_name_by_chat_id(chat_id: str) -> str:
    ensure_agents_header()
    rows = agents_sheet.get_all_values()
    for row in rows[1:]:
        row_chat_id = str(row[0]).strip() if len(row) > 0 else ""
        username = str(row[1]).strip() if len(row) > 1 else ""
        name = str(row[2]).strip() if len(row) > 2 else ""
        if row_chat_id == str(chat_id).strip():
            if username:
                return f"{name} (@{username})" if name else f"@{username}"
            return name or row_chat_id
    return str(chat_id)


def filter_leads_by_days(leads: list[dict], days: int) -> list[dict]:
    now = datetime.now()
    start_date = now - timedelta(days=days)
    result = []
    for lead in leads:
        dt = parse_dt_safe(str(lead.get("created_at", "")).strip())
        if dt and dt >= start_date:
            result.append(lead)
    return result


def filter_leads_current_month(leads: list[dict]) -> list[dict]:
    now = datetime.now()
    result = []
    for lead in leads:
        dt = parse_dt_safe(str(lead.get("created_at", "")).strip())
        if dt and dt.year == now.year and dt.month == now.month:
            result.append(lead)
    return result


def build_stats_from_leads(leads: list[dict], title: str) -> str:
    total = len(leads)
    new_count = sum(1 for x in leads if x["status"] == "new")
    taken_count = sum(1 for x in leads if x["status"] == "taken")
    rejected_count = sum(1 for x in leads if x["status"] == "rejected")
    contacted_count = sum(1 for x in leads if x["status"] == "contacted")
    meeting_count = sum(1 for x in leads if x["status"] == "meeting")
    deal_count = sum(1 for x in leads if x["status"] == "deal")
    lost_count = sum(1 for x in leads if x["status"] == "lost")
    return (
        f"<b>{title}</b>\n\n"
        f"📥 <b>Жами лидлар:</b> {total}\n"
        f"🆕 <b>Янги:</b> {new_count}\n"
        f"✅ <b>Олинган:</b> {taken_count}\n"
        f"❌ <b>Рад этилган:</b> {rejected_count}\n"
        f"📞 <b>Алоқа қилинган:</b> {contacted_count}\n"
        f"📅 <b>Учрашув:</b> {meeting_count}\n"
        f"🎯 <b>Бажарилган:</b> {deal_count}\n"
        f"📌 <b>Ёпилган/Lost:</b> {lost_count}\n"
    )


def get_agent_performance(leads: list[dict]) -> list[dict]:
    stats = {}
    for lead in leads:
        agent_id = str(lead.get("agent_id", "")).strip()
        if not agent_id:
            continue
        if agent_id not in stats:
            stats[agent_id] = {
                "agent_id": agent_id,
                "agent_name": get_agent_name_by_chat_id(agent_id),
                "total": 0,
                "taken": 0,
                "rejected": 0,
                "contacted": 0,
                "meeting": 0,
                "deal": 0,
                "lost": 0,
                "score": 0,
            }
        stats[agent_id]["total"] += 1
        status = str(lead.get("status", "")).strip().lower()
        if status in stats[agent_id]:
            stats[agent_id][status] += 1
    for _, item in stats.items():
        item["score"] = item["deal"] * 10 + item["meeting"] * 5 + item["contacted"] * 3 + item["taken"] - item["rejected"] * 2 - item["lost"]
    return sorted(stats.values(), key=lambda x: (x["score"], x["deal"], x["meeting"], x["total"]), reverse=True)


def get_top_agent_text(leads: list[dict], title: str = "🏆 Энг яхши агент") -> str:
    ranking = get_agent_performance(leads)
    if not ranking:
        return f"<b>{title}</b>\n\nҲозирча агентлар бўйича маълумот йўқ."
    top = ranking[0]
    text = (
        f"<b>{title}</b>\n\n"
        f"👨‍💼 <b>Агент:</b> {top['agent_name']}\n"
        f"⭐ <b>Score:</b> {top['score']}\n"
        f"📥 <b>Жами лид:</b> {top['total']}\n"
        f"✅ <b>Олинган:</b> {top['taken']}\n"
        f"📞 <b>Алоқа:</b> {top['contacted']}\n"
        f"📅 <b>Учрашув:</b> {top['meeting']}\n"
        f"🎯 <b>Бажарилган:</b> {top['deal']}\n"
        f"❌ <b>Рад этилган:</b> {top['rejected']}\n"
        f"📌 <b>Lost:</b> {top['lost']}\n"
    )
    if len(ranking) > 1:
        text += "\n<b>TOP 5 рейтинг:</b>\n"
        for idx, item in enumerate(ranking[:5], start=1):
            text += f"\n{idx}) <b>{item['agent_name']}</b> | score={item['score']} | deal={item['deal']} | meeting={item['meeting']} | total={item['total']}"
    return text


def get_admin_stats_text() -> str:
    leads = get_all_leads()
    agents = get_active_agents()
    total = len(leads)
    new_count = sum(1 for x in leads if x["status"] == "new")
    taken_count = sum(1 for x in leads if x["status"] == "taken")
    rejected_count = sum(1 for x in leads if x["status"] == "rejected")
    contacted_count = sum(1 for x in leads if x["status"] == "contacted")
    meeting_count = sum(1 for x in leads if x["status"] == "meeting")
    deal_count = sum(1 for x in leads if x["status"] == "deal")
    lost_count = sum(1 for x in leads if x["status"] == "lost")
    text = (
        "<b>📊 ADMIN STATISTIKA</b>\n\n"
        f"👥 <b>Фаол агентлар:</b> {len(agents)}\n"
        f"📥 <b>Жами лидлар:</b> {total}\n\n"
        f"🆕 <b>Янги:</b> {new_count}\n"
        f"✅ <b>Олинган:</b> {taken_count}\n"
        f"❌ <b>Рад этилган:</b> {rejected_count}\n"
        f"📞 <b>Алоқа қилинган:</b> {contacted_count}\n"
        f"📅 <b>Учрашув:</b> {meeting_count}\n"
        f"🎯 <b>Бажарилган:</b> {deal_count}\n"
        f"📌 <b>Ёпилган/Lost:</b> {lost_count}\n"
    )
    agent_stats = {}
    for lead in leads:
        agent_id = str(lead.get("agent_id", "")).strip()
        if not agent_id:
            continue
        if agent_id not in agent_stats:
            agent_stats[agent_id] = {"total": 0, "taken": 0, "rejected": 0, "contacted": 0, "meeting": 0, "deal": 0, "lost": 0}
        agent_stats[agent_id]["total"] += 1
        status = lead.get("status", "")
        if status in agent_stats[agent_id]:
            agent_stats[agent_id][status] += 1
    if agent_stats:
        text += "\n<b>👨‍💼 Агентлар кесимида:</b>\n"
        for agent_id, stats in agent_stats.items():
            agent_name = get_agent_name_by_chat_id(agent_id)
            text += (
                f"\n<b>{agent_name}</b>\n"
                f"   • Жами: {stats['total']}\n"
                f"   • Олинган: {stats['taken']}\n"
                f"   • Рад этилган: {stats['rejected']}\n"
                f"   • Алоқа: {stats['contacted']}\n"
                f"   • Учрашув: {stats['meeting']}\n"
                f"   • Бажарилган: {stats['deal']}\n"
                f"   • Lost: {stats['lost']}\n"
            )
    recent = leads[-10:]
    if recent:
        text += "\n<b>🕘 Охирги 10 та лид:</b>\n"
        for row in recent:
            text += f"\n• <b>{row['lead_id']}</b> | {row['client_name'] or '—'} | {STATUS_LABELS.get(row['status'], row['status'])}"
    return text


def get_dashboard_text() -> str:
    all_leads = get_all_leads()
    daily_leads = filter_leads_by_days(all_leads, 1)
    monthly_leads = filter_leads_current_month(all_leads)
    return (
        "<b>📊 ADMIN DASHBOARD</b>\n\n"
        + build_stats_from_leads(daily_leads, "📅 Кунлик статистика")
        + "\n"
        + build_stats_from_leads(monthly_leads, "🗓 Ойлик статистика")
        + "\n"
        + get_top_agent_text(monthly_leads, "🏆 Ойнинг энг яхши агенти")
    )


def register_client_if_needed(user_id: int):
    session = user_data.get(user_id)
    if not session or session.get("saved_to_sheet"):
        return
    clients_sheet.append_row([
        session.get("client_id", ""),
        user_id,
        session.get("name", ""),
        session.get("phone", ""),
        now_str(),
    ])
    session["saved_to_sheet"] = True


def save_history(user_id: int, property_id: str, action: str):
    session = user_data.get(user_id, {})
    history_sheet.append_row([
        session.get("client_id", ""),
        user_id,
        property_id,
        action,
        now_str(),
    ])


def save_meeting(user_id: int, property_id: str, meeting_date: str, meeting_time: str):
    session = user_data.get(user_id, {})
    meetings_sheet.append_row([
        session.get("client_id", ""),
        user_id,
        session.get("name", ""),
        session.get("phone", ""),
        property_id,
        meeting_date,
        meeting_time,
        "new",
        now_str(),
    ])


def load_properties() -> list[dict]:
    rows = properties_sheet.get_all_records()
    result = []
    for row in rows:
        status = normalize_status(get_property_value(row, ["status", "Status", "holat", "Holat"]))
        allowed_statuses = {"active", "available", "sotuvda", "сотувда", "free", "open", ""}
        if status not in allowed_statuses:
            continue
        item = {
            "id": normalize_text(get_property_value(row, ["id", "ID", "Id"])),
            "rooms": safe_int(get_property_value(row, ["rooms", "Rooms", "xonalar_soni", "room"])),
            "floor": safe_int(get_property_value(row, ["floor", "Floor", "qavat"])),
            "street": normalize_text(get_property_value(row, ["street", "Street", "kocha", "kucha", "улица"])),
            "price": safe_int(get_property_value(row, ["price", "Price", "narx", "summa"])),
            "ownership": normalize_text(get_property_value(row, ["ownership", "Ownership", "mulkchilik_shakli"])),
            "deal_type": normalize_status(get_property_value(row, ["deal_type", "DealType", "type", "Type", "tur"])),
            "market_type": normalize_status(get_property_value(row, ["market_type", "MarketType", "bozor", "bozor_turi"])),
            "raw": row,
        }
        if item["id"]:
            result.append(item)
    return result


def filter_properties(properties: list[dict], filters: dict, mode: str = "sale", market: str = "") -> list[dict]:
    results = []
    rooms_filter = safe_int(filters.get("rooms")) if isinstance(filters, dict) else None
    floor_filter = safe_int(filters.get("floor")) if isinstance(filters, dict) else None
    price_max_filter = safe_int(filters.get("price_max")) if isinstance(filters, dict) else None
    for item in properties:
        deal_type = item.get("deal_type", "")
        market_type = item.get("market_type", "")
        if mode == "rent":
            if deal_type not in {"rent", "ijara", "ижара", ""}:
                continue
        else:
            if deal_type in {"rent", "ijara", "ижара"}:
                continue
        if market == "primary":
            if market_type not in {"primary", "birlamchi", "первичный", "янги", ""}:
                continue
        elif market == "secondary":
            if market_type in {"primary", "birlamchi", "первичный", "янги"}:
                continue
        if rooms_filter and item["rooms"] is not None and item["rooms"] != rooms_filter:
            continue
        if floor_filter and item["floor"] is not None and item["floor"] != floor_filter:
            continue
        if price_max_filter and item["price"] is not None and item["price"] > price_max_filter:
            continue
        results.append(item)
    return results


def format_property(item: dict) -> str:
    prop_id = normalize_text(item.get("id"))
    rooms = item.get("rooms") or "—"
    floor = item.get("floor") or "—"
    street = normalize_text(item.get("street")) or "Кўрсатилмаган"
    price = item.get("price")
    ownership = normalize_text(item.get("ownership")) or "Кўрсатилмаган"
    price_text = f"{price}$" if price is not None else "Келишилади"
    return (
        f"🏠 <b>ID:</b> {prop_id}\n"
        f"🛏 <b>Хоналар:</b> {rooms}\n"
        f"🏢 <b>Қават:</b> {floor}\n"
        f"📍 <b>Кўча:</b> {street}\n"
        f"💰 <b>Нарх:</b> {price_text}\n"
        f"📄 <b>Мулкчилик шакли:</b> {ownership}\n\n"
        f"✅ Ёқса, шу ID ни юборинг: <b>{prop_id}</b>"
    )


def contact_keyboard():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="📱 Телефон юбориш", request_contact=True)]], resize_keyboard=True, one_time_keyboard=True)


def main_menu_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🏠 Уй олиш"), KeyboardButton(text="🏢 Ижара")],
            [KeyboardButton(text="💳 Кредит"), KeyboardButton(text="🔍 Поиск")],
            [KeyboardButton(text="ℹ️ Ёрдам"), KeyboardButton(text="🔄 Бошидан")],
        ],
        resize_keyboard=True,
    )


def buy_menu_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🏗 Янги уйлар"), KeyboardButton(text="🏠 Иккиламчи бозор")],
            [KeyboardButton(text="👨‍💼 Мутахассис билан боғланиш")],
            [KeyboardButton(text="🔙 Бош меню")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def credit_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🏗 Бирламчи бозор кредити"), KeyboardButton(text="🏠 Иккиламчи бозор кредити")],
            [KeyboardButton(text="💰 100–300 млн"), KeyboardButton(text="📆 3–5 йил")],
            [KeyboardButton(text="📈 24% дан"), KeyboardButton(text="👨‍💼 Кредит мутахассиси")],
            [KeyboardButton(text="🔙 Бош меню")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def meeting_confirm_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Ҳа, учрашув белгилаймиз")],
            [KeyboardButton(text="❌ Йўқ, ҳозирча керак эмас")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def build_date_keyboard():
    today = datetime.now()
    buttons, row = [], []
    for i in range(5):
        d = today + timedelta(days=i)
        row.append(KeyboardButton(text=d.strftime("%d.%m.%Y")))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([KeyboardButton(text="🔙 Орқага")])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True, one_time_keyboard=True)


def build_time_keyboard():
    slots = ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00"]
    buttons, row = [], []
    for slot in slots:
        row.append(KeyboardButton(text=slot))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([KeyboardButton(text="🔙 Орқага")])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True, one_time_keyboard=True)


def after_results_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📅 Учрашув белгилаш"), KeyboardButton(text="🔄 Яна вариант")],
            [KeyboardButton(text="👨‍💼 Агент билан боғланиш"), KeyboardButton(text="🔙 Бош меню")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


@dp.message(F.text == "/admin")
async def admin_stats_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    await message.answer(get_admin_stats_text(), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/admin_agents")
async def admin_agents_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    ensure_agents_header()
    rows = agents_sheet.get_all_values()
    if len(rows) <= 1:
        await message.answer("Agents лист бўш.")
        return
    text = "<b>👨‍💼 AGENTS LIST</b>\n\n"
    for i, row in enumerate(rows[1:], start=2):
        chat_id = str(row[0]).strip() if len(row) > 0 else ""
        username = str(row[1]).strip() if len(row) > 1 else ""
        name = str(row[2]).strip() if len(row) > 2 else ""
        is_active = str(row[4]).strip() if len(row) > 4 else "0"
        taken = str(row[5]).strip() if len(row) > 5 else "0"
        text += (
            f"{i}) <b>{name or '—'}</b>\n"
            f"   • chat_id: {chat_id}\n"
            f"   • username: @{username}\n"
            f"   • active: {is_active}\n"
            f"   • leads_taken: {taken}\n\n"
        )
    await message.answer(text, parse_mode=ParseMode.HTML)


@dp.message(F.text == "/daily")
async def daily_stats_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    leads = get_all_leads()
    await message.answer(build_stats_from_leads(filter_leads_by_days(leads, 1), "📅 Кунлик статистика"), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/monthly")
async def monthly_stats_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    leads = get_all_leads()
    await message.answer(build_stats_from_leads(filter_leads_current_month(leads), "🗓 Ойлик статистика"), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/top_agent")
async def top_agent_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    leads = get_all_leads()
    await message.answer(get_top_agent_text(filter_leads_current_month(leads), "🏆 Ойнинг энг яхши агенти"), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/admin_dashboard")
async def admin_dashboard_handler(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Сизда бу бўлимга рухсат йўқ.")
        return
    await message.answer(get_dashboard_text(), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/agent")
async def register_agent(message: types.Message):
    ensure_agents_header()
    chat_id = str(message.chat.id)
    username = message.from_user.username or ""
    name = message.from_user.full_name
    rows = agents_sheet.get_all_values()
    matched_rows = []
    for i, row in enumerate(rows[1:], start=2):
        row_chat_id = str(row[0]).strip() if len(row) > 0 else ""
        if row_chat_id == chat_id:
            matched_rows.append(i)
    if matched_rows:
        first_row = matched_rows[0]
        agents_sheet.update_cell(first_row, 2, username)
        agents_sheet.update_cell(first_row, 3, name)
        agents_sheet.update_cell(first_row, 4, now_str())
        agents_sheet.update_cell(first_row, 5, "1")
        current_taken = agents_sheet.cell(first_row, 6).value
        if not current_taken:
            agents_sheet.update_cell(first_row, 6, "0")
        for row_num in matched_rows[1:]:
            agents_sheet.update_cell(row_num, 5, "0")
    else:
        agents_sheet.append_row([chat_id, username, name, now_str(), "1", "0"])
    await message.answer("✅ Сиз агент сифатида фаоллаштирилдингиз.\nЭнди лидлар сизга юборилади.")


@dp.message(F.text == "/agent_off")
async def disable_agent(message: types.Message):
    rows = agents_sheet.get_all_values()
    chat_id = str(message.chat.id)
    changed = False
    for i, row in enumerate(rows[1:], start=2):
        row_chat_id = str(row[0]).strip() if len(row) > 0 else ""
        if row_chat_id == chat_id:
            agents_sheet.update_cell(i, 5, "0")
            changed = True
    if changed:
        await message.answer("⏸ Сизга янги лидлар юборилиши вақтинча тўхтатилди.")
    else:
        await message.answer("Сиз агент сифатида топилмадингиз.")


@dp.message(F.text == "/agents")
async def agents_debug_handler(message: types.Message):
    rows = agents_sheet.get_all_values()
    if len(rows) <= 1:
        await message.answer("Agents лист бўш.")
        return
    parts = ["<b>Agents debug:</b>\n"]
    for i, row in enumerate(rows[1:21], start=2):
        chat_id = str(row[0]).strip() if len(row) > 0 else ""
        username = str(row[1]).strip() if len(row) > 1 else ""
        is_active = str(row[4]).strip() if len(row) > 4 else ""
        leads_taken = str(row[5]).strip() if len(row) > 5 else ""
        parts.append(f"{i}) chat_id={chat_id} | user={username} | active={is_active} | taken={leads_taken}")
    await message.answer("\n".join(parts), parse_mode=ParseMode.HTML)


@dp.message(F.text == "/myleads")
async def my_leads_handler(message: types.Message):
    leads = get_agent_leads(message.from_user.id)
    if not leads:
        await message.answer("Сизда ҳозирча лидлар йўқ.")
        return
    chunks = []
    for row in leads[-10:]:
        lead_id = str(row.get("lead_id", "")).strip()
        property_id = str(row.get("property_id", "")).strip() or "—"
        status = str(row.get("status", "")).strip().lower()
        client_name = str(row.get("client_name", "")).strip() or "—"
        chunks.append(f"🆔 <b>{lead_id}</b> | 👤 {client_name} | 🏠 {property_id} | {STATUS_LABELS.get(status, status)}")
    await message.answer("<b>Сизнинг охирги лидларингиз:</b>\n\n" + "\n".join(chunks), parse_mode=ParseMode.HTML)


async def notify_agents(user_id: int, property_id: str = "", meeting_date: str | None = None, meeting_time: str | None = None, note: str | None = None):
    session = user_data.get(user_id, {})
    agent = get_next_agent_round_robin()
    if not agent:
        return False
    client_id = session.get("client_id", "")
    lead_id = create_lead(user_id, client_id, property_id)
    text = (
        "🔥 <b>Янги лид</b>\n\n"
        f"🆔 <b>Lead ID:</b> {lead_id}\n"
        f"👤 <b>Исм:</b> {session.get('name', 'Номаълум')}\n"
        f"📞 <b>Телефон:</b> {session.get('phone', 'Йўқ')}\n"
        f"🆔 <b>Telegram ID:</b> {user_id}\n"
    )
    if property_id:
        text += f"🏠 <b>Мулк ID:</b> {property_id}\n"
    if note:
        text += f"📝 <b>Изоҳ:</b> {note}\n"
    if meeting_date and meeting_time:
        text += f"📅 <b>Учрашув санаси:</b> {meeting_date}\n⏰ <b>Учрашув вақти:</b> {meeting_time}\n"
    text += f"🕒 <b>Вақт:</b> {now_str()}"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Олдим ✅", callback_data=f"take_{lead_id}"), InlineKeyboardButton(text="Рад этилди ❌", callback_data=f"reject_{lead_id}"), InlineKeyboardButton(text="Бажарилди 🎯", callback_data=f"done_{lead_id}")]])
    try:
        agent_chat_id = int(str(agent["chat_id"]).strip())
        await bot.send_message(chat_id=agent_chat_id, text=text, parse_mode=ParseMode.HTML, reply_markup=kb)
        return True
    except Exception as e:
        print(f"[NOTIFY ERROR] {type(e).__name__}: {e}")
        return False


@dp.callback_query(F.data.startswith("take_"))
async def take_lead(callback: types.CallbackQuery):
    lead_id = callback.data.split("_", 1)[1].strip()
    agent_id = callback.from_user.id
    agent_name = callback.from_user.full_name or "Агент"
    agent_username = callback.from_user.username or ""
    row_index, row = get_lead_row(lead_id)
    if not row:
        await callback.answer("Лид топилмади ❌", show_alert=True)
        return
    if str(row.get("status", "")).strip().lower() != "new":
        await callback.answer("Бу лид аллақачон ишланган ❌", show_alert=True)
        return
    leads_sheet.update_cell(row_index, 3, str(agent_id))
    leads_sheet.update_cell(row_index, 5, "taken")
    increase_agent_leads_taken(agent_id)
    new_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Бажарилди 🎯", callback_data=f"done_{lead_id}"), InlineKeyboardButton(text="Рад этилди ❌", callback_data=f"reject_{lead_id}")]])
    try:
        await callback.message.edit_reply_markup(reply_markup=new_kb)
    except Exception:
        pass
    await callback.message.answer(
        f"✅ <b>Лид қабул қилинди</b>\n\n🆔 Lead ID: {lead_id}\n👤 Мижоз: {row.get('client_name', '—')}\n📞 Телефон: {row.get('client_phone', '—')}\n👨‍💼 Agent ID: {agent_id}\n📌 Status: {STATUS_LABELS['taken']}",
        parse_mode=ParseMode.HTML,
    )
    client_telegram_id = str(row.get("telegram_id", "")).strip()
    if client_telegram_id:
        try:
            agent_text = f"@{agent_username}" if agent_username else agent_name
            await bot.send_message(chat_id=int(client_telegram_id), text=(
                "✅ <b>Сизнинг сўровингиз агент томонидан қабул қилинди</b>\n\n"
                f"👨‍💼 <b>Агент:</b> {agent_text}\n"
                f"🆔 <b>Lead ID:</b> {lead_id}\n\n"
                "Агент яқин орада сиз билан боғланади."
            ), parse_mode=ParseMode.HTML)
        except Exception as e:
            print(f"[CLIENT NOTIFY ERROR] {type(e).__name__}: {e}")
    await callback.answer("Лид қабул қилинди ✅")


@dp.callback_query(F.data.startswith("reject_"))
async def reject_lead(callback: types.CallbackQuery):
    lead_id = callback.data.split("_", 1)[1].strip()
    row_index, row = get_lead_row(lead_id)
    if not row:
        await callback.answer("Лид топилмади ❌", show_alert=True)
        return
    status = str(row.get("status", "")).strip().lower()
    if status in {"deal", "lost", "rejected"}:
        await callback.answer("Бу лид ёпилган ❌", show_alert=True)
        return
    leads_sheet.update_cell(row_index, 5, "rejected")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        f"❌ <b>Лид рад этилди</b>\n\n🆔 Lead ID: {lead_id}\n👤 Мижоз: {row.get('client_name', '—')}\n📞 Телефон: {row.get('client_phone', '—')}\n📌 Status: {STATUS_LABELS['rejected']}",
        parse_mode=ParseMode.HTML,
    )
    client_telegram_id = str(row.get("telegram_id", "")).strip()
    if client_telegram_id:
        try:
            await bot.send_message(chat_id=int(client_telegram_id), text="⏳ <b>Сўровингиз қайта ишланмоқда</b>\n\nСизга бошқа мутахассис бириктирилиши мумкин.", parse_mode=ParseMode.HTML)
        except Exception as e:
            print(f"[CLIENT REJECT NOTIFY ERROR] {type(e).__name__}: {e}")
    await callback.answer("Лид рад этилди ❌")


@dp.callback_query(F.data.startswith("done_"))
async def done_lead(callback: types.CallbackQuery):
    lead_id = callback.data.split("_", 1)[1].strip()
    agent_id = callback.from_user.id
    agent_name = callback.from_user.full_name or "Агент"
    agent_username = callback.from_user.username or ""
    row_index, row = get_lead_row(lead_id)
    if not row:
        await callback.answer("Лид топилмади ❌", show_alert=True)
        return
    status = str(row.get("status", "")).strip().lower()
    lead_agent_id = str(row.get("agent_id", "")).strip()
    if status == "deal":
        await callback.answer("Бу лид аллақачон бажарилган ✅", show_alert=True)
        return
    if lead_agent_id and lead_agent_id != str(agent_id):
        await callback.answer("Бу лид бошқа агентга тегишли ❌", show_alert=True)
        return
    if not lead_agent_id:
        leads_sheet.update_cell(row_index, 3, str(agent_id))
    leads_sheet.update_cell(row_index, 5, "deal")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        f"🎯 <b>Лид бажарилди ва ёпилди</b>\n\n🆔 Lead ID: {lead_id}\n👤 Мижоз: {row.get('client_name', '—')}\n📞 Телефон: {row.get('client_phone', '—')}\n📌 Status: {STATUS_LABELS['deal']}",
        parse_mode=ParseMode.HTML,
    )
    client_telegram_id = str(row.get("telegram_id", "")).strip()
    if client_telegram_id:
        try:
            agent_text = f"@{agent_username}" if agent_username else agent_name
            await bot.send_message(chat_id=int(client_telegram_id), text=(
                "🎉 <b>Сизнинг сўровингиз якунланди</b>\n\n"
                f"👨‍💼 <b>Агент:</b> {agent_text}\n"
                f"🆔 <b>Lead ID:</b> {lead_id}\n\n"
                "Мурожаатингиз бўйича иш якунланди. Раҳмат!"
            ), parse_mode=ParseMode.HTML)
        except Exception as e:
            print(f"[CLIENT DONE NOTIFY ERROR] {type(e).__name__}: {e}")
    await callback.answer("Лид бажарилди 🎯")


@dp.message(F.text == "/start")
async def start_handler(message: types.Message):
    user_id = message.from_user.id
    user_data[user_id] = {
        "step": "waiting_contact",
        "mode": "sale",
        "market": "",
        "phone": "",
        "name": "",
        "client_id": make_client_id(user_id),
        "saved_to_sheet": False,
        "selected_property_id": "",
        "meeting_date": "",
        "meeting_time": "",
        "last_results": [],
    }
    await message.answer("Ассалому алайкум!\n\nGolden Key Smart AI ботга хуш келибсиз.\nИлтимос, телефон рақамингизни тугма орқали юборинг.", reply_markup=contact_keyboard())


@dp.message(F.text == "🔄 Бошидан")
async def restart_handler(message: types.Message):
    user_id = message.from_user.id
    user_data[user_id] = {
        "step": "waiting_contact",
        "mode": "sale",
        "market": "",
        "phone": "",
        "name": "",
        "client_id": make_client_id(user_id),
        "saved_to_sheet": False,
        "selected_property_id": "",
        "meeting_date": "",
        "meeting_time": "",
        "last_results": [],
    }
    await message.answer("Янги бошлаймиз.\nИлтимос, телефон рақамингизни тугма орқали юборинг.", reply_markup=contact_keyboard())


@dp.message(F.contact)
async def contact_handler(message: types.Message):
    user_id = message.from_user.id
    if user_id not in user_data:
        user_data[user_id] = {
            "step": "waiting_contact",
            "mode": "sale",
            "market": "",
            "phone": "",
            "name": "",
            "client_id": make_client_id(user_id),
            "saved_to_sheet": False,
            "selected_property_id": "",
            "meeting_date": "",
            "meeting_time": "",
            "last_results": [],
        }
    user_data[user_id]["phone"] = message.contact.phone_number
    user_data[user_id]["step"] = "waiting_name"
    await message.answer("Раҳмат.\nЭнди исмингизни киритинг:", reply_markup=ReplyKeyboardRemove())


@dp.message(F.text == "ℹ️ Ёрдам")
async def help_handler(message: types.Message):
    await message.answer(
        "Мен қуйидагиларда ёрдам бера оламан:\n\n• сотувдаги уйларни қидириш\n• янги уйлар ва иккиламчи бозор\n• ижара вариантлари\n• кредит маълумотлари\n• учрашув брон қилиш",
        reply_markup=main_menu_keyboard(),
    )


@dp.message(F.text == "🔙 Бош меню")
async def back_to_menu_handler(message: types.Message):
    user_id = message.from_user.id
    if user_id in user_data:
        user_data[user_id]["step"] = "ready"
        user_data[user_id]["mode"] = "sale"
        user_data[user_id]["market"] = ""
    await message.answer("Бош менюга қайтдик.", reply_markup=main_menu_keyboard())


@dp.message(F.text == "🏠 Уй олиш")
async def buy_menu_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session or not session.get("saved_to_sheet"):
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "buy_menu"
    session["mode"] = "sale"
    session["market"] = ""
    await message.answer("Қайси турдаги уй керак?", reply_markup=buy_menu_keyboard())


@dp.message(F.text == "🏗 Янги уйлар")
async def primary_sale_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session:
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "ready"
    session["mode"] = "sale"
    session["market"] = "primary"
    await message.answer("🏗 Янги уйлар бўйича талабингизни ёзинг.\n\nМасалан:\n• 2 хонали 40000$\n• 3 хонали 5 қават", reply_markup=main_menu_keyboard())


@dp.message(F.text == "🏠 Иккиламчи бозор")
async def secondary_sale_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session:
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "ready"
    session["mode"] = "sale"
    session["market"] = "secondary"
    await message.answer("🏠 Иккиламчи бозор бўйича талабингизни ёзинг.\n\nМасалан:\n• 3 хонали 50000$\n• 2 хонали 4 қават", reply_markup=main_menu_keyboard())


@dp.message(F.text == "🏢 Ижара")
async def rent_menu_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session or not session.get("saved_to_sheet"):
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "ready"
    session["mode"] = "rent"
    session["market"] = ""
    await message.answer("🏢 Ижара учун талабингизни ёзинг.\n\nМасалан:\n• 2 хонали 300$\n• 3 хонали 2 қават", reply_markup=main_menu_keyboard())


@dp.message(F.text == "💳 Кредит")
async def credit_menu_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session or not session.get("saved_to_sheet"):
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "credit_menu"
    await message.answer("Кредит бўйича бўлимни танланг:", reply_markup=credit_keyboard())


@dp.message(F.text == "🏗 Бирламчи бозор кредити")
async def primary_credit_handler(message: types.Message):
    await message.answer("🏗 <b>Бирламчи бозор учун кредит</b>\n\nЯнги уйларни сотиб олиш учун мос.\nКредит суммаси: <b>100 000 000 сўмдан 300 000 000 сўмгача</b>\nМуддати: <b>3 йилдан 5 йилгача</b>\nСтавка: <b>24% дан бошланади</b>", parse_mode=ParseMode.HTML, reply_markup=credit_keyboard())


@dp.message(F.text == "🏠 Иккиламчи бозор кредити")
async def secondary_credit_handler(message: types.Message):
    await message.answer("🏠 <b>Иккиламчи бозор учун кредит</b>\n\nТайёр уй-жойни сотиб олиш учун мос.\nКредит суммаси: <b>100 000 000 сўмдан 300 000 000 сўмгача</b>\nМуддати: <b>3 йилдан 5 йилгача</b>\nСтавка: <b>24% дан бошланади</b>", parse_mode=ParseMode.HTML, reply_markup=credit_keyboard())


@dp.message(F.text == "💰 100–300 млн")
async def credit_amount_handler(message: types.Message):
    await message.answer("💰 <b>Кредит суммаси</b>\n100 000 000 сўмдан 300 000 000 сўмгача.", parse_mode=ParseMode.HTML, reply_markup=credit_keyboard())


@dp.message(F.text == "📆 3–5 йил")
async def credit_term_handler(message: types.Message):
    await message.answer("📆 <b>Кредит муддати</b>\n3 йилдан 5 йилгача.", parse_mode=ParseMode.HTML, reply_markup=credit_keyboard())


@dp.message(F.text == "📈 24% дан")
async def credit_rate_handler(message: types.Message):
    await message.answer("📈 <b>Кредит ставкаси</b>\n24% дан бошланади.", parse_mode=ParseMode.HTML, reply_markup=credit_keyboard())


@dp.message(F.text == "👨‍💼 Кредит мутахассиси")
async def credit_specialist_handler(message: types.Message):
    await notify_agents(message.from_user.id, note="Кредит бўйича маслаҳат сўради")
    await message.answer("Кредит бўйича сўровингиз қабул қилинди. Мутахассис сиз билан яқин орада боғланади.", reply_markup=credit_keyboard())


@dp.message(F.text == "👨‍💼 Мутахассис билан боғланиш")
async def specialist_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id, {})
    market = session.get("market", "")
    note = "Янги уйлар бўйича маслаҳат сўради" if market == "primary" else "Иккиламчи бозор бўйича маслаҳат сўради"
    await notify_agents(user_id, note=note)
    await message.answer("Сўровингиз қабул қилинди. Мутахассис сиз билан яқин орада боғланади.", reply_markup=buy_menu_keyboard())


@dp.message(F.text == "🔍 Поиск")
async def search_handler(message: types.Message):
    user_id = message.from_user.id
    session = user_data.get(user_id)
    if not session or not session.get("saved_to_sheet"):
        await message.answer("Аввал /start ни босинг.")
        return
    session["step"] = "ready"
    session["mode"] = "sale"
    session["market"] = ""
    await message.answer("Қандай мулк кераклигини ёзинг.\n\nМасалан:\n• 3 хонали 50000$\n• 2 хонали 4 қават\n• 4 хонали 70000$", reply_markup=main_menu_keyboard())


@dp.message(F.text)
async def text_handler(message: types.Message):
    user_id = message.from_user.id
    text = (message.text or "").strip()
    if not text:
        return
    if user_id not in user_data:
        await message.answer("Аввал /start ни босинг.")
        return
    session = user_data[user_id]
    step = session.get("step")
    if step == "waiting_name":
        session["name"] = text
        session["step"] = "ready"
        register_client_if_needed(user_id)
        await message.answer(f"Раҳмат, {session['name']}!\nСизнинг мижоз ID: <b>{session['client_id']}</b>\n\nЭнди керакли бўлимни танланг.", parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())
        return
    if step == "waiting_contact":
        await message.answer("Илтимос, аввал телефон рақамингизни тугма орқали юборинг.", reply_markup=contact_keyboard())
        return
    if text == "📅 Учрашув белгилаш":
        if not session.get("selected_property_id"):
            await message.answer("Аввал бирор мулк ID рақамини танланг.", reply_markup=main_menu_keyboard())
            return
        session["step"] = "waiting_meeting_date"
        await message.answer("Санани танланг:", reply_markup=build_date_keyboard())
        return
    if text == "🔄 Яна вариант":
        await message.answer("Янги талабингизни ёзинг.", reply_markup=main_menu_keyboard())
        return
    if text == "👨‍💼 Агент билан боғланиш":
        await notify_agents(user_id, session.get("selected_property_id", ""), note="Агент билан тез боғланиш сўради")
        await message.answer("Агентга хабар юборилди. Яқин орада сиз билан боғланишади.", reply_markup=after_results_keyboard())
        return
    if step == "waiting_meeting_confirm":
        if text == "✅ Ҳа, учрашув белгилаймиз":
            session["step"] = "waiting_meeting_date"
            await message.answer("Санани танланг:", reply_markup=build_date_keyboard())
            return
        if text == "❌ Йўқ, ҳозирча керак эмас":
            session["step"] = "ready"
            await notify_agents(user_id, session.get("selected_property_id", ""))
            await message.answer("Тушунарли. Қизиқишингиз агентга юборилди.\nХоҳласангиз кейинроқ ҳам учрашув белгилашимиз мумкин.", reply_markup=after_results_keyboard())
            return
        await message.answer("Илтимос, тугмалардан бирини танланг.", reply_markup=meeting_confirm_keyboard())
        return
    if step == "waiting_meeting_date":
        if text == "🔙 Орқага":
            if session.get("selected_property_id"):
                session["step"] = "waiting_meeting_confirm"
                await message.answer("Учрашув белгилаймизми?", reply_markup=meeting_confirm_keyboard())
            else:
                session["step"] = "ready"
                await message.answer("Орқага қайтдик.", reply_markup=main_menu_keyboard())
            return
        session["meeting_date"] = text
        session["step"] = "waiting_meeting_time"
        await message.answer("Вақтни танланг:", reply_markup=build_time_keyboard())
        return
    if step == "waiting_meeting_time":
        if text == "🔙 Орқага":
            session["step"] = "waiting_meeting_date"
            await message.answer("Санани танланг:", reply_markup=build_date_keyboard())
            return
        session["meeting_time"] = text
        session["step"] = "ready"
        property_id = session.get("selected_property_id", "")
        meeting_date = session.get("meeting_date", "")
        meeting_time = session.get("meeting_time", "")
        save_meeting(user_id, property_id, meeting_date, meeting_time)
        save_history(user_id, property_id, "meeting_booked")
        await notify_agents(user_id, property_id, meeting_date, meeting_time)
        await message.answer(f"✅ Учрашув вақти сақланди.\n\n📅 Сана: {meeting_date}\n⏰ Вақт: {meeting_time}\n\nАгентга юборилди. Яқин орада сиз билан боғланишади.", reply_markup=main_menu_keyboard())
        return
    if text.isdigit():
        property_id = text
        session["selected_property_id"] = property_id
        session["step"] = "waiting_meeting_confirm"
        save_history(user_id, property_id, "selected_property")
        await message.answer(f"Сиз <b>{property_id}</b> ID ли мулкни танладингиз.\n\nУчрашув вақтини белгилаймизми?", parse_mode=ParseMode.HTML, reply_markup=meeting_confirm_keyboard())
        return
    try:
        filters = await parse_query(text)
        if not isinstance(filters, dict):
            filters = {}
    except Exception as e:
        logger.exception("AI parse xatosi: %s", e)
        filters = {}
    mode = session.get("mode", "sale")
    market = session.get("market", "")
    properties = load_properties()
    results = filter_properties(properties, filters, mode=mode, market=market)
    session["last_results"] = [item["id"] for item in results[:10]]
    if not results:
        if mode == "rent":
            title = "ижара"
        elif market == "primary":
            title = "янги уйлар"
        elif market == "secondary":
            title = "иккиламчи бозор"
        else:
            title = "сотув"
        await message.answer(f"Кечирасиз, {title} бўйича мос вариант топилмади.\nБошқача фильтр билан қайта ёзиб кўринг.", reply_markup=main_menu_keyboard())
        return
    if mode == "rent":
        title = "Ижара"
    elif market == "primary":
        title = "Янги уйлар"
    elif market == "secondary":
        title = "Иккиламчи бозор"
    else:
        title = "Сотув"
    await message.answer(f"{title} бўйича <b>{len(results)}</b> та мос вариант топилди.\nҚуйида биринчи вариантлар:", parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard())
    for item in results[:5]:
        try:
            save_history(user_id, str(item["id"]), "offered_property")
        except Exception:
            pass
        prop_text = format_property(item)
        try:
            ai_text = await sales_message(text, item)
        except Exception:
            ai_text = "Бу вариант сизнинг талабингизга яқин. Хоҳласангиз, шу уй бўйича агент билан тез боғлантириб берамиз."
        await message.answer(f"{prop_text}\n\n💬 <b>AI тавсия:</b>\n{ai_text}", parse_mode=ParseMode.HTML, reply_markup=after_results_keyboard())
    try:
        final_text = await closing_message()
    except Exception:
        final_text = "Агар ушбу вариантлардан бири сизга маъқул бўлса, ID рақамини юборинг ёки учрашув белгилаш тугмасини босинг."
    await message.answer(final_text, reply_markup=after_results_keyboard())


async def main():
    logger.info("Bot ishga tushdi...")
    ensure_agents_header()
    ensure_leads_header()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
