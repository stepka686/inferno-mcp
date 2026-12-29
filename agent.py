#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import time
import requests


def load_env():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_path):
        for line in open(env_path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_env()

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = "gemini-3.5-flash-lite"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
SERVER_PATH = os.path.expanduser("~/inferno-mcp/server.py")

SYSTEM_PROMPT = (
    "Ты — ИИ-ассистент администратора клана INFERNO (игра MadOut2). "
    "У тебя есть доступ к инструментам Google Таблицы клана через MCP. "
    "Отвечай кратко, по делу и на русском. "
    "ВАЖНО: перед вызовом инструментов на запись (add_player, update_player_status, change_player_nick) "
    "всегда сначала покажи пользователю, что именно ты собираешься изменить, и дождись его подтверждения."
)

class MCPClient:
    def __init__(self, server_path):
        self.proc = subprocess.Popen(
            [sys.executable, server_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            bufsize=1
        )
        self.req_id = 0
        self.rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "inferno-agent", "version": "0.1.0"}
        })
        self.notify("notifications/initialized")

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params=None):
        self.req_id += 1
        msg = {"jsonrpc": "2.0", "id": self.req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP-сервер закрыл соединение.")
        return json.loads(line)

    def list_tools(self):
        resp = self.rpc("tools/list")
        return resp.get("result", {}).get("tools", [])

    def call_tool(self, name, args):
        resp = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        content = resp.get("result", {}).get("content", [])
        return "\n".join(c.get("text", "") for c in content if c.get("type") == "text")

    def close(self):
        self.proc.terminate()

def mcp_to_gemini_tools(mcp_tools):
    decls = []
    for t in mcp_tools:
        decl = {"name": t["name"], "description": t.get("description", "")}
        schema = t.get("inputSchema", {})
        if schema.get("properties"):
            decl["parameters"] = schema
        decls.append(decl)
    return [{"functionDeclarations": decls}]

def ask_gemini(contents, gemini_tools):
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "tools": gemini_tools
    }
    for attempt in range(4):
        try:
            r = requests.post(
                URL,
                headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                json=payload,
                timeout=60
            )
        except requests.exceptions.RequestException as e:
            if attempt < 3:
                delay = 3 if attempt == 0 else 6
                print(f"Gemini network error ({e}), повтор {attempt + 1}/3...", flush=True)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Gemini API network error: {e}")
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            delay = 3 if attempt == 0 else 6
            print(f"Gemini {r.status_code}, повтор {attempt + 1}/3...", flush=True)
            time.sleep(delay)
            continue
        if r.status_code != 200:
            raise RuntimeError(f"Gemini API {r.status_code}: {r.text[:300]}")
        return r.json()

def main():
    if not GEMINI_API_KEY:
        print("❌ Задай ключ: export GEMINI_API_KEY='твой_ключ_AQ...'")
        sys.exit(1)

    mcp = MCPClient(SERVER_PATH)
    tools = mcp.list_tools()
    gemini_tools = mcp_to_gemini_tools(tools)
    print(f"🔥 INFERNO Агент запущен! Подключено MCP-инструментов: {len(tools)}")
    print("Пиши запрос (или 'exit' для выхода).\n")

    history = []
    try:
        while True:
            user_text = input("Ты > ").strip()
            if not user_text:
                continue
            if user_text.lower() in {"exit", "quit", "выход"}:
                break

            history.append({"role": "user", "parts": [{"text": user_text}]})

            while True:
                data = ask_gemini(history, gemini_tools)
                cand = data["candidates"][0]["content"]
                history.append(cand)
                parts = cand.get("parts", [])

                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    text = "\n".join(p["text"] for p in parts if "text" in p)
                    print(f"\nАгент > {text}\n")
                    break

                fn_responses = []
                for fc in fn_calls:
                    name = fc["name"]
                    args = fc.get("args", {})
                    print(f"  ⚙️  [MCP] вызываю {name}({args})...")
                    result = mcp.call_tool(name, args)
                    fn_responses.append({
                        "functionResponse": {
                            "name": name,
                            "response": {"result": result}
                        }
                    })
                history.append({"role": "user", "parts": fn_responses})
    finally:
        mcp.close()

if __name__ == "__main__":
    main()
