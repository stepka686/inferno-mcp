# INFERNO MCP Server & Gemini Agent

Лёгкий MCP-сервер (JSON-RPC 2.0 через `stdio`) и CLI-агент на чистом Python (без тяжёлых зависимостей и Rust/pydantic-core — идеально для Termux ARM64).

## Возможности
- `get_squad_stats` — сводка по 5 составам (лимит 30).
- `find_player` — поиск игрока по ID, нику, имени или контакту.
- `get_squad_roster` — список действующих бойцов состава.
- `get_inactive_players` — список игроков в отпуске и неактиве >7д с примечаниями.
- `get_blacklist` — выгрузка Чёрного списка.
- `update_player_status` — смена статуса/состава с авто-логированием в `Лог_движений`.
- `change_player_nick` — смена ника с записью в `История_ников`.

## Запуск
1. Положить сервисный ключ Google в `~/creds.json`.
2. Создать `.env` с `GEMINI_API_KEY=...`.
3. `pip install -r requirements.txt`
4. `python3 agent.py`
