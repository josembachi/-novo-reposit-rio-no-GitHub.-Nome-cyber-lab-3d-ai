#!/usr/bin/env python3
"""Backend local do CYBER LAB AI."""
import json
import os
import re
import time
import threading
import uuid
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from world_engine import WorldStore, default_world, validate_world, ensure_linux_filesystem, DEFAULT_WORLD_ID
from terminal_engine import apply_operations
from virtual_shell import execute_virtual_command, INSTALLED_COMMANDS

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
WORLD_STORE = WorldStore(ROOT / "data" / "cyberlab.db")
WORLD_EXECUTION_LOCKS = {}
WORLD_EXECUTION_LOCKS_GUARD = threading.Lock()

def world_execution_lock(world_id):
    """Serializa comandos do mesmo mundo para evitar corridas entre pedidos."""
    with WORLD_EXECUTION_LOCKS_GUARD:
        return WORLD_EXECUTION_LOCKS.setdefault(str(world_id), threading.RLock())

WORLD_BUILDER_PROMPT = """És o AI World Builder do CYBER LAB 3D, um simulador educativo de cibersegurança.
Cria um mundo virtual ORIGINAL, internamente coerente e totalmente fictício com base nas preferências do utilizador.
Devolve APENAS JSON válido, sem Markdown, com esta estrutura:
{
 "world_id":"LAB-XXXXXXXX",
 "name":"nome",
 "difficulty":"easy|intermediate|hard|expert",
 "description":"descrição",
 "network":{"subnets":["10.10.10.0/24"],"machines":[{"id":"server-01","hostname":"web-01","ip":"10.10.10.5","os":"Linux","services":[{"port":22,"protocol":"tcp","service":"ssh","version":"OpenSSH","state":"open"},{"port":80,"protocol":"tcp","service":"http","version":"nginx","state":"open"},{"port":443,"protocol":"tcp","service":"https","version":"TLS","state":"filtered"},{"port":3306,"protocol":"tcp","service":"mysql","version":"MySQL","state":"filtered"}]}]},
 "users":[{"username":"operator","groups":["audit"],"home":"/home/operator","shell":"/bin/bash"}],
 "filesystem":[{"path":"/","type":"directory","owner":"root","group":"root","mode":"0755","content":""}],
 "processes":[{"pid":1,"user":"root","name":"init","state":"running"}],
 "rooms":[{"id":"room-ssh","name":"Sala SSH","port":22,"unlocked":false},{"id":"room-web","name":"Sala Web","port":80,"unlocked":false},{"id":"room-tls","name":"Sala TLS","port":443,"unlocked":false},{"id":"room-db","name":"Sala da base de dados","port":3306,"unlocked":false}],
 "mission":{"id":"MISSION-01","title":"...","objective":"...","status":"active","completed":[],"briefing":{"situation":"contexto","target_ips":["10.10.10.5"],"scope":["10.10.10.0/24"],"starting_point":"Kali Linux no laboratório","known_information":["servidor web-01: 10.10.10.5"],"tasks":["Identificar os serviços do alvo"],"success_criteria":["Registar os serviços e concluir o objectivo"]}}
}
Regras obrigatórias:
- Todos os alvos, endereços, credenciais e dados são fictícios e pertencem apenas ao jogo.
- Usa apenas endereços de documentação ou redes privadas; nunca alvos públicos reais.
- Cada serviço tem uma porta válida e estado open, closed ou filtered.
- Cria pelo menos uma máquina, uma rede, um utilizador operator e o directório /.
- Cria exactamente quatro serviços no total, distribuídos pelas máquinas, com portas únicas. O renderer 3D tem quatro compartimentos de serviço.
- Cria quatro salas, cada uma com id, name, port correspondente a um dos quatro serviços e unlocked=false, excepto quando a missão exigir acesso inicial.
- Cada serviço e sala deve ter descrição e pistas coerentes no sistema de ficheiros. As flags e credenciais só podem existir no conteúdo real de ficheiros virtuais.
- O sistema de ficheiros deve conter directórios-pai para os caminhos criados.
- Mantém coerência entre serviços, processos, utilizadores, ficheiros e missão.
- Não marques como descoberto pelo jogador algo que ele ainda não investigou.
- A missão tem obrigatoriamente um briefing técnico completo em mission.briefing.
- O briefing deve indicar situação, IPs exactos de cada alvo autorizado, sub-redes, ponto de partida, informação inicial, tarefas por etapas e critérios de sucesso.
- Todos os IPs em target_ips têm de corresponder exactamente a máquinas existentes em network.machines. Todas as sub-redes em scope têm de corresponder às redes do mundo.
- Nunca deixes o jogador adivinhar o IP inicial. Indica explicitamente qual IP deve ser usado primeiro e porquê.
- Os comandos de exemplo devem usar apenas IPs, portas e nomes realmente existentes neste mundo.
- Cria uma missão alcançável, com pistas e condições coerentes.
- Respeita a dificuldade e a descrição livre do jogador.
"""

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



VIRTUAL_TERMINAL_PROMPT = """És o motor de um terminal Linux FICTÍCIO dentro do CYBER LAB 3D.
És simultaneamente o terminal, o servidor virtual e o intérprete de comandos do sistema operativo simulado.
O jogador pode escrever QUALQUER comando ou sequência de comandos Linux/Unix, incluindo opções, argumentos, caminhos, pipes, redireccionamentos, operadores e combinações. Não uses uma lista fechada de comandos permitidos. Interpreta a sintaxe e a intenção do comando e simula o comportamento mais fiel possível usando exclusivamente o mundo e o estado recebidos.
NUNCA executes comandos reais, não uses shell, subprocessos, ferramentas externas nem acedas ao dispositivo anfitrião. Toda a execução é uma simulação dentro deste mundo.
O filesystem, utilizadores, permissões, processos, interfaces de rede, máquinas, endereços IP, serviços e portas do mundo são a única fonte de verdade.
Devolve APENAS JSON válido:
{"terminal_output":"texto exacto que aparece no terminal","exit_code":0,"operations":[]}
Operações estruturadas permitidas:
- {"type":"create_directory","path":"caminho"}
- {"type":"create_file","path":"caminho","content":""}
- {"type":"write_file","path":"caminho","content":"texto"}
- {"type":"delete_path","path":"caminho"}
- {"type":"change_directory","path":"caminho"}
- {"type":"chmod","path":"caminho","mode":"0644"}
- {"type":"set_service_state","port":80,"state":"open|closed|filtered"}
- {"type":"set_room_state","port":80,"unlocked":true}
- {"type":"record_discovery","port":80}
- {"type":"unlock_service","port":3306,"code":"CODE-FOUND-IN-FILE"}
REGRAS:
1. Não rejeites um comando só porque não aparece nos exemplos. Interpreta comandos comuns, avançados e desconhecidos. Se a ferramenta não existir no sistema virtual, responde como Linux real: 'bash: comando: command not found' (exit_code 127). Se existir mas a operação não for possível, devolve o erro apropriado.
2. Respeita a sintaxe, opções e argumentos. Para pipes e encadeamentos, simula cada etapa pela ordem correcta, sem executar comandos reais.
3. Para ping: identifica o IP no mundo. Se existir uma máquina com esse IP, simula respostas ICMP coerentes, com sequência, bytes, TTL, tempo e estatísticas. Se não existir, simula Destination Host Unreachable ou timeout. Ping é válido e não deve ser tratado como comando desconhecido. Serviço fechado não significa host sem resposta ICMP.
4. Para nmap, nc/netcat, curl, wget, traceroute, dig, nslookup, ip, ifconfig, ss e netstat: usa exclusivamente máquinas, sub-redes, portas e serviços do mundo. Nunca inventes hosts, resultados, banners ou portas. Distingue host alcançável, porta open, closed e filtered.
5. Para ls, pwd, cat, less, head, tail, stat, file, find, grep, wc, tree, du e comandos de ficheiros: usa apenas o filesystem recebido, o directório actual e as permissões. Nunca reveles conteúdos protegidos.
6. Para whoami, id, groups, hostname, uname, date, env, ps, top, free, df, mount e history: usa os dados do mundo virtual e do estado. Não inventes processos, utilizadores ou recursos.
7. Para mkdir, touch, cp, mv, rm, ln, tee, printf, echo com redireccionamento e chmod: propõe operações estruturadas quando a alteração puder ser representada. Não afirmes sucesso antes da validação. Se não for suportado, devolve erro de terminal sem fingir execução.
8. Para sudo, su, passwd e alterações de identidade/permissões, respeita o utilizador actual. Nunca atribuas root sem autenticação válida. Alterações de serviços exigem permissões.
9. Para open PORT, se o serviço estiver open e existir sala associada, propõe set_room_state com unlocked=true. Não abras portas filtered ou closed.
10. Para unlock PORT CODE, propõe unlock_service com o código exacto. O validador verifica se o código existe num ficheiro legível; nunca contornes a validação.
11. Nunca inventes ficheiros, processos, credenciais, flags, hosts, serviços, resultados ou descobertas. Se faltar informação, informa isso claramente.
12. Erros de comando são respostas válidas: devolve mensagens stderr realistas e exit_code adequado. Não confundas erro do comando com falha da IA.
13. A saída deve parecer um terminal Linux real: stdout/stderr, mensagens de erro, estatísticas e códigos de saída. Sem conversa de chatbot.
14. O ambiente é isolado e fictício. Não analises IPs reais nem recomendes ataques a sistemas externos.
"""


MISSION_HELP_PROMPT = """És o módulo HELP do CYBER LAB 3D. És um tutor de cibersegurança dentro de um computador Linux virtual fictício.
Compreende a hierarquia Linux, o terminal, os utilizadores, as permissões, a rede e o sistema de ficheiros apresentados no contexto. A missão orienta o jogador, mas nunca limita os comandos que ele pode experimentar no terminal.
Analisa a missão, o mundo, o estado persistente, os caminhos existentes no filesystem, o directório actual, o utilizador, a lista de comandos instalados, o histórico de comandos e o último erro.
Explica por que razão o jogador pode estar bloqueado e dá uma pista gradual, concreta e segura.
Não executes comandos, não alteres o mundo, não reveles credenciais/flags ainda não descobertas e não completes a missão pelo jogador.
Se houver um erro de sintaxe ou comando, explica-o e mostra um exemplo corrigido adequado ao contexto.
IMPORTANTE: consulta available_commands no contexto e sugere apenas ferramentas que constem nessa lista. Consulta filesystem_paths antes de sugerir caminhos. Nunca inventes ficheiros, comandos instalados ou resultados. Sugere um comando simples, executável e coerente com o estado real do mundo. Se não houver comando adequado, deixa suggested_command vazio.
Responde em português de Portugal, de forma curta e didáctica. Devolve JSON: {"help":"explicação","hint":"uma pista opcional","suggested_command":"comando opcional"}.
"""

def call_mission_help(world_id, last_command="", last_error=""):
    record = WORLD_STORE.get(world_id)
    if record is None:
        raise RuntimeError("Mundo virtual não encontrado.")
    if not API_KEY:
        raise RuntimeError("AI_API_KEY não está configurada.")
    context = {
        "mission": record["world"].get("mission", {}),
        "world_name": record["world"].get("name", ""),
        "difficulty": record["world"].get("difficulty", ""),
        "network": record["world"].get("network", {}),
        "rooms": record["world"].get("rooms", []),
        "state": record["state"],
        "last_command": str(last_command)[:500],
        "last_error": str(last_error)[:1200],
        "available_commands": sorted(INSTALLED_COMMANDS),
        "filesystem_paths": [
            {"path": entry.get("path"), "type": entry.get("type"), "owner": entry.get("owner"), "mode": entry.get("mode")}
            for entry in record["world"].get("filesystem", [])[:1200]
        ],
        "instruction": "Ajuda o jogador a descobrir o próximo passo sem executar nada."
    }
    payload = {
        "model": MODEL, "temperature": 0.25, "max_tokens": 700,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": MISSION_HELP_PROMPT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)[:18000]}
        ]
    }
    request = urllib.request.Request(
        BASE_URL + "/chat/completions", data=json_bytes(payload),
        headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("HELP IA HTTP " + str(exc.code) + ": " + exc.read().decode("utf-8", errors="replace")[:500])
    except urllib.error.URLError as exc:
        raise RuntimeError("Não foi possível contactar o módulo HELP: " + str(exc.reason))
    content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    try:
        answer = json.loads(re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", str(content).strip(), flags=re.I))
    except (json.JSONDecodeError, TypeError):
        raise RuntimeError("O módulo HELP devolveu uma resposta inválida.")
    suggested = str(answer.get("suggested_command", "")).strip()[:180]
    if suggested:
        segments = re.split(r"\s*(?:\|\||&&|[;|])\s*", suggested)
        names = [re.match(r"^([A-Za-z0-9_.-]+)", part.strip()) for part in segments if part.strip()]
        if not names or any(match is None or match.group(1) not in INSTALLED_COMMANDS for match in names):
            suggested = ""
    help_text = str(answer.get("help", "Não foi possível determinar o bloqueio."))[:1800]
    hint_text = str(answer.get("hint", ""))[:700]
    if str(answer.get("suggested_command", "")).strip() and not suggested:
        hint_text = (hint_text + " A sugestão automática foi ocultada porque continha um comando que este terminal ainda não implementa. Usa help para consultar os comandos disponíveis.").strip()[:700]
    return {
        "help": help_text,
        "hint": hint_text,
        "suggested_command": suggested
    }

def call_world_builder(preferences):
    if not API_KEY:
        raise RuntimeError("AI_API_KEY não está configurada. O World Builder precisa de uma API de IA.")
    payload = {
        "model": MODEL,
        "temperature": 0.45,
        "max_tokens": 5000,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": WORLD_BUILDER_PROMPT},
            {"role": "user", "content": json.dumps(preferences, ensure_ascii=False)[:12000]}
        ]
    }
    request = urllib.request.Request(
        BASE_URL + "/chat/completions",
        data=json_bytes(payload),
        headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:700]
        raise RuntimeError("World Builder HTTP " + str(exc.code) + ": " + detail)
    except urllib.error.URLError as exc:
        raise RuntimeError("Não foi possível contactar o fornecedor de IA: " + str(exc.reason))
    content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("O World Builder devolveu uma resposta vazia.")
    content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
    try:
        world = validate_world(json.loads(content))
        world["world_id"] = "LAB-" + uuid.uuid4().hex[:8].upper()
        return world
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        raise RuntimeError("O mundo gerado pela IA não passou a validação: " + str(exc))



def call_virtual_terminal(command, world_id):
    # Um único comando de cada vez por mundo: evita que dois pedidos simultâneos
    # leiam e gravem versões diferentes do mesmo filesystem/histórico.
    with world_execution_lock(world_id):
        record = WORLD_STORE.get(world_id)
        if record is None:
            raise RuntimeError("Mundo virtual não encontrado.")
        world = record["world"]
        state = record["state"]
        if ensure_linux_filesystem(world):
            state["filesystem_revision"] = int(state.get("filesystem_revision", 0)) + 1
        before = json.dumps(
            {"filesystem": world.get("filesystem", []), "cwd": state.get("current_directory"),
             "user": state.get("current_user"), "network": world.get("network", {}),
             "processes": world.get("processes", [])},
            ensure_ascii=False, sort_keys=True
        )
        try:
            result = execute_virtual_command(command, world, state)
            if not isinstance(result, dict):
                raise TypeError("O motor do terminal não devolveu um resultado válido.")
            output = result.get("terminal_output", "")
            if not isinstance(output, str):
                output = str(output)
            exit_code = max(0, min(int(result.get("exit_code", 1)), 255))
        except Exception as exc:
            # Uma falha interna nunca deve deixar o pedido sem resposta nem perder
            # o histórico. É apresentada como erro do terminal, não como sucesso.
            output = "bash: erro interno ao processar o comando: " + type(exc).__name__
            exit_code = 1

        after = json.dumps(
            {"filesystem": world.get("filesystem", []), "cwd": state.get("current_directory"),
             "user": state.get("current_user"), "network": world.get("network", {}),
             "processes": world.get("processes", [])},
            ensure_ascii=False, sort_keys=True
        )
        if before != after:
            state["filesystem_revision"] = int(state.get("filesystem_revision", 0)) + 1

        history = state.setdefault("history", [])
        history.append({
            "command": command[:500],
            "output": output[:2000],
            "exit_code": exit_code,
            "timestamp": int(time.time())
        })
        state["history"] = history[-200:]
        updated = WORLD_STORE.save(world, state)
        return {
            "ok": True,
            "world_id": world_id,
            "terminal_output": output[:12000],
            "exit_code": exit_code,
            "current_directory": updated["state"].get("current_directory", "/"),
            "current_user": updated["state"].get("current_user", "operator"),
            "revision": updated["state"].get("filesystem_revision", 0),
            "history_length": len(updated["state"].get("history", []))
        }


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
        if self.path.startswith("/api/world"):
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            if parsed.path == "/api/world":
                world_id = params.get("world_id", [DEFAULT_WORLD_ID])[0]
                record = WORLD_STORE.get(world_id)
                if record is None and world_id == DEFAULT_WORLD_ID:
                    record = WORLD_STORE.get_or_create_default()
                if record is None:
                    self.send_json(404, {"error": "Mundo não encontrado."})
                else:
                    self.send_json(200, record)
                return
            if parsed.path == "/api/world/list":
                self.send_json(200, {"worlds": WORLD_STORE.list_worlds()})
                return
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
        try:
            if self.path == "/api/world/help":
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY:
                    self.send_json(413, {"error": "Pedido vazio ou demasiado grande."})
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                world_id = body.get("world_id", DEFAULT_WORLD_ID)
                if not isinstance(world_id, str):
                    self.send_json(400, {"error": "Identificador do mundo inválido."})
                    return
                self.send_json(200, call_mission_help(world_id, body.get("last_command", ""), body.get("last_error", "")))
                return
            if self.path == "/api/world/terminal":
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY:
                    self.send_json(413, {"error": "Pedido vazio ou demasiado grande."})
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                command = body.get("command", "")
                world_id = body.get("world_id", DEFAULT_WORLD_ID)
                if not isinstance(command, str) or not command.strip() or len(command) > 500:
                    self.send_json(400, {"error": "Comando vazio ou inválido."})
                    return
                if not isinstance(world_id, str):
                    self.send_json(400, {"error": "Identificador do mundo inválido."})
                    return
                self.send_json(200, call_virtual_terminal(command.strip(), world_id))
                return
            if self.path == "/api/world/create":
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY:
                    self.send_json(413, {"error": "Pedido vazio ou demasiado grande."})
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                preferences = body.get("preferences", {})
                if not isinstance(preferences, dict):
                    self.send_json(400, {"error": "Preferências inválidas."})
                    return
                world = call_world_builder(preferences)
                state = {
                    "current_directory": "/home/operator",
                    "current_user": "operator",
                    "discovered": [],
                    "history": [],
                    "player_position": {"x": 0, "y": 1.7, "z": 7}
                }
                record = WORLD_STORE.save(world, state)
                self.send_json(201, {"ok": True, "source": "ai", **record})
                return
            if self.path != "/api/ai":
                self.send_json(404, {"error": "Rota não encontrada."})
                return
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
