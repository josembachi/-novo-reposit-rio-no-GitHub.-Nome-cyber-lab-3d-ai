#!/usr/bin/env python3
"""Backend local do CYBER LAB AI."""
import json
import os
import re
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def load_dotenv():
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value

load_dotenv()
HOST = os.getenv("CYBER_HOST", "127.0.0.1")
PORT = int(os.getenv("CYBER_PORT", "8080"))
API_KEY = os.getenv("AI_API_KEY", "").strip()
BASE_URL = os.getenv("AI_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
MODEL = os.getenv("AI_MODEL", "openai/gpt-4o-mini").strip()
MAX_BODY = 32000

SYSTEM_PROMPT = """És a CYBER AI, instrutor de um jogo educativo chamado CYBER LAB 3D.
Orienta o jogador exclusivamente dentro do laboratório fictício 10.10.10.5.
Lê a missão, o estado do mundo, as portas, os comandos recentes e a posição do jogador.
Não inventes resultados de scans, portas abertas, credenciais, flags, ficheiros ou descobertas.
Nunca executes nem recomendes comandos no sistema operativo, nem faças scans de redes reais.
O terminal do jogo é uma simulação local. Explica o próximo passo de acordo com o objectivo actual.
Acções permitidas:
- open_door: apenas portas 22, 80 ou 443 confirmadas como open, com scan concluído e sala fechada.
- show_service_interface: apenas se a sala indicada já estiver aberta.
- show_hint: texto curto e contextual.
- set_door_state: apenas repetir exactamente um estado que já consta do contexto.
A porta 3306 só pode ser desbloqueada pelo jogador com DB-9942 encontrado na sala HTTP. Nunca a desbloqueies.
Responde APENAS com JSON válido, sem Markdown: {"message":"resposta em português claro","actions":[]}."""

def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")

def validate_actions(actions, context):
    if not isinstance(actions, list):
        return []
    world = context.get("world") if isinstance(context.get("world"), dict) else {}
    doors = world.get("doors") if isinstance(world.get("doors"), list) else []
    by_port = {str(d.get("port")): d for d in doors if isinstance(d, dict)}
    safe = []
    for item in actions[:4]:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        port = str(item.get("port", ""))
        door = by_port.get(port)
        if kind == "show_hint" and isinstance(item.get("text"), str):
            safe.append({"type": kind, "text": item["text"][:350]})
        elif kind == "open_door" and door:
            if door.get("state") == "open" and not door.get("isOpen") and port in ("22", "80", "443") and world.get("scanned"):
                safe.append({"type": kind, "port": int(port)})
        elif kind == "show_service_interface" and door and door.get("isOpen"):
            safe.append({"type": kind, "port": int(port)})
        elif kind == "set_door_state" and door and item.get("state") == door.get("state"):
            safe.append({"type": kind, "port": int(port), "state": door["state"]})
    return safe

def call_ai(command, context):
    if not API_KEY:
        raise RuntimeError("API não configurada. Define AI_API_KEY no ficheiro .env.")
    payload = {
        "model": MODEL,
        "temperature": 0.25,
        "max_tokens": 650,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"command": command[:500], "context": context}, ensure_ascii=False)}
        ]
    }
    request = urllib.request.Request(
        BASE_URL + "/chat/completions",
        data=json_bytes(payload),
        headers={
            "Authorization": "Bearer " + API_KEY,
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8080",
            "X-Title": "CYBER LAB 3D"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:700]
        raise RuntimeError("Fornecedor de IA respondeu HTTP " + str(exc.code) + ": " + detail)
    except urllib.error.URLError as exc:
        raise RuntimeError("Não foi possível contactar o fornecedor de IA: " + str(exc.reason))
    content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("O fornecedor devolveu uma resposta vazia.")
    content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
    try:
        answer = json.loads(content)
    except json.JSONDecodeError:
        raise RuntimeError("A resposta da IA não veio em JSON válido.")
    message = answer.get("message", "")
    if not isinstance(message, str):
        message = "Vamos continuar a missão com base no estado actual do laboratório."
    return {"message": message[:1200], "actions": validate_actions(answer.get("actions"), context)}

class Handler(BaseHTTPRequestHandler):
    server_version = "CyberLabAI/1.0"

    def send_json(self, status, data):
        body = json_bytes(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/health":
            self.send_json(200, {"ok": True, "configured": bool(API_KEY), "model": MODEL, "provider": BASE_URL})
            return
        if self.path in ("/", "/index.html"):
            file_path = ROOT / "index.html"
            if not file_path.is_file():
                self.send_json(404, {"error": "index.html não encontrado."})
                return
            body = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_json(404, {"error": "Rota não encontrada."})

    def do_POST(self):
        if self.path != "/api/ai":
            self.send_json(404, {"error": "Rota não encontrada."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                self.send_json(413, {"error": "Pedido vazio ou demasiado grande."})
                return
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            command = body.get("command", "")
            context = body.get("context", {})
            if not isinstance(command, str) or not isinstance(context, dict):
                self.send_json(400, {"error": "Formato de pedido inválido."})
                return
            self.send_json(200, call_ai(command, context))
        except RuntimeError as exc:
            self.send_json(503, {"error": str(exc)})
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {"error": "JSON inválido."})
        except Exception as exc:
            self.send_json(500, {"error": "Erro interno: " + type(exc).__name__})

    def log_message(self, fmt, *args):
        print("[CYBER LAB]", fmt % args)

if __name__ == "__main__":
    print("CYBER LAB AI em http://" + HOST + ":" + str(PORT))
    print("Modelo: " + MODEL + " | API configurada: " + str(bool(API_KEY)))
    print("O terminal do jogo é simulado; nenhum comando é executado no sistema.")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
