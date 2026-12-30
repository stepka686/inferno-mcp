import os
from datetime import datetime
import gspread

CREDS_PATH = os.path.expanduser("~/creds.json")
SPREADSHEET_NAME = "INFERNO_Clan_Database_Master"

SHEET_PLAYERS = "База_игроков"
SHEET_NICKS = "История_ников"
SHEET_MOVEMENTS = "Лог_движений"

ACTIVE_STATUSES = {"Актив", "Отпуск", "Неактив >7д"}
ARCHIVE_STATUSES = {"Вышел", "Кик / ЧС"}
ALL_STATUSES = ACTIVE_STATUSES | ARCHIVE_STATUSES
ROLES = {"Боец", "Офицер", "Капитан", "Лидер"}
VALID_SQUADS = {f"{i} состав" for i in range(1, 6)}

COL_ID = 0
COL_SQUAD = 1
COL_TYPE = 2
COL_BASE_ID = 3
COL_NICK = 4
COL_ROLE = 5
COL_STATUS = 6
COL_PLATFORM = 7
COL_CONTACT = 8
COL_TG_ID = 9
COL_NAME = 10
COL_CITY = 11
COL_DATE = 13
COL_NOTE = 14
COL_UPDATED_BY = 15

_sh_cache = None

def get_spreadsheet():
    global _sh_cache
    if _sh_cache is None:
        gc = gspread.service_account(filename=CREDS_PATH)
        _sh_cache = gc.open(SPREADSHEET_NAME)
    return _sh_cache

def get_worksheet(name):
    return get_spreadsheet().worksheet(name)

def get_players_ws():
    return get_worksheet(SHEET_PLAYERS)

def get_players_rows():
    rows = get_players_ws().get_all_values()
    return rows[1:] if len(rows) > 1 else []

def safe_get(row, idx):
    return row[idx].strip() if idx < len(row) else ""

def today_str():
    return datetime.now().strftime("%d.%m.%Y")
