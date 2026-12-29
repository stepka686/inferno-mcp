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

                        user_text = "Да" if data_val == "confirm_yes" else "Отмена"
                        
                        # Process as user message
                        status_msg = tg_call("sendMessage", {"chat_id": chat_id, "text": f"👤 <b>{user_text}</b>", "parse_mode": "HTML"})
                        status_id = status_msg.get("result", {}).get("message_id")

                        history = histories.setdefault(chat_id, [])
                        history.append({"role": "user", "parts": [{"text": user_text}]})
                        if len(history) > 30:
                            histories[chat_id] = history[-30:]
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
                                f"/tools — список инструментов\n"
                                f"/reset — очистить историю диалога"
                            )
                        })
                        continue

                    if text == "/reset":
                        histories.pop(chat_id, None)
                        tg_call("sendMessage", {"chat_id": chat_id, "text": "🧹 История диалога очищена."})
                        continue

                    if text == "/tools":
                        names = "\n".join(f"• {t['name']}" for t in tools)
                        tg_call("sendMessage", {"chat_id": chat_id, "text": f"🛠 Инструменты ({len(tools)}):\n{names}"})
                        continue

                    status_msg = tg_call("sendMessage", {"chat_id": chat_id, "text": "⏳ Думаю..."})
                    status_id = status_msg.get("result", {}).get("message_id")

                    history = histories.setdefault(chat_id, [])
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
                    if len(history) > 30:
                        histories[chat_id] = history[-30:]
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
