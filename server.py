#!/usr/bin/env python3
import sys
import json
import os
import glob
import subprocess
from datetime import datetime

from db import (
    ACTIVE_STATUSES,
    ALL_STATUSES,
    COL_ID,
    COL_SQUAD,
    COL_TYPE,
    COL_BASE_ID,
    COL_NICK,
    COL_ROLE,
    COL_STATUS,
    COL_PLATFORM,
    COL_CONTACT,
    COL_NAME,
    COL_CITY,
    COL_DATE,
    COL_NOTE,
    COL_UPDATED_BY,
    SHEET_PLAYERS,
    SHEET_NICKS,
    SHEET_MOVEMENTS,
    get_spreadsheet,
    get_worksheet,
    get_players_ws,
    get_players_rows,
    safe_get,
    today_str,
)

DOWNLOADS_DIR = os.path.expanduser("~/storage/downloads")

# --- Инструменты на чтение ---

def tool_get_squad_stats(_args):
    rows = get_players_rows()
    stats = {f"{i} состав": {"total": 0, "Актив": 0, "Отпуск": 0, "Неактив >7д": 0} for i in range(1, 6)}
    for r in rows:
        sq = safe_get(r, COL_SQUAD)
        st = safe_get(r, COL_STATUS)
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
        pid = safe_get(r, COL_ID)
        sq = safe_get(r, COL_SQUAD)
        nick = safe_get(r, COL_NICK)
        role = safe_get(r, COL_ROLE)
        status = safe_get(r, COL_STATUS)
        contact = safe_get(r, COL_CONTACT)
        name = safe_get(r, COL_NAME)
        note = safe_get(r, COL_NOTE)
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
        if safe_get(r, COL_SQUAD) == target and safe_get(r, COL_STATUS) in ACTIVE_STATUSES:
            members.append(
                f"- {safe_get(r, COL_NICK)} (ID: {safe_get(r, COL_ID)}) | {safe_get(r, COL_ROLE)} | {safe_get(r, COL_STATUS)} | {safe_get(r, COL_CONTACT)}"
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
        sq = safe_get(r, COL_SQUAD)
        st = safe_get(r, COL_STATUS)
        if st in {"Отпуск", "Неактив >7д"} and (target is None or sq == target):
            note = safe_get(r, COL_NOTE) or "без примечания"
            res.append(f"- [{sq}] {safe_get(r, COL_NICK)} (ID: {safe_get(r, COL_ID)}) | {st} | Прим: {note}")
    if not res:
        return "В отпуске и неактиве никого нет."
    return f"Отпуск / Неактив >7д ({len(res)}):\n" + "\n".join(res)

def tool_get_blacklist(_args):
    rows = get_players_rows()
    res = []
    for r in rows:
        if safe_get(r, COL_STATUS) == "Кик / ЧС":
            note = safe_get(r, COL_NOTE) or "причина не указана"
            res.append(f"- {safe_get(r, COL_NICK)} (ID: {safe_get(r, COL_ID)}) | Контакт: {safe_get(r, COL_CONTACT)} | Причина: {note}")
    if not res:
        return "Чёрный список пуст."
    return f"Чёрный список ({len(res)}):\n" + "\n".join(res[:30])

def tool_get_recent_logs(args):
    log_type = str(args.get("log_type", "movements")).strip().lower()
    limit = int(args.get("limit", 15))
    limit = max(1, min(limit, 50))
    sheet_name = SHEET_NICKS if log_type in {"nicks", "nick", "история_ников"} else SHEET_MOVEMENTS
    rows = get_worksheet(sheet_name).get_all_values()
    if len(rows) <= 1:
        return f"Лист '{sheet_name}' пуст."
    recent = rows[-limit:]
    lines = [f"Последние {len(recent)} записей из '{sheet_name}':"]
    for r in recent:
        lines.append(" | ".join(c.strip() for c in r if c.strip()))
    return "\n".join(lines)

def tool_audit_data_quality(_args):
    rows = get_players_ws().get_all_values()
    if len(rows) <= 1:
        return "База игроков пуста."
    
    data_rows = rows[1:]
    issues = []

    # 1. Дубли Игровой_ID, игнорируя пустые и "[УТОЧНИТЬ]".
    id_to_rows = {}
    for idx, r in enumerate(data_rows, start=2):
        pid = safe_get(r, COL_ID)
        if not pid or pid.upper() == "[УТОЧНИТЬ]":
            continue
        id_to_rows.setdefault(pid, []).append((idx, safe_get(r, COL_NICK)))
    
    dupes_found = []
    for pid, entries in id_to_rows.items():
        if len(entries) > 1:
            nick_list = ", ".join(f"{nick} (стр. {row_idx})" for row_idx, nick in entries)
            dupes_found.append(f"- ID {pid}: встречен {len(entries)} раз ({nick_list})")
    
    if dupes_found:
        issues.append("1. Дубли Игровой_ID:\n" + "\n".join(dupes_found))
    else:
        issues.append("1. Дубли Игровой_ID: не обнаружены.")

    # 2. Перелимит >30 человек в любом из 5 составов (считай только статусы: Актив, Отпуск, Неактив >7д).
    squad_counts = {f"{i} состав": 0 for i in range(1, 6)}
    for r in data_rows:
        sq = safe_get(r, COL_SQUAD)
        st = safe_get(r, COL_STATUS)
        if sq in squad_counts and st in ACTIVE_STATUSES:
            squad_counts[sq] += 1
    
    overlimit_found = []
    for sq, cnt in squad_counts.items():
        if cnt > 30:
            overlimit_found.append(f"- {sq}: {cnt}/30 человек")
    
    if overlimit_found:
        issues.append("2. Перелимит в составах (>30):\n" + "\n".join(overlimit_found))
    else:
        issues.append("2. Перелимит в составах: отсутствует.")

    # 3. Активные игроки, у которых осталось "[УТОЧНИТЬ]" в Игровой_ID, Имя или Город.
    unresolved_found = []
    for idx, r in enumerate(data_rows, start=2):
        st = safe_get(r, COL_STATUS)
        if st in ACTIVE_STATUSES:
            pid = safe_get(r, COL_ID)
            name = safe_get(r, COL_NAME)
            city = safe_get(r, COL_CITY)
            nick = safe_get(r, COL_NICK)
            sq = safe_get(r, COL_SQUAD)
            fields_with_placeholder = []
            if pid.upper() == "[УТОЧНИТЬ]":
                fields_with_placeholder.append("Игровой_ID")
            if name.upper() == "[УТОЧНИТЬ]":
                fields_with_placeholder.append("Имя")
            if city.upper() == "[УТОЧНИТЬ]":
                fields_with_placeholder.append("Город")
            if fields_with_placeholder:
                unresolved_found.append(f"- [{sq}] {nick} (ID: {pid or 'пусто'}, стр. {idx}): уточнить {', '.join(fields_with_placeholder)}")

    if unresolved_found:
        issues.append("3. Активные игроки с незаполненными '[УТОЧНИТЬ]':\n" + "\n".join(unresolved_found))
    else:
        issues.append("3. Активные игроки с '[УТОЧНИТЬ]': не обнаружены.")

    # 4. «Висящие» твинки, у которых Основа_ID отсутствует в базе или основа уже в статусе "Вышел" / "Кик / ЧС".
    pid_to_player = {}
    for r in data_rows:
        pid = safe_get(r, COL_ID)
        if pid and pid.upper() != "[УТОЧНИТЬ]":
            pid_to_player[pid] = r

    hanging_twinks = []
    for idx, r in enumerate(data_rows, start=2):
        rtype = safe_get(r, COL_TYPE)
        st = safe_get(r, COL_STATUS)
        if rtype.lower() == "твинк" and st in ACTIVE_STATUSES:
            base_id = safe_get(r, COL_BASE_ID)
            nick = safe_get(r, COL_NICK)
            sq = safe_get(r, COL_SQUAD)
            reason_str = ""
            if not base_id or base_id.upper() == "[УТОЧНИТЬ]":
                reason_str = "Основа_ID не указан"
            elif base_id not in pid_to_player:
                reason_str = f"Основа_ID ({base_id}) отсутствует в базе"
            else:
                base_row = pid_to_player[base_id]
                base_status = safe_get(base_row, COL_STATUS)
                if base_status in {"Вышел", "Кик / ЧС"}:
                    reason_str = f"Основа ({safe_get(base_row, COL_NICK)}, ID: {base_id}) в статусе '{base_status}'"
            
            if reason_str:
                hanging_twinks.append(f"- [{sq}] Твинк {nick} (ID: {safe_get(r, COL_ID)}, стр. {idx}): {reason_str}")

    if hanging_twinks:
        issues.append("4. Висящие твинки:\n" + "\n".join(hanging_twinks))
    else:
        issues.append("4. Висящие твинки: не обнаружены.")

    return "Отчёт проверки качества данных Базы игроков:\n\n" + "\n\n".join(issues)

# --- Работа с дампами чатов (dump / dchat) ---


def tool_make_chat_dump(args):
    days = int(args.get("days", 1))
    days = max(1, min(days, 14))
    filter_text = str(args.get("filter_text", "")).strip()
    cmd = [sys.executable, os.path.expanduser("~/dump_smart.py"), str(days)]
    if filter_text:
        cmd.append(filter_text)
    try:
        res = subprocess.run(
            cmd,
            cwd=os.path.expanduser("~"),
            capture_output=True,
            text=True,
            timeout=90
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode != 0:
            return f"Ошибка dump_smart.py (код {res.returncode}): {err or out}"
        return f"Дамп за {days} дн. готов (файл dump_{days}d.txt в Загрузках). Вывод:\n{out[-500:]}"
    except subprocess.TimeoutExpired:
        return "Таймаут: dump_smart.py работал дольше 90 секунд."

def tool_list_chat_dumps(_args):
    if not os.path.isdir(DOWNLOADS_DIR):
        return f"Папка {DOWNLOADS_DIR} не найдена."
    files = glob.glob(os.path.join(DOWNLOADS_DIR, "*.txt"))
    files = [f for f in files if os.path.getsize(f) > 0]
    files.sort(key=lambda f: os.path.getmtime(f), reverse=True)
    if not files:
        return "Непустых .txt дампов в Загрузках не найдено."
    lines = ["Доступные дампы чатов в ~/storage/downloads:"]
    for f in files[:15]:
        name = os.path.basename(f)
        kb = round(os.path.getsize(f) / 1024, 1)
        dt = datetime.fromtimestamp(os.path.getmtime(f)).strftime("%d.%m %H:%M")
        lines.append(f"- {name} ({kb} KB, обновлён {dt})")
    return "\n".join(lines)

def tool_read_chat_dump(args):
    filename = str(args.get("filename", "")).strip()
    keyword = str(args.get("keyword", "")).strip().lower()
    tail_lines = int(args.get("tail_lines", 120))
    tail_lines = max(10, min(tail_lines, 400))

    if filename:
        path = os.path.join(DOWNLOADS_DIR, os.path.basename(filename))
    else:
        candidates = glob.glob(os.path.join(DOWNLOADS_DIR, "dump_*.txt"))
        if not candidates:
            candidates = glob.glob(os.path.join(DOWNLOADS_DIR, "*.txt"))
        candidates = [f for f in candidates if os.path.getsize(f) > 0]
        if not candidates:
            return "Дампы чата в Загрузках не найдены."
        candidates.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        path = candidates[0]

    if not os.path.isfile(path):
        return f"Файл '{os.path.basename(path)}' не найден в Загрузках."

    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [line.rstrip("\n") for line in f if line.strip()]

    fname = os.path.basename(path)
    if keyword:
        matched = [l for l in lines if keyword in l.lower()]
        if not matched:
            return f"В файле {fname} по слову '{keyword}' ничего не найдено."
        chunk = matched[-tail_lines:]
        return f"Совпадения по '{keyword}' в {fname} (показано {len(chunk)} из {len(matched)}):\n" + "\n".join(chunk)

    chunk = lines[-tail_lines:]
    return f"Последние {len(chunk)} строк из {fname} (всего {len(lines)}):\n" + "\n".join(chunk)

# --- Инструменты на запись (с авто-логированием) ---

def tool_add_player(args):
    pid = str(args.get("player_id", "")).strip()
    sq_num = args.get("squad_num")
    nick = str(args.get("nick", "")).strip()
    contact = str(args.get("contact", "—")).strip() or "—"
    name = str(args.get("name", "[УТОЧНИТЬ]")).strip() or "[УТОЧНИТЬ]"
    city = str(args.get("city", "[УТОЧНИТЬ]")).strip() or "[УТОЧНИТЬ]"
    role = str(args.get("role", "Боец")).strip() or "Боец"
    note = str(args.get("note", "")).strip()

    if not pid or not sq_num or not nick:
        return "Ошибка: обязательны player_id, squad_num (1..5) и nick."

    ws = get_players_ws()
    all_rows = ws.get_all_values()[1:]
    for r in all_rows:
        r_id = safe_get(r, COL_ID)
        r_st = safe_get(r, COL_STATUS)
        r_nick = safe_get(r, COL_NICK)
        if r_id == pid:
            if r_st == "Кик / ЧС":
                return f"СТОП! Игрок ID {pid} ({r_nick}) находится в ЧЁРНОМ СПИСКЕ! Причина: {safe_get(r, COL_NOTE)}"
            if r_st in ACTIVE_STATUSES:
                return f"Дубликат! Игрок ID {pid} ({r_nick}) уже числится в '{safe_get(r, COL_SQUAD)}' со статусом '{r_st}'."

    sq = f"{sq_num} состав"
    new_row = [
        pid, sq, "Основа", "", nick, role, "Актив",
        "Telegram", contact, "", name, city, "", today_str(), note, "ИИ-Агент"
    ]
    ws.append_row(new_row)

    log_ws = get_worksheet(SHEET_MOVEMENTS)
    log_ws.append_row([today_str(), pid, nick, contact, "Вступление", "-", sq, note or "Добавлен через ИИ-Агента"])
    return f"Боец {nick} (ID: {pid}) добавлен в {sq}. Записано в Лог_движений."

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
        if safe_get(r, COL_ID) == pid:
            row_idx = i
            target_row = r
            break

    if row_idx is None:
        return f"Игрок с ID '{pid}' не найден в База_игроков."

    old_sq = safe_get(target_row, COL_SQUAD)
    nick = safe_get(target_row, COL_NICK)
    old_st = safe_get(target_row, COL_STATUS)

    changes = []
    if new_squad_num:
        new_sq = f"{new_squad_num} состав"
        ws.update_cell(row_idx, COL_SQUAD + 1, new_sq)
        changes.append(f"состав: {old_sq} -> {new_sq}")
    if new_status:
        ws.update_cell(row_idx, COL_STATUS + 1, new_status)
        changes.append(f"статус: {old_st} -> {new_status}")
    if reason:
        ws.update_cell(row_idx, COL_NOTE + 1, reason)
    ws.update_cell(row_idx, COL_UPDATED_BY + 1, "ИИ-Агент")

    if not changes:
        return "Не указаны ни new_status, ни new_squad_num — менять нечего."

    log_ws = get_worksheet(SHEET_MOVEMENTS)
    event = new_status if new_status else "Перевод"
    contact = ws.cell(row_idx, COL_CONTACT + 1).value or ""
    log_ws.append_row([
        today_str(), pid, nick, contact, event, f"{old_sq} / {old_st}", "; ".join(changes), reason or "ИИ-Агент"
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
        if safe_get(r, COL_ID) == pid:
            row_idx = i
            target_row = r
            break

    if row_idx is None:
        return f"Игрок с ID '{pid}' не найден."

    old_nick = safe_get(target_row, COL_NICK)
    contact = safe_get(target_row, COL_CONTACT)
    ws.update_cell(row_idx, COL_NICK + 1, new_nick)
    ws.update_cell(row_idx, COL_UPDATED_BY + 1, "ИИ-Агент")

    hist_ws = get_worksheet(SHEET_NICKS)
    hist_ws.append_row([
        today_str(), pid, contact, old_nick, new_nick, payment, "", "ИИ-Агент"
    ])
    return f"Ник игрока ID {pid} изменён: {old_nick} -> {new_nick}. Записано в История_ников."

def tool_generate_roster_images(args):
    sq_num = args.get("squad_num")
    targets = [str(sq_num)] if str(sq_num) in {"1", "2", "3", "4", "5"} else ["1", "2", "3", "4", "5"]
    script_path = os.path.expanduser("~/make_roster_img.py")
    try:
        res = subprocess.run(
            [sys.executable, script_path],
            cwd=os.path.expanduser("~"),
            capture_output=True,
            text=True,
            timeout=60
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "Неизвестная ошибка")[-400:]
            return f"Ошибка make_roster_img.py: {err}"
    except subprocess.TimeoutExpired:
        return "Таймаут: генерация карточек шла дольше 60 секунд."

    base_dir = os.path.expanduser("~/storage/pictures/INFERNO")
    if not os.path.isdir(base_dir):
        base_dir = os.path.expanduser("~/storage/downloads")
    if not os.path.isdir(base_dir):
        base_dir = os.path.expanduser("~")

    paths = [os.path.join(base_dir, f"INFERNO_{n}.png") for n in targets]
    existing = [p for p in paths if os.path.isfile(p)]
    if not existing:
        return "Скрипт отработал, но PNG-файлы не найдены."
    return "Карточки готовы:\n" + "\n".join(existing)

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
        "name": "get_recent_logs",
        "description": "Читает последние записи из Лог_движений (movements) или История_ников (nicks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "log_type": {"type": "string", "description": "'movements' (Лог_движений) или 'nicks' (История_ников)"},
                "limit": {"type": "integer", "description": "Сколько последних записей вернуть (по умолчанию 15)"}
            },
            "required": []
        }
    },
    {
        "name": "make_chat_dump",
        "description": "Запускает скрипт ~/dump_smart.py и делает свежий дамп основного чата клана за указанное число дней (1..14) в Загрузки. После этого можно сразу вызвать read_chat_dump.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "За сколько дней сделать дамп (по умолчанию 1)"},
                "filter_text": {"type": "string", "description": "Опционально: фильтр по слову/имени"}
            },
            "required": []
        }
    },
    {
        "name": "list_chat_dumps",
        "description": "Показывает список доступных .txt дампов чатов (dump_1d.txt, dump_2d.txt, other_chat.txt и др.) в Загрузках.",
        "inputSchema": {"type": "object", "properties": {}, "required": []}
    },
    {
        "name": "read_chat_dump",
        "description": "Читает дамп чата из Загрузок (по умолчанию самый свежий dump_*.txt). Поддерживает поиск по ключевому слову.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Имя файла (например dump_1d.txt или other_chat.txt). Если не указано — берёт свежий dump_*.txt"},
                "keyword": {"type": "string", "description": "Опционально: поиск строк по слову (например 'отпуск', 'ник', 'вышел')"},
                "tail_lines": {"type": "integer", "description": "Сколько последних строк вернуть (по умолчанию 120)"}
            },
            "required": []
        }
    },
    {
        "name": "add_player",
        "description": "Добавляет нового бойца в База_игроков (с проверкой на дубли и ЧС) и логирует в Лог_движений.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "player_id": {"type": "string", "description": "Игровой ID"},
                "squad_num": {"type": "integer", "description": "Номер состава (1..5)"},
                "nick": {"type": "string", "description": "Игровой ник"},
                "contact": {"type": "string", "description": "Telegram @тег или контакт"},
                "name": {"type": "string", "description": "Реальное имя"},
                "city": {"type": "string", "description": "Город"},
                "role": {"type": "string", "description": "Роль (по умолчанию Боец)"},
                "note": {"type": "string", "description": "Примечание"}
            },
            "required": ["player_id", "squad_num", "nick"]
        }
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
    },
    {
        "name": "audit_data_quality",
        "description": "Проверка качества данных в База_игроков: дубли ID, перелимит в составах (>30), незаполненные '[УТОЧНИТЬ]' у активных игроков, висящие твинки.",
        "inputSchema": {"type": "object", "properties": {}, "required": []}
    },
    {
        "name": "generate_roster_images",
        "description": "Генерирует свежие PNG-карточки составов INFERNO (один конкретный 1..5 или все 5 сразу) и возвращает пути к файлам.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "squad_num": {"type": "integer", "description": "Опционально: номер состава 1..5. Если не указан — все 5."}
            },
            "required": []
        }
    }
]

HANDLERS = {
    "get_squad_stats": tool_get_squad_stats,
    "find_player": tool_find_player,
    "get_squad_roster": tool_get_squad_roster,
    "get_inactive_players": tool_get_inactive_players,
    "get_blacklist": tool_get_blacklist,
    "get_recent_logs": tool_get_recent_logs,
    "make_chat_dump": tool_make_chat_dump,
    "list_chat_dumps": tool_list_chat_dumps,
    "read_chat_dump": tool_read_chat_dump,
    "add_player": tool_add_player,
    "update_player_status": tool_update_player_status,
    "change_player_nick": tool_change_player_nick,
    "audit_data_quality": tool_audit_data_quality,
    "generate_roster_images": tool_generate_roster_images,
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
                "serverInfo": {"name": "inferno-mcp", "version": "0.3.0"}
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
