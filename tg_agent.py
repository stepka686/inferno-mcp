import base64
#!/usr/bin/env python3
import os
import re
import html
import sys
import time
import threading
import requests
from agent import MCPClient, mcp_to_gemini_tools, ask_gemini, SERVER_PATH

TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_API = f"https://api.telegram.org/bot{TG_TOKEN}"
ALLOWED_IDS = {
    int(x.strip()) for x in os.environ.get("ALLOWED_TG_IDS", "").split(",") if x.strip().isdigit()
}

def tg_call(method, data=None, timeout=35):
    r = requests.post(f"{TG_API}/{method}", json=data or {}, timeout=timeout)
    return r.json()

def md_to_tg_html(text):
    t = html.escape(text)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return t

def send_photos(chat_id, paths, caption=None):
    import json as _j
    valid = [p for p in paths if os.path.isfile(p)]
    if not valid:
        return False
    if len(valid) == 1:
        with open(valid[0], "rb") as f:
            data = {"chat_id": chat_id}
            if caption:
                data["caption"] = caption
            requests.post(f"{TG_API}/sendPhoto", data=data, files={"photo": f}, timeout=45)
    else:
        files = {}
        media = []
        opened = []
        try:
            for i, p in enumerate(valid):
                fh = open(p, "rb")
                opened.append(fh)
                key = f"file{i}"
                files[key] = fh
                item = {"type": "photo", "media": f"attach://{key}"}
                if i == 0 and caption:
                    item["caption"] = caption
                media.append(item)
            requests.post(f"{TG_API}/sendMediaGroup", data={"chat_id": chat_id, "media": _j.dumps(media)}, files=files, timeout=60)
        finally:
            for fh in opened:
                fh.close()
    return True

def trim_history(h, limit=30):
    if len(h) <= limit:
        return h
    h = h[-limit:]
    while h and (h[0].get("role") != "user" or any("functionResponse" in p for p in h[0].get("parts", []))):
        h.pop(0)
    return h

def send_long(chat_id, text, reply_markup=None):
    for i in range(0, len(text), 4000):
        chunk = text[i:i+4000]
        data = {
            "chat_id": chat_id,
            "text": md_to_tg_html(chunk),
            "parse_mode": "HTML"
        }
        if reply_markup and i + 4000 >= len(text):
            data["reply_markup"] = reply_markup
        res = tg_call("sendMessage", data)
        if not res.get("ok"):
            data.pop("parse_mode", None)
            tg_call("sendMessage", data)

def main():
    if not TG_TOKEN:
        print("❌ Задай TG_BOT_TOKEN в ~/inferno-mcp/.env")
        sys.exit(1)

    mcp = MCPClient(SERVER_PATH)
    mcp_lock = threading.Lock()
    tools = mcp.list_tools()
    gemini_tools = mcp_to_gemini_tools(tools)
    histories = {}
    pending_writes = {}
    WRITE_TOOLS = {"add_player", "update_player_status", "change_player_nick"}

    import datetime
    import json

    MONTHS = {
        'январ': 1, 'феврал': 2, 'март': 3, 'апрел': 4, 'май': 5, 'юн': 6,
        'юл': 7, 'август': 8, 'сентябр': 9, 'октябр': 10, 'ноябр': 11, 'декабр': 12
    }

    def parse_return_date(note_text):
        if not note_text:
            return None
        today = datetime.date.today()
        current_year = today.year

        def _adjust_year(m, y_str):
            if y_str:
                y = int(y_str)
                return y + 2000 if y < 100 else y
            if m < today.month - 6:
                return current_year + 1
            if m > today.month + 6:
                return current_year - 1
            return current_year

        matches = list(re.finditer(r'\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b', note_text))
        if matches:
            m = matches[-1]
            day, month, year_str = int(m.group(1)), int(m.group(2)), m.group(3)
            try:
                return datetime.date(_adjust_year(month, year_str), month, day)
            except ValueError:
                pass

        matches2 = list(re.finditer(r'(?:до|по)\s+(\d{1,2})\s+([а-яА-ЯёЁ]+)', note_text.lower()))
        if matches2:
            m2 = matches2[-1]
            day, month_word = int(m2.group(1)), m2.group(2)
            month = next((v for k, v in MONTHS.items() if month_word.startswith(k)), None)
            if month:
                try:
                    return datetime.date(_adjust_year(month, None), month, day)
                except ValueError:
                    pass
        return None

    def get_inactive_players_list():
        try:
            with mcp_lock:
                res = mcp.call_tool("get_inactive_players", {})
        except Exception as e:
            print(f"Error calling get_inactive_players: {e}")
            return []

        if not isinstance(res, str):
            return []

        normalized = []
        pattern = re.compile(r'^-\s*\[(.*?)\]\s*(.*?)\s*\(ID:\s*(.*?)\)\s*\|\s*(.*?)\s*\|\s*Прим:\s*(.*)$')
        for line in res.splitlines():
            m = pattern.match(line.strip())
            if m:
                normalized.append({
                    "squad": m.group(1).strip(),
                    "nick": m.group(2).strip(),
                    "player_id": m.group(3).strip(),
                    "status": m.group(4).strip(),
                    "note": m.group(5).strip(),
                })
        return normalized

    def check_vacations(chat_id=None):
        today = datetime.date.today()
        players = get_inactive_players_list()
        overdue = []
        
        for p in players:
            status = p.get("status", "").lower()
            if "отпуск" in status:
                note = p.get("note", "")
                ret_date = parse_return_date(note)
                if ret_date and ret_date <= today:
                    p["return_date"] = ret_date
                    overdue.append(p)
                    
        target_chats = [chat_id] if chat_id else list(ALLOWED_IDS)
        if not target_chats:
            return

        if not overdue:
            if chat_id:
                for cid in target_chats:
                    send_long(cid, "✅ Просроченных отпусков нет")
            return

        lines = ["🏖 <b>Обнаружены просроченные отпуска:</b>\n"]
        for p in overdue:
            nick = p.get("nick") or "Без ника"
            pid = p.get("player_id") or ""
            note = p.get("note") or "нет примечания"
            rdate = p.get("return_date")
            lines.append(f"• <b>{nick}</b> (ID: <code>{pid}</code>)\n  Дата возврата: {rdate}\n  Примечание: {note}")
        
        lines.append("\n💡 <i>Предложение:</i> переведите этих игроков в статус «Актив» (можно отправить задачу боту, например: <i>«Переведи игрока [ник] в Актив»</i>).")
        text_msg = "\n".join(lines)
        
        for cid in target_chats:
            send_long(cid, text_msg)

    def vacation_background_loop():
        last_checked_date = None
        while True:
            try:
                now = datetime.datetime.now()
                today_date = now.date()
                if now.hour >= 10 and last_checked_date != today_date:
                    check_vacations()
                    last_checked_date = today_date
            except Exception as e:
                print(f"Error in vacation_background_loop: {e}")
            time.sleep(600)

    vac_thread = threading.Thread(target=vacation_background_loop, daemon=True)
    vac_thread.start()

    print(f"🤖 INFERNO TG-Агент запущен! MCP-инструментов: {len(tools)}")
    if not ALLOWED_IDS:
        print("⚠️ ALLOWED_TG_IDS пуст — напиши боту любое сообщение, чтобы увидеть свой ID.")

    offset = 0
    try:
        while True:
            try:
                res = tg_call("getUpdates", {"offset": offset, "timeout": 25}, timeout=35)
                if not res.get("ok"):
                    time.sleep(3)
                    continue

                for upd in res.get("result", []):
                    offset = upd["update_id"] + 1

                    # Handle callback_query
                    cbq = upd.get("callback_query")
                    if cbq:
                        user_id = cbq["from"]["id"]
                        if user_id not in ALLOWED_IDS:
                            tg_call("answerCallbackQuery", {"callback_query_id": cbq["id"], "text": "⛔ Нет доступа"})
                            continue

                        chat_id = cbq["message"]["chat"]["id"]
                        message_id = cbq["message"]["message_id"]
                        data_val = cbq.get("data", "")

                        tg_call("answerCallbackQuery", {"callback_query_id": cbq["id"]})

                        try:
                            tg_call("editMessageReplyMarkup", {
                                "chat_id": chat_id,
                                "message_id": message_id,
                                "reply_markup": {"inline_keyboard": []}
                            })
                        except Exception:
                            pass

                        if data_val == "write_cancel":
                            pending_writes.pop(chat_id, None)
                            h = histories.get(chat_id, [])
                            if h and h[-1].get("role") == "model" and any("functionCall" in p for p in h[-1].get("parts", [])):
                                h.pop()
                            tg_call("sendMessage", {"chat_id": chat_id, "text": "❌ Запись в таблицу отменена."})
                            continue

                        if data_val == "write_confirm":
                            pending = pending_writes.pop(chat_id, None)
                            if not pending:
                                tg_call("sendMessage", {"chat_id": chat_id, "text": "⚠️ Нет ожидающих действий."})
                                continue
                            status_msg = tg_call("sendMessage", {"chat_id": chat_id, "text": "⚙️ Выполняю подтверждённую запись..."})
                            status_id = status_msg.get("result", {}).get("message_id")
                            history = histories.setdefault(chat_id, [])
                            try:
                                fn_responses = []
                                for fc in pending:
                                    name = fc["name"]
                                    args = fc.get("args", {})
                                    with mcp_lock:
                                        result = mcp.call_tool(name, args)
                                    fn_responses.append({
                                        "functionResponse": {
                                            "name": name,
                                            "response": {"result": result}
                                        }
                                    })
                                history.append({"role": "user", "parts": fn_responses})
                                data = ask_gemini(history, gemini_tools)
                                cand = data["candidates"][0]["content"]
                                history.append(cand)
                                reply = "\n".join(p["text"] for p in cand.get("parts", []) if "text" in p).strip() or "✅ Готово."
                                if status_id:
                                    try:
                                        tg_call("deleteMessage", {"chat_id": chat_id, "message_id": status_id})
                                    except Exception:
                                        pass
                                send_long(chat_id, reply)
                            except Exception as e:
                                err_text = f"❌ Ошибка записи: {re.sub('bot[0-9]+:[A-Za-z0-9_-]+', 'bot***', str(e))}"
                                if status_id:
                                    tg_call("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": err_text})
                                else:
                                    tg_call("sendMessage", {"chat_id": chat_id, "text": err_text})
                            continue

                        user_text = "Да" if data_val == "confirm_yes" else "Отмена"
                        
                        # Process as user message
                        status_msg = tg_call("sendMessage", {"chat_id": chat_id, "text": f"👤 <b>{user_text}</b>", "parse_mode": "HTML"})
                        status_id = status_msg.get("result", {}).get("message_id")

                        history = histories.setdefault(chat_id, [])
                        history.append({"role": "user", "parts": [{"text": user_text}]})
                        histories[chat_id] = trim_history(history, 30)
                        history = histories[chat_id]

                        try:
                            while True:
                                data = ask_gemini(history, gemini_tools)
                                cand = data["candidates"][0]["content"]
                                history.append(cand)
                                parts = cand.get("parts", [])

                                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                                if not fn_calls:
                                    reply = "\n".join(p["text"] for p in parts if "text" in p).strip() or "Пустой ответ."
                                    if status_id:
                                        try:
                                            tg_call("deleteMessage", {"chat_id": chat_id, "message_id": status_id})
                                        except Exception:
                                            pass
                                    
                                    lower_reply = reply.lower()
                                    reply_markup = None
                                    if any(k in lower_reply for k in ["подтверд", "применить", "выполнить"]) and "?" in reply:
                                        reply_markup = {
                                            "inline_keyboard": [[
                                                {"text": "✅ Подтвердить", "callback_data": "confirm_yes"},
                                                {"text": "❌ Отмена", "callback_data": "confirm_no"}
                                            ]]
                                        }
                                    send_long(chat_id, reply, reply_markup=reply_markup)
                                    break

                                fn_responses = []
                                for fc in fn_calls:
                                    name = fc["name"]
                                    args = fc.get("args", {})
                                    if status_id:
                                        tg_call("editMessageText", {
                                            "chat_id": chat_id,
                                            "message_id": status_id,
                                            "text": f"⚙️ [MCP] вызываю {name}..."
                                        })
                                    with mcp_lock:
                                        result = mcp.call_tool(name, args)
                                    if name == "generate_roster_images":
                                        _paths = [l.strip() for l in str(result).splitlines() if l.strip().endswith(".png")]
                                        if _paths:
                                            send_photos(chat_id, _paths)
                                    fn_responses.append({
                                        "functionResponse": {
                                            "name": name,
                                            "response": {"result": result}
                                        }
                                    })
                                history.append({"role": "user", "parts": fn_responses})

                        except Exception as e:
                            err_text = f"❌ Ошибка: {re.sub('bot[0-9]+:[A-Za-z0-9_-]+', 'bot***', str(e))}"
                            if status_id:
                                tg_call("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": err_text})
                            else:
                                tg_call("sendMessage", {"chat_id": chat_id, "text": err_text})
                        continue

                    msg = upd.get("message") or {}
                    text = (msg.get("text") or msg.get("caption") or "").strip()
                    photo = msg.get("photo")
                    if not text and not photo:
                        continue

                    chat_id = msg["chat"]["id"]
                    user_id = msg["from"]["id"]

                    if user_id not in ALLOWED_IDS:
                        print(f"🚫 Доступ запрещён для user_id={user_id} ({msg['from'].get('username', '')})")
                        tg_call("sendMessage", {"chat_id": chat_id, "text": f"⛔ Нет доступа. Твой ID: {user_id}"})
                        continue

                    if text in {"/start", "/help"}:
                        tg_call("sendMessage", {
                            "chat_id": chat_id,
                            "text": (
                                f"🔥 INFERNO ИИ-Агент на связи!\n"
                                f"Подключено MCP-инструментов: {len(tools)}\n\n"
                                f"Пиши любую задачу обычным языком.\n"
                                f"/pic [1..5] — карточки составов\n"
                                f"/vacations — проверка отпусков\n"
                                f"/tools — список инструментов\n"
                                f"/reset — очистить историю диалога"
                            )
                        })
                        continue

                    if text == "/reset":
                        histories.pop(chat_id, None)
                        tg_call("sendMessage", {"chat_id": chat_id, "text": "🧹 История диалога очищена."})
                        continue

                    if text.startswith("/pic"):
                        arg = text.replace("/pic", "", 1).strip()
                        args = {"squad_num": int(arg)} if arg in {"1", "2", "3", "4", "5"} else {}
                        w = tg_call("sendMessage", {"chat_id": chat_id, "text": "⏳ Генерирую карточки..."})
                        wid = w.get("result", {}).get("message_id")
                        with mcp_lock:
                            res_txt = mcp.call_tool("generate_roster_images", args)
                        paths = [l.strip() for l in str(res_txt).splitlines() if l.strip().endswith(".png")]
                        if paths and send_photos(chat_id, paths, caption=f"🔥 INFERNO ({arg + ' состав' if arg else 'все составы'})"):
                            if wid:
                                try:
                                    tg_call("deleteMessage", {"chat_id": chat_id, "message_id": wid})
                                except Exception:
                                    pass
                        else:
                            if wid:
                                tg_call("editMessageText", {"chat_id": chat_id, "message_id": wid, "text": f"❌ {res_txt}"})
                            else:
                                send_long(chat_id, f"❌ {res_txt}")
                        continue

                    if text == "/vacations":
                        check_vacations(chat_id=chat_id)
                        continue

                    if text == "/tools":
                        names = "\n".join(f"• {t['name']}" for t in tools)
                        tg_call("sendMessage", {"chat_id": chat_id, "text": f"🛠 Инструменты ({len(tools)}):\n{names}"})
                        continue

                    status_msg = tg_call("sendMessage", {"chat_id": chat_id, "text": "⏳ Думаю..."})
                    status_id = status_msg.get("result", {}).get("message_id")

                    history = histories.setdefault(chat_id, [])
                    if chat_id in pending_writes:
                        pending_writes.pop(chat_id, None)
                        if history and history[-1].get("role") == "model" and any("functionCall" in p for p in history[-1].get("parts", [])):
                            history.pop()
                    user_parts = []
                    if photo:
                        try:
                            f_info = tg_call("getFile", {"file_id": photo[-1]["file_id"]})
                            if f_info.get("ok"):
                                f_path = f_info["result"]["file_path"]
                                img_b = requests.get(f"https://api.telegram.org/file/bot{TG_TOKEN}/{f_path}", timeout=30).content
                                user_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img_b).decode()}})
                        except Exception as _e:
                            print(f"Ошибка загрузки фото: {_e}", flush=True)
                    user_parts.append({"text": text or "Посмотри на это изображение и разбери, что на нём."})
                    history.append({"role": "user", "parts": user_parts})
                    histories[chat_id] = trim_history(history, 30)
                    history = histories[chat_id]

                    try:
                        while True:
                            data = ask_gemini(history, gemini_tools)
                            cand = data["candidates"][0]["content"]
                            history.append(cand)
                            parts = cand.get("parts", [])

                            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                            if not fn_calls:
                                reply = "\n".join(p["text"] for p in parts if "text" in p).strip() or "Пустой ответ."
                                if status_id:
                                    try:
                                        tg_call("deleteMessage", {"chat_id": chat_id, "message_id": status_id})
                                    except Exception:
                                        pass
                                
                                lower_reply = reply.lower()
                                reply_markup = None
                                if any(k in lower_reply for k in ["подтверд", "применить", "выполнить"]) and "?" in reply:
                                    reply_markup = {
                                        "inline_keyboard": [[
                                            {"text": "✅ Подтвердить", "callback_data": "confirm_yes"},
                                            {"text": "❌ Отмена", "callback_data": "confirm_no"}
                                        ]]
                                    }
                                send_long(chat_id, reply, reply_markup=reply_markup)
                                break

                            if any(fc["name"] in WRITE_TOOLS for fc in fn_calls):
                                pending_writes[chat_id] = fn_calls
                                if status_id:
                                    try:
                                        tg_call("deleteMessage", {"chat_id": chat_id, "message_id": status_id})
                                    except Exception:
                                        pass
                                preview = []
                                for fc in fn_calls:
                                    preview.append(f"• `{fc['name']}`: `{json.dumps(fc.get('args', {}), ensure_ascii=False)}`")
                                confirm_markup = {
                                    "inline_keyboard": [[
                                        {"text": "✅ Подтвердить запись", "callback_data": "write_confirm"},
                                        {"text": "❌ Отмена", "callback_data": "write_cancel"}
                                    ]]
                                }
                                send_long(
                                    chat_id,
                                    "⚠️ **Требуется подтверждение записи в таблицу:**\n" + "\n".join(preview),
                                    reply_markup=confirm_markup
                                )
                                break

                            fn_responses = []
                            for fc in fn_calls:
                                name = fc["name"]
                                args = fc.get("args", {})
                                if status_id:
                                    tg_call("editMessageText", {
                                        "chat_id": chat_id,
                                        "message_id": status_id,
                                        "text": f"⚙️ [MCP] вызываю {name}..."
                                    })
                                with mcp_lock:
                                    result = mcp.call_tool(name, args)
                                fn_responses.append({
                                    "functionResponse": {
                                        "name": name,
                                        "response": {"result": result}
                                    }
                                })
                            history.append({"role": "user", "parts": fn_responses})

                    except Exception as e:
                        err_text = f"❌ Ошибка: {re.sub('bot[0-9]+:[A-Za-z0-9_-]+', 'bot***', str(e))}"
                        if status_id:
                            tg_call("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": err_text})
                        else:
                            tg_call("sendMessage", {"chat_id": chat_id, "text": err_text})

            except requests.exceptions.RequestException:
                time.sleep(3)
            except KeyboardInterrupt:
                break
    finally:
        mcp.close()

if __name__ == "__main__":
    main()
