#!/usr/bin/env python3
import os
import re
import sys
import json
import time
import html
import asyncio
import requests
import gspread
from telethon import TelegramClient, events

# --- Загрузка .env ---
ENV_PATH = os.path.expanduser("~/inferno-mcp/.env")
if os.path.isfile(ENV_PATH):
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
ALLOWED_IDS = [
    int(x.strip()) for x in os.environ.get("ALLOWED_TG_IDS", "").split(",") if x.strip().isdigit()
]
CREDS_PATH = os.path.expanduser("~/creds.json")
SPREADSHEET_NAME = "INFERNO_Clan_Database_Master"
SESSION_PATH = os.path.expanduser("~/inferno-mcp/spy")

# --- Автопоиск api_id, api_hash, chat_id как в dump_smart.py ---
api_id = api_hash = chat_id = None
for p in ["~/dump_today.py", "~/dump_chat.py", "~/dump_recent.py", "~/sync_sheets.py"]:
    fp = os.path.expanduser(p)
    if not os.path.exists(fp):
        continue
    src = open(fp, encoding="utf-8", errors="ignore").read()
    if not api_id:
        m = re.search(r'(?i)api_id\s*=\s*[\'"]?(\d+)[\'"]?', src)
        if m:
            api_id = int(m.group(1))
    if not api_hash:
        m = re.search(r'[\'"]([0-9a-f]{32})[\'"]', src)
        if m:
            api_hash = m.group(1)
    if not chat_id:
        m = re.search(r'(-100\d+)', src)
        if m:
            chat_id = int(m.group(1))

if not (api_id and api_hash and chat_id):
    print("❌ Не удалось найти api_id / api_hash / chat_id в старых скриптах.")
    sys.exit(1)

# --- Вспомогательные функции ---
def notify_admin(text_html):
    if not TG_TOKEN or not ALLOWED_IDS:
        print(text_html)
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    for uid in ALLOWED_IDS:
        try:
            r = requests.post(url, json={"chat_id": uid, "text": text_html, "parse_mode": "HTML"}, timeout=15)
            if not r.json().get("ok"):
                requests.post(url, json={"chat_id": uid, "text": re.sub(r"<[^>]+>", "", text_html)}, timeout=15)
        except Exception as e:
            print(f"Ошибка отправки в ТГ: {e}")

def check_db_user(tg_id, username):
    try:
        gc = gspread.service_account(filename=CREDS_PATH)
        ws = gc.open(SPREADSHEET_NAME).worksheet("База_игроков")
        rows = ws.get_all_values()[1:]
        u_low = f"@{username.lower()}" if username else ""
        for r in rows:
            r_tg = r[9].strip() if len(r) > 9 else ""
            r_contact = r[8].strip().lower() if len(r) > 8 else ""
            if (r_tg and r_tg == str(tg_id)) or (u_low and u_low in r_contact):
                nick = r[4].strip() if len(r) > 4 else "—"
                sq = r[1].strip() if len(r) > 1 else "—"
                st = r[6].strip() if len(r) > 6 else "—"
                note = r[14].strip() if len(r) > 14 else ""
                return {"found": True, "nick": nick, "squad": sq, "status": st, "note": note}
    except Exception as e:
        print(f"Ошибка проверки БД: {e}")
    return {"found": False}

def extract_anketa_gemini(messages_text):
    if not GEMINI_KEY:
        return None
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
    prompt = (
        "Ты парсер анкет новичков игрового клана INFERNO (MadOut2).\n"
        "Проанализируй сообщения новичка в чате и вытащи данные, если он их написал.\n"
        "Верни СТРОГО JSON без markdown:\n"
        '{"has_info": true/false, "player_id": "числовой ID или пусто", "nick": "ник или пусто", '
        '"name": "имя или пусто", "city": "город или пусто", "squad_num": "1..5 или пусто"}\n'
        "Ставь has_info=true только если найдено хотя бы 2 поля (например, ID и ник, или имя и город, или ID).\n\n"
        f"Сообщения новичка:\n{messages_text}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}
    }
    try:
        r = requests.post(url, headers={"x-goog-api-key": GEMINI_KEY}, json=payload, timeout=25)
        data = r.json()
        txt = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(txt)
    except Exception as e:
        print(f"Ошибка Gemini: {e}")
        return None

# --- Список наблюдения за новичками (30 минут) ---
# {user_id: {"expires": ts, "username": str, "fullname": str, "msgs": [], "sent": bool}}
WATCHLIST = {}
WATCH_TTL = 1800

client = TelegramClient(SESSION_PATH, api_id, api_hash)

@client.on(events.ChatAction(chats=chat_id))
async def on_join(event):
    if not (event.user_joined or event.user_added):
        return
    users = await event.get_users()
    for u in users:
        if u.bot:
            continue
        uid = u.id
        uname = u.username or ""
        fullname = " ".join(filter(None, [u.first_name, u.last_name])).strip() or "Без имени"
        contact = f"@{uname}" if uname else "без @тега"

        db = await asyncio.to_thread(check_db_user, uid, uname)
        if db["found"]:
            if db["status"] == "Кик / ЧС":
                badge = "🚨 <b>АХТУНГ! В ЧЁРНОМ СПИСКЕ!</b>"
            else:
                badge = "♻️ <b>Уже есть в базе!</b>"
            msg = (
                f"{badge}\n"
                f"👤 {html.escape(fullname)} ({html.escape(contact)}, ID: <code>{uid}</code>)\n"
                f"📋 В таблице: <b>{html.escape(db['nick'])}</b> | {html.escape(db['squad'])} | "
                f"Статус: <b>{html.escape(db['status'])}</b>"
                + (f"\n📝 Прим: {html.escape(db['note'])}" if db["note"] else "")
            )
        else:
            msg = (
                f"👀 <b>Новый участник в чате!</b>\n"
                f"👤 {html.escape(fullname)} ({html.escape(contact)}, ID: <code>{uid}</code>)\n"
                f"В базе не найден. Взял на карандаш на 30 мин — жду анкету."
            )
            WATCHLIST[uid] = {
                "expires": time.time() + WATCH_TTL,
                "username": uname,
                "fullname": fullname,
                "msgs": [],
                "sent": False,
            }

        await asyncio.to_thread(notify_admin, msg)

@client.on(events.NewMessage(chats=chat_id))
async def on_msg(event):
    uid = event.sender_id
    if uid not in WATCHLIST:
        return
    item = WATCHLIST[uid]
    if time.time() > item["expires"]:
        WATCHLIST.pop(uid, None)
        return
    text = (event.raw_text or "").strip()
    if not text:
        return

    item["msgs"].append(text)
    if len(item["msgs"]) > 8:
        item["msgs"] = item["msgs"][-8:]

    combined = "\n".join(item["msgs"])
    parsed = await asyncio.to_thread(extract_anketa_gemini, combined)
    if not parsed or not parsed.get("has_info"):
        return

    pid = parsed.get("player_id") or "[ID]"
    sq = parsed.get("squad_num") or "3"
    nick = parsed.get("nick") or "[НИК]"
    name = parsed.get("name") or "[УТОЧНИТЬ]"
    city = parsed.get("city") or "[УТОЧНИТЬ]"
    contact = f"@{item['username']}" if item["username"] else item["fullname"]

    cmd = f"/add {pid} | {sq} | {nick} | {contact} | {name} | {city}"
    alert = (
        f"📝 <b>Собрал анкету новичка!</b>\n"
        f"👤 {html.escape(item['fullname'])} (TG_ID: <code>{uid}</code>)\n"
        f"💬 Из чата: <i>{html.escape(combined[:250])}</i>\n\n"
        f"Готовая команда (нажми, чтобы скопировать):\n"
        f"<code>{html.escape(cmd)}</code>"
    )
    await asyncio.to_thread(notify_admin, alert)
    # Если уже поймали и ID, и ник — снимаем с наблюдения
    if parsed.get("player_id") and parsed.get("nick"):
        WATCHLIST.pop(uid, None)

async def main():
    await client.start()
    print(f"🕵️ INFERNO Spy запущен! Слушаю чат {chat_id}...")
    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
