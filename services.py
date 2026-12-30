import re
import db
from db import (
    ACTIVE_STATUSES,
    ALL_STATUSES,
    VALID_SQUADS,
    SHEET_NICKS,
    SHEET_MOVEMENTS,
    COL_ID,
    COL_SQUAD,
    COL_NICK,
    COL_STATUS,
    COL_CONTACT,
    COL_TG_ID,
    COL_NAME,
    COL_NOTE,
    COL_UPDATED_BY,
    get_players_ws,
    get_worksheet,
    safe_get,
    today_str,
)

def _col_letter(idx: int) -> str:
    return chr(ord("A") + idx)

def normalize_squad(sq_raw) -> str | None:
    s = str(sq_raw or "").strip()
    if s.isdigit() and 1 <= int(s) <= 5:
        return f"{s} состав"
    if s in VALID_SQUADS:
        return s
    return None

def normalize_status(st_raw: str) -> str:
    s = str(st_raw or "").strip()
    if s.lower() in ("кик", "чс", "кик/чс", "кик / чс"):
        return "Кик / ЧС"
    return s

def _find_by_gid(all_rows, gid: str):
    for i, r in enumerate(all_rows[1:], start=2):
        if safe_get(r, COL_ID) == gid:
            return i, r
    return None, None

def _find_by_contact_or_tg(all_rows, q: str):
    q_clean = str(q or "").strip().lstrip("@").lower()
    if not q_clean or q_clean in ("-", "—", "нет", "[уточнить]", "vk", "вк", "max", "макс"):
        return None, None
    for i, r in enumerate(all_rows[1:], start=2):
        c_val = safe_get(r, COL_CONTACT).lstrip("@").lower()
        t_val = safe_get(r, COL_TG_ID).lower()
        if (c_val and c_val == q_clean) or (t_val and t_val == q_clean):
            return i, r
    return None, None

def _count_squad(all_rows, squad: str) -> int:
    return sum(
        1 for r in all_rows[1:]
        if safe_get(r, COL_SQUAD) == squad and safe_get(r, COL_STATUS) in ACTIVE_STATUSES
    )

def _is_blacklisted(row) -> bool:
    return safe_get(row, COL_SQUAD) == "Чёрный список" or "чс" in safe_get(row, COL_STATUS).lower()


def add_player(player_id, squad_raw, nick, contact="—", name="[УТОЧНИТЬ]", city="[УТОЧНИТЬ]", role="Боец", note="", updated_by="Бот"):
    pid = str(player_id or "").strip()
    nick = str(nick or "").strip()
    squad = normalize_squad(squad_raw)
    contact = str(contact or "—").strip() or "—"
    name = str(name or "[УТОЧНИТЬ]").strip() or "[УТОЧНИТЬ]"
    city = str(city or "[УТОЧНИТЬ]").strip() or "[УТОЧНИТЬ]"
    role = str(role or "Боец").strip() or "Боец"
    note = str(note or "").strip()

    if not pid or not nick:
        return False, "Ошибка: обязательны player_id и nick."
    if not squad:
        return False, f"Ошибка: некорректный состав '{squad_raw}'. Допустимы 1..5."

    ws = get_players_ws()
    all_rows = ws.get_all_values()

    # Проверка дубля и ЧС по ID
    ex_idx, ex_row = _find_by_gid(all_rows, pid)
    if ex_idx:
        if _is_blacklisted(ex_row):
            return False, (
                f"⛔️ СТОП! Игрок {pid} ({safe_get(ex_row, COL_NICK)}) в ЧЁРНОМ СПИСКЕ (стр. {ex_idx})! "
                f"Причина: {safe_get(ex_row, COL_NOTE) or 'не указана'}"
            )
        return False, (
            f"⚠️ Игрок с ID {pid} ({safe_get(ex_row, COL_NICK)}) уже есть в строке {ex_idx} "
            f"({safe_get(ex_row, COL_SQUAD)}, {safe_get(ex_row, COL_STATUS)})."
        )

    # Проверка ЧС по контакту / TG
    c_idx, c_row = _find_by_contact_or_tg(all_rows, contact)
    if c_idx and _is_blacklisted(c_row):
        return False, (
            f"⛔️ СТОП! Контакт {contact} в ЧЁРНОМ СПИСКЕ (старый ID: {safe_get(c_row, COL_ID)}, "
            f"ник: {safe_get(c_row, COL_NICK)}, стр. {c_idx})! Причина: {safe_get(c_row, COL_NOTE) or 'не указана'}"
        )

    # Проверка лимита 30
    cnt = _count_squad(all_rows, squad)
    if cnt >= 30:
        return False, f"⛔️ В {squad} уже {cnt}/30 человек — свободных мест нет."

    if contact.upper() in ("VK", "ВК"):
        comm, tg_id = "VK", "—"
    elif contact.upper() in ("MAX", "МАКС"):
        comm, tg_id = "MAX", "—"
    elif contact.startswith("@"):
        comm, tg_id = "Telegram", "[УТОЧНИТЬ]"
    else:
        comm, tg_id = "Нет", "—"
        if contact in ("—", "-", "Нет", ""):
            contact = "—"

    dt = today_str()
    new_row = [
        pid, squad, "Основа", "", nick, role, "Актив",
        comm, contact, tg_id, name, city, "", dt, note, updated_by
    ]
    res = ws.append_row(new_row, value_input_option="RAW")
    try:
        rng = res.get("updates", {}).get("updatedRange", "")
        m = re.search(r"(\d+)$", rng)
        if m:
            r_idx = int(m.group(1))
            if r_idx > 2:
                ws.copy_range(f"A{r_idx-1}:P{r_idx-1}", f"A{r_idx}:P{r_idx}", paste_type="PASTE_FORMAT")
    except Exception:
        pass

    log_ws = get_worksheet(SHEET_MOVEMENTS)
    log_ws.append_row(
        [dt, pid, nick, contact, "Вступление", "—", squad, note or f"Добавлен ({updated_by}: {name}, {city})"],
        value_input_option="RAW"
    )
    return True, f"✅ Добавлен: {nick} (ID: {pid}) → {squad} ({cnt + 1}/30). Записано в {SHEET_MOVEMENTS}."


def update_player_status(player_id, new_status="", new_squad_raw=None, reason="", updated_by="Бот"):
    pid = str(player_id or "").strip()
    new_status = normalize_status(new_status) if new_status else ""
    new_squad = normalize_squad(new_squad_raw) if new_squad_raw not in (None, "") else None
    reason = str(reason or "").strip()

    if not pid:
        return False, "Ошибка: не указан player_id."
    if new_squad_raw not in (None, "") and not new_squad:
        return False, f"Ошибка: некорректный состав '{new_squad_raw}'. Допустимы 1..5."
    if new_status and new_status not in ALL_STATUSES:
        return False, f"Ошибка: недопустимый статус '{new_status}'. Разрешены: {', '.join(sorted(ALL_STATUSES))}"
    if new_status == "Отпуск" and not reason:
        return False, "Ошибка: для статуса 'Отпуск' обязательно укажи причину с датой возврата (например: до 15.01)."
    if not new_status and not new_squad:
        return False, "Ошибка: не указаны ни статус, ни новый состав."

    ws = get_players_ws()
    all_rows = ws.get_all_values()
    row_idx, row = _find_by_gid(all_rows, pid)
    if not row_idx:
        return False, f"❌ Игрок с ID '{pid}' не найден в базе."

    old_sq = safe_get(row, COL_SQUAD) or "—"
    nick = safe_get(row, COL_NICK) or "[УТОЧНИТЬ]"
    old_st = safe_get(row, COL_STATUS) or "—"
    contact = safe_get(row, COL_CONTACT) or "—"

    if _is_blacklisted(row) and (new_squad or (new_status and new_status != "Кик / ЧС")):
        return False, (
            f"⛔️ Игрок {nick} (ID: {pid}) находится в ЧЁРНОМ СПИСКЕ! "
            f"Причина: {safe_get(row, COL_NOTE) or 'не указана'}. Вывод из ЧС только вручную в таблице."
        )

    # Проверка лимита 30 при переводе или возврате в актив
    target_sq = new_squad or old_sq
    target_st = new_status or old_st
    was_counting = (old_sq in VALID_SQUADS and old_st in ACTIVE_STATUSES)
    will_count = (target_sq in VALID_SQUADS and target_st in ACTIVE_STATUSES)
    if will_count and (not was_counting or target_sq != old_sq):
        cnt = _count_squad(all_rows, target_sq)
        if cnt >= 30:
            return False, f"⛔️ В {target_sq} уже {cnt}/30 человек — перевести/активировать нельзя."

    dt = today_str()
    updates = []
    changes = []

    if new_squad and new_squad != old_sq:
        updates.append({"range": f"{_col_letter(COL_SQUAD)}{row_idx}", "values": [[new_squad]]})
        changes.append(f"состав: {old_sq} → {new_squad}")
    if new_status and new_status != old_st:
        updates.append({"range": f"{_col_letter(COL_STATUS)}{row_idx}", "values": [[new_status]]})
        changes.append(f"статус: {old_st} → {new_status}")

    if not changes:
        return False, f"⚠️ У {nick} ({pid}) уже стоит такой же состав/статус."

    if reason:
        old_note = safe_get(row, COL_NOTE)
        note_val = f"{reason} ({dt[:5]})" + (f" | {old_note}" if old_note else "")
        updates.append({"range": f"{_col_letter(COL_NOTE)}{row_idx}", "values": [[note_val]]})

    updates.append({"range": f"{_col_letter(COL_UPDATED_BY)}{row_idx}", "values": [[updated_by]]})
    ws.batch_update(updates, value_input_option="RAW")

    event = new_status if new_status else "Перевод"
    log_ws = get_worksheet(SHEET_MOVEMENTS)
    log_ws.append_row(
        [dt, pid, nick, contact, event, f"{old_sq} / {old_st}", "; ".join(changes), reason or updated_by],
        value_input_option="RAW"
    )
    return True, f"✅ Обновлено для {nick} (ID: {pid}): {', '.join(changes)}. Записано в {SHEET_MOVEMENTS}."


def change_player_nick(player_id, new_nick, payment="Не оплачено", updated_by="Бот"):
    pid = str(player_id or "").strip()
    new_nick = str(new_nick or "").strip()
    payment = str(payment or "Не оплачено").strip()

    if not pid or not new_nick:
        return False, "Ошибка: нужны player_id и new_nick."

    ws = get_players_ws()
    all_rows = ws.get_all_values()
    row_idx, row = _find_by_gid(all_rows, pid)
    if not row_idx:
        return False, f"❌ Игрок с ID '{pid}' не найден."

    old_nick = safe_get(row, COL_NICK)
    contact = safe_get(row, COL_CONTACT)

    ws.batch_update([
        {"range": f"{_col_letter(COL_NICK)}{row_idx}", "values": [[new_nick]]},
        {"range": f"{_col_letter(COL_UPDATED_BY)}{row_idx}", "values": [[updated_by]]},
    ], value_input_option="RAW")

    hist_ws = get_worksheet(SHEET_NICKS)
    hist_ws.append_row(
        [today_str(), pid, contact, old_nick, new_nick, payment, "", updated_by],
        value_input_option="RAW"
    )
    return True, f"✅ Ник игрока ID {pid} изменён: {old_nick} → {new_nick} ({payment}). Записано в {SHEET_NICKS}."

def check_blacklist(query):
    q = str(query or "").strip()
    if not q:
        return False, "Укажи ID или контакт для проверки."
    ws = get_players_ws()
    all_rows = ws.get_all_values()
    idx, row = _find_by_gid(all_rows, q)
    if not idx:
        idx, row = _find_by_contact_or_tg(all_rows, q)
    if not idx:
        return True, f"✅ {q} в ЧС не числится (в базе его нет)."
    if _is_blacklisted(row):
        return True, (
            f"⛔️ В ЧЁРНОМ СПИСКЕ!\n"
            f"ID: {safe_get(row, COL_ID)} | Ник: {safe_get(row, COL_NICK)}\n"
            f"Контакт: {safe_get(row, COL_CONTACT)} | Имя: {safe_get(row, COL_NAME)}\n"
            f"Причина: {safe_get(row, COL_NOTE) or 'не указана'}"
        )
    return True, (
        f"✅ В ЧС не числится, но есть в базе (строка {idx}):\n"
        f"Ник: {safe_get(row, COL_NICK)} | {safe_get(row, COL_SQUAD)} | Статус: {safe_get(row, COL_STATUS)}\n"
        f"Примечание: {safe_get(row, COL_NOTE) or '—'}"
    )


def add_to_blacklist(player_id, reason, updated_by="Бот"):
    pid = str(player_id or "").strip()
    reason = str(reason or "").strip()
    if not pid or not reason:
        return False, "Ошибка: нужны ID и причина внесения в ЧС."

    ws = get_players_ws()
    all_rows = ws.get_all_values()
    idx, row = _find_by_gid(all_rows, pid)
    dt = today_str()
    log_ws = get_worksheet(SHEET_MOVEMENTS)

    if idx:
        old_sq = safe_get(row, COL_SQUAD) or "—"
        nick = safe_get(row, COL_NICK) or "[УТОЧНИТЬ]"
        contact = safe_get(row, COL_CONTACT) or "—"
        old_note = safe_get(row, COL_NOTE)
        note = f"ЧС ({dt}): {reason}" + (f" | Было: {old_note}" if old_note else "")
        ws.batch_update([
            {"range": f"{_col_letter(COL_SQUAD)}{idx}", "values": [["Чёрный список"]]},
            {"range": f"{_col_letter(COL_STATUS)}{idx}", "values": [["Кик / ЧС"]]},
            {"range": f"{_col_letter(COL_NOTE)}{idx}", "values": [[note]]},
            {"range": f"{_col_letter(COL_UPDATED_BY)}{idx}", "values": [[updated_by]]},
        ], value_input_option="RAW")
        log_ws.append_row([dt, pid, nick, contact, "ЧС", old_sq, "Чёрный список", reason], value_input_option="RAW")
        return True, f"⛔️ {nick} (ID: {pid}) убран из {old_sq} и внесён в Чёрный список.\nПричина: {reason}"

    new_row = [
        pid, "Чёрный список", "Основа", "", "[УТОЧНИТЬ]", "Боец", "Кик / ЧС",
        "Нет", "—", "—", "[УТОЧНИТЬ]", "[УТОЧНИТЬ]", "", dt, f"ЧС ({dt}): {reason}", updated_by
    ]
    ws.append_row(new_row, value_input_option="RAW")
    log_ws.append_row([dt, pid, "[УТОЧНИТЬ]", "—", "ЧС", "—", "Чёрный список", reason], value_input_option="RAW")
    return True, f"⛔️ Новый ID {pid} внесён в Чёрный список.\nПричина: {reason}"

