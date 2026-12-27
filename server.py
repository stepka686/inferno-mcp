#!/usr/bin/env python3
import sys
import json
import os
from datetime import datetime
import gspread

CREDS_PATH = os.path.expanduser("~/creds.json")
SPREADSHEET_NAME = "INFERNO_Clan_Database_Master"
ACTIVE_STATUSES = {"Актив", "Отпуск", "Неактив >7д"}
ALL_STATUSES = {"Актив", "Отпуск", "Неактив >7д", "Вышел", "Кик / ЧС"}

_sh_cache = None

def get_spreadsheet():
    global _sh_cache
    if _sh_cache is None:
        gc = gspread.service_account(filename=CREDS_PATH)
        _sh_cache = gc.open(SPREADSHEET_NAME)
    return _sh_cache

def get_players_ws():
    return get_spreadsheet().worksheet("База_игроков")

def get_players_rows():
    rows = get_players_ws().get_all_values()
    return rows[1:] if len(rows) > 1 else []

def safe_get(row, idx):
    return row[idx].strip() if idx < len(row) else ""

def today_str():
    return datetime.now().strftime("%d.%m.%Y")

# --- Инструменты на чтение ---

def tool_get_squad_stats(_args):
    rows = get_players_rows()
    stats = {f"{i} состав": {"total": 0, "Актив": 0, "Отпуск": 0, "Неактив >7д": 0} for i in range(1, 6)}
    for r in rows:
        sq = safe_get(r, 1)
        st = safe_get(r, 6)
        if sq in stats and st in ACTIVE_STATUSES:
            stats[sq]["total"] += 1
            stats[sq][st] += 1
    lines = ["Сводка по составам INFERNO (лимит 30):"]
    for sq, d in stats.items():
        free = 30 - d["total"]
        lines.append(
            f"- {sq}: {d['total']}/30 (свободно: {free}) | "
            f"Актив: {d['Актив']}, Отпуск: {d['Отпуск']}, Неактив >7д: {d['Неактив >7д']}"
        )
    return "\n".join(lines)

def tool_find_player(args):
    q = str(args.get("query", "")).strip().lower()
    if not q:
        return "Ошибка: передай непустой параметр query."
    rows = get_players_rows()
    found = []
    for r in rows:
        pid = safe_get(r, 0)
        sq = safe_get(r, 1)
        nick = safe_get(r, 4)
        role = safe_get(r, 5)
        status = safe_get(r, 6)
        contact = safe_get(r, 8)
        name = safe_get(r, 10)
        note = safe_get(r, 14)
        haystack = f"{pid} {nick} {contact} {name}".lower()
        if q in haystack:
            found.append(
                f"ID: {pid} | Ник: {nick} | {sq} | Роль: {role} | Статус: {status} | "
                f"Контакт: {contact} | Имя: {name}" + (f" | Прим: {note}" if note else "")
            )
    if not found:
        return f"По запросу '{q}' никого не найдено."
    return f"Найдено ({len(found)}):\n" + "\n".join(found[:20])

def tool_get_squad_roster(args):
    sq_num = str(args.get("squad_num", "")).strip()
    target = f"{sq_num} состав"
    rows = get_players_rows()
    members = []
    for r in rows:
        if safe_get(r, 1) == target and safe_get(r, 6) in ACTIVE_STATUSES:
            members.append(
                f"- {safe_get(r, 4)} (ID: {safe_get(r, 0)}) | {safe_get(r, 5)} | {safe_get(r, 6)} | {safe_get(r, 8)}"
            )
    if not members:
        return f"В '{target}' никого не найдено."
    return f"Список '{target}' ({len(members)}/30):\n" + "\n".join(members)

def tool_get_inactive_players(args):
    sq_num = args.get("squad_num")
    target = f"{sq_num} состав" if sq_num else None
    rows = get_players_rows()
    res = []
    for r in rows:
        sq = safe_get(r, 1)
        st = safe_get(r, 6)
        if st in {"Отпуск", "Неактив >7д"} and (target is None or sq == target):
            note = safe_get(r, 14) or "без примечания"
            res.append(f"- [{sq}] {safe_get(r, 4)} (ID: {safe_get(r, 0)}) | {st} | Прим: {note}")
    if not res:
        return "В отпуске и неактиве никого нет."
    return f"Отпуск / Неактив >7д ({len(res)}):\n" + "\n".join(res)

def tool_get_blacklist(_args):
    rows = get_players_rows()
    res = []
    for r in rows:
        if safe_get(r, 6) == "Кик / ЧС":
            note = safe_get(r, 14) or "причина не указана"
            res.append(f"- {safe_get(r, 4)} (ID: {safe_get(r, 0)}) | Контакт: {safe_get(r, 8)} | Причина: {note}")
    if not res:
        return "Чёрный список пуст."
    return f"Чёрный список ({len(res)}):\n" + "\n".join(res[:30])

# --- Инструменты на запись (с авто-логированием) ---

def tool_update_player_status(args):
    pid = str(args.get("player_id", "")).strip()
    new_status = str(args.get("new_status", "")).strip()
    new_squad_num = args.get("new_squad_num")
    reason = str(args.get("reason", "")).strip()

    if not pid:
        return "Ошибка: не указан player_id."
    if new_status and new_status not in ALL_STATUSES:
        return f"Ошибка: недопустимый статус '{new_status}'. Разрешены: {', '.join(ALL_STATUSES)}"

    ws = get_players_ws()
    all_rows = ws.get_all_values()
    row_idx = None
    target_row = None
    for i, r in enumerate(all_rows[1:], start=2):
        if safe_get(r, 0) == pid:
            row_idx = i
            target_row = r
            break

    if row_idx is None:
        return f"Игрок с ID '{pid}' не найден в База_игроков."

    old_sq = safe_get(target_row, 1)
    nick = safe_get(target_row, 4)
    old_st = safe_get(target_row, 6)

    changes = []
    if new_squad_num:
        new_sq = f"{new_squad_num} состав"
        ws.update_cell(row_idx, 2, new_sq)
        changes.append(f"состав: {old_sq} -> {new_sq}")
    if new_status:
        ws.update_cell(row_idx, 7, new_status)
        changes.append(f"статус: {old_st} -> {new_status}")
    if reason:
        ws.update_cell(row_idx, 15, reason)
    ws.update_cell(row_idx, 16, "ИИ-Агент")

    if not changes:
        return "Не указаны ни new_status, ни new_squad_num — менять нечего."

    log_ws = get_spreadsheet().worksheet("Лог_движений")
    event = new_status if new_status else "Перевод"
    log_ws.append_row([
        today_str(), pid, nick, event, f"{old_sq} / {old_st}", "; ".join(changes), reason, "ИИ-Агент"
    ])
    return f"Обновлено для {nick} (ID: {pid}): {', '.join(changes)}. Записано в Лог_движений."

def tool_change_player_nick(args):
    pid = str(args.get("player_id", "")).strip()
    new_nick = str(args.get("new_nick", "")).strip()
    payment = str(args.get("payment", "Не указано")).strip()

    if not pid or not new_nick:
        return "Ошибка: нужны player_id и new_nick."

    ws = get_players_ws()
    all_rows = ws.get_all_values()
    row_idx = None
    target_row = None
    for i, r in enumerate(all_rows[1:], start=2):
        if safe_get(r, 0) == pid:
            row_idx = i
            target_row = r
            break

    if row_idx is None:
        return f"Игрок с ID '{pid}' не найден."

    old_nick = safe_get(target_row, 4)
    contact = safe_get(target_row, 8)
    ws.update_cell(row_idx, 5, new_nick)
    ws.update_cell(row_idx, 16, "ИИ-Агент")

    hist_ws = get_spreadsheet().worksheet("История_ников")
    hist_ws.append_row([
        today_str(), pid, contact, old_nick, new_nick, payment, "", "ИИ-Агент"
    ])
    return f"Ник игрока ID {pid} изменён: {old_nick} -> {new_nick}. Записано в История_ников."

TOOLS = [
    {
        "name": "get_squad_stats",
        "description": "Сводка по всем 5 составам клана INFERNO: занято/свободно мест из 30, актив, отпуск, неактив.",
        "inputSchema": {"type": "object", "properties": {}, "required": []}
    },
    {
        "name": "find_player",
        "description": "Поиск игрока в База_игроков по игровому ID, нику, имени или Telegram-контакту.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "ID, часть ника, имя или @тег"}},
            "required": ["query"]
        }
    },
    {
        "name": "get_squad_roster",
        "description": "Список действующих бойцов указанного состава (1..5).",
        "inputSchema": {
            "type": "object",
            "properties": {"squad_num": {"type": "integer", "description": "Номер состава от 1 до 5"}},
            "required": ["squad_num"]
        }
    },
    {
        "name": "get_inactive_players",
        "description": "Список игроков со статусами 'Отпуск' и 'Неактив >7д' вместе с примечаниями.",
        "inputSchema": {
            "type": "object",
            "properties": {"squad_num": {"type": "integer", "description": "Опционально: номер состава 1..5"}},
            "required": []
        }
    },
    {
        "name": "get_blacklist",
        "description": "Список игроков в Чёрном списке (статус 'Кик / ЧС') с причинами.",
        "inputSchema": {"type": "object", "properties": {}, "required": []}
    },
    {
        "name": "update_player_status",
        "description": "Меняет статус игрока и/или переводит его в другой состав в База_игроков, логируя в Лог_движений.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "player_id": {"type": "string", "description": "Игровой ID игрока"},
                "new_status": {"type": "string", "description": "Новый статус: Актив, Отпуск, Неактив >7д, Вышел, Кик / ЧС"},
                "new_squad_num": {"type": "integer", "description": "Опционально: новый номер состава (1..5)"},
                "reason": {"type": "string", "description": "Причина / примечание"}
            },
            "required": ["player_id"]
        }
    },
    {
        "name": "change_player_nick",
        "description": "Меняет игровой ник в База_игроков и записывает смену в История_ников.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "player_id": {"type": "string", "description": "Игровой ID игрока"},
                "new_nick": {"type": "string", "description": "Новый игровой ник"},
                "payment": {"type": "string", "description": "Статус оплаты (например: Оплачено / Нет / Долг)"}
            },
            "required": ["player_id", "new_nick"]
        }
    }
]

HANDLERS = {
    "get_squad_stats": tool_get_squad_stats,
    "find_player": tool_find_player,
    "get_squad_roster": tool_get_squad_roster,
    "get_inactive_players": tool_get_inactive_players,
    "get_blacklist": tool_get_blacklist,
    "update_player_status": tool_update_player_status,
    "change_player_nick": tool_change_player_nick,
}

# --- MCP JSON-RPC 2.0 цикл ---

def send_msg(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def handle_request(req):
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "inferno-mcp", "version": "0.2.0"}
            }
        }
    elif method == "notifications/initialized":
        return None
    elif method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    elif method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in HANDLERS:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Неизвестный инструмент: {name}"}], "isError": True}
            }
        try:
            text = HANDLERS[name](args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}]}
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Ошибка выполнения {name}: {e}"}], "isError": True}
            }
    elif req_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}
        }
    return None

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_request(req)
            if resp is not None:
                send_msg(resp)
        except Exception as e:
            sys.stderr.write(f"MCP error: {e}\n")
            sys.stderr.flush()

if __name__ == "__main__":
    main()
