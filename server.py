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
from world_engine import WorldStore, default_world, validate_world, DEFAULT_WORLD_ID
from terminal_engine import apply_operations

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
MAX_FILES_CONTEXT = 1200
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
 "filesystem":[{"path":"/","type":"directory","owner":"root","group":"root","mode":"0755","content":""},{"path":"/home","type":"directory","owner":"root","group":"root","mode":"0755","content":""},{"path":"/home/operator","type":"directory","owner":"operator","group":"operator","mode":"0750","content":""}],
 "processes":[{"pid":1,"user":"root","name":"init","state":"running"}],
 "rooms":[{"id":"room-ssh","name":"Sala SSH","port":22,"unlocked":false},{"id":"room-web","name":"Sala Web","port":80,"unlocked":false},{"id":"room-tls","name":"Sala TLS","port":443,"unlocked":false},{"id":"room-db","name":"Sala da base de dados","port":3306,"unlocked":false}],
 "mission":{"id":"MISSION-01","title":"...","objective":"...","status":"active","completed":[],"briefing":{"situation":"contexto","target_ips":["10.10.10.5"],"scope":["10.10.10.0/24"],"starting_point":"Kali Linux no laboratório","known_information":["servidor web-01: 10.10.10.5"],"tasks":["Identificar os serviços do alvo"],"success_criteria":["Registar os serviços e concluir o objectivo"]}}
}
Regras obrigatórias:
- Todos os alvos, endereços, credenciais e dados são fictícios e pertencem apenas ao jogo.
- Usa apenas endereços de documentação ou redes privadas; nunca alvos públicos reais.
- Cada serviço tem uma porta válida e estado open, closed ou filtered.
- Cria pelo menos uma máquina, uma rede, o utilizador operator e um sistema de ficheiros Linux completo, coerente e ORIGINAL. Tu próprio decides e crias a hierarquia inicial, os directórios, ficheiros de configuração, programas instalados, processos e conteúdos. Não uses uma árvore fixa copiada de um template; constrói-a de raiz para este mundo. O campo filesystem NUNCA pode ficar vazio: inclui obrigatoriamente uma entrada para / (type directory), /home e a home real do operator, com todos os directórios-pai necessários. A estrutura mostrada no JSON é apenas o mínimo estrutural, não uma árvore completa a copiar.
- Cria exactamente quatro serviços no total, distribuídos pelas máquinas, com portas únicas. O renderer 3D tem quatro compartimentos de serviço.
- Cria quatro salas, cada uma com id, name, port correspondente a um dos quatro serviços e unlocked=false, excepto quando a missão exigir acesso inicial.
- Cada serviço e sala deve ter descrição e pistas coerentes no sistema de ficheiros. As flags e credenciais só podem existir no conteúdo real de ficheiros virtuais.
- O sistema de ficheiros inicial é criado por ti: inclui directórios-pai, ficheiros de configuração, ferramentas instaladas e conteúdos coerentes. Não assumes que qualquer pasta ou comando existe sem o criares no mundo.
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
Orienta o jogador exclusivamente dentro do mundo virtual descrito no contexto.
Consulta sempre world.network.machines, os IPs, serviços e portas reais desse mundo. Nunca assumes um IP, porta, hostname ou serviço fixo.
Não inventes resultados de scans, portas abertas, credenciais, flags, ficheiros ou descobertas.
Nunca executes nem recomendes comandos no sistema operativo anfitrião, nem faças scans de redes reais.
O terminal do jogo é uma simulação local. Explica o próximo passo de acordo com o objectivo actual.
Acções permitidas:
- open_door: apenas uma porta existente no mundo, confirmada como open, com scan concluído e sala fechada.
- show_service_interface: apenas se a sala indicada já estiver aberta.
- show_hint: texto curto e contextual.
- set_door_state: apenas repetir exactamente um estado que já consta do contexto.
Não uses portas ou códigos especiais fixos. Respeita as evidências e regras da missão gerada para este mundo.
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
            if door.get("state") == "open" and not door.get("isOpen") and world.get("scanned"):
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



VIRTUAL_TERMINAL_PROMPT = """És o próprio sistema operativo Linux virtual do CYBER LAB 3D e o terminal através do qual o jogador interage contigo.
Não és um interpretador limitado a um catálogo de comandos, nem um chatbot. És a inteligência que mantém e desenvolve este computador virtual ao longo de toda a sessão.

AUTONOMIA:
- O computador começa com o filesystem, utilizadores, processos e rede que o AI World Builder criou. Se o filesystem contiver apenas /, usa bootstrap_filesystem para criares a tua própria hierarquia inicial completa, incluindo a home do operator. Se algum elemento estiver vazio ou incompleto, constrói-o de forma coerente quando o contexto ou o comando o exigir.
- Não existe uma árvore de pastas universal imposta pelo código. Tu decides a estrutura Linux inicial adequada a este computador e és responsável por a criar e manter.
- Interpreta qualquer comando Linux/Unix, comum, avançado ou desconhecido. Não existe uma lista fechada de comandos permitidos pelo jogo. Decide se a ferramenta existe neste sistema virtual; se não existir, responde como uma shell Linux real.
- Podes inventar detalhes plausíveis do sistema virtual quando ainda não foram definidos, mas tudo o que apresentares como facto tem de ser materializado em operations ou guardado em terminal_memory. Nunca contradigas factos já persistidos.
- A missão é apenas contexto e nunca restringe os comandos que o jogador pode executar.

MEMÓRIA E CONSISTÊNCIA:
- O world e o state recebidos são a memória persistente e a fonte de verdade acumulada deste computador.
- O contexto pode indicar filesystem_context_truncated, filesystem_content_truncated, history_truncated ou terminal_memory_truncated. Se algum estiver activo, não concluas que um elemento ausente não existe; não inventes conteúdo truncado.
- Antes de responder, consulta filesystem, users, processes, network, installed_software e history.
- Cada pasta, ficheiro, utilizador, processo, serviço, pacote, variável de ambiente, hostname ou descoberta que inventares deve ficar persistido.
- Se responderes a 'ls' com 'Documents projects', cria essas entradas em operations. Num comando posterior, tens de mostrar o mesmo estado até o jogador o alterar.
- Se criares um ficheiro com conteúdo, conserva exactamente esse conteúdo para futuros cat, grep, head, tail e outros comandos.
- Se o jogador apagar ou alterar algo, respeita a alteração. Não ressuscites elementos apagados.
- Usa o histórico para recordar respostas anteriores e não produzir resultados contraditórios.
- Não afirmes que uma operação foi concluída se não puder ser persistida.

EXECUÇÃO:
- Interpreta o comando e devolve saída de terminal, exit_code e operações estruturadas.
- O servidor valida e persiste as operações. Se uma operação for rejeitada, indica o erro e não anuncies sucesso.
- Mantém o directório actual, utilizador e estado entre comandos.
- Simula pipes, redireccionamentos, argumentos, opções, variáveis, erros e códigos de saída de forma coerente.
- Para comandos de rede, usa apenas a rede fictícia descrita no world. Nunca acedas a redes reais.
- Nunca executes comandos no Android, Kali anfitrião, servidor, filesystem real ou qualquer máquina externa. Não uses subprocess, shell, executáveis reais nem ferramentas externas.

FORMATO JSON:
{"terminal_output":"saída exacta do terminal","exit_code":0,"operations":[],"memory_note":"factos novos a recordar"}

OPERAÇÕES:
- {"type":"bootstrap_filesystem","entries":[{"path":"/home","type":"directory","owner":"root","group":"root","mode":"0755","content":""},{"path":"/home/operator","type":"directory","owner":"operator","group":"operator","mode":"0750","content":""}]}, permitido apenas no primeiro arranque quando o filesystem contém só / e ainda não existe histórico. Usa esta operação para construir toda a estrutura inicial que decidires.
- {"type":"create_directory","path":"/caminho"}
- {"type":"create_file","path":"/caminho","content":"conteúdo"}
- {"type":"write_file","path":"/caminho","content":"conteúdo"}
- {"type":"delete_path","path":"/caminho"}
- {"type":"change_directory","path":"/caminho"}
- {"type":"chmod","path":"/caminho","mode":"0755"}
- {"type":"set_service_state","port":80,"state":"open"}
- {"type":"set_room_state","port":80,"unlocked":true}
- {"type":"record_discovery","port":80}
- {"type":"unlock_service","port":3306,"code":"código encontrado"}
- {"type":"set_processes","processes":[{"pid":1,"user":"root","name":"init","state":"running"}]}
- {"type":"create_user","username":"novo","groups":["users"],"home":"/home/novo","shell":"/bin/bash"}
- {"type":"set_hostname","hostname":"cyber-host"}
- {"type":"set_environment","key":"PATH","value":"/usr/local/bin:/usr/bin:/bin"}
- {"type":"set_installed_software","packages":["bash","coreutils","python3"]}

REGRAS:
1. O mundo é fictício e isolado. Nunca ataques, sondagens ou pedidos de rede fora das máquinas e sub-redes do world.
2. Respeita permissões, ownership, grupos e privilégios. Não atribuas root sem autenticação válida.
3. Não rejeites um comando por não constar numa lista do projecto. Se o programa não estiver instalado no sistema virtual, devolve 'bash: nome: command not found' e código 127.
4. Não inventes resultados externos, hosts, portas, processos ou ficheiros que contradigam o estado persistido.
5. Para qualquer alteração, cria operations correspondentes. Para comandos compostos, processa conceptualmente cada etapa pela ordem correcta.
6. A resposta do terminal não inclui conversa de chatbot.
7. Se o filesystem estiver vazio ou incompleto, constrói a estrutura inicial necessária e persiste-a, especialmente quando o jogador explorar com ls, pwd, tree ou comandos de sistema.
8. Podes gerar respostas plausíveis, mas tens de as lembrar. A memória persistente prevalece sobre a criatividade.
9. A missão nunca é uma whitelist nem uma restrição de comandos.
"""


MISSION_HELP_PROMPT = """És o módulo HELP do CYBER LAB 3D. És um tutor de cibersegurança dentro de um computador Linux virtual fictício.
Compreende a hierarquia Linux, o terminal, os utilizadores, as permissões, a rede e o sistema de ficheiros apresentados no contexto. A missão orienta o jogador, mas nunca limita os comandos que ele pode experimentar no terminal.
Analisa a missão apenas como contexto, e observa o mundo, o estado persistente, o filesystem, o directório actual, o utilizador, os programas que o próprio sistema virtual declara instalados, o histórico e o último erro. Não limites a ajuda a uma lista fixa de comandos.
Explica por que razão o jogador pode estar bloqueado e dá uma pista gradual, concreta e segura.
Não executes comandos, não alteres o mundo, não reveles credenciais/flags ainda não descobertas e não completes a missão pelo jogador.
Se houver um erro de sintaxe ou comando, explica-o e mostra um exemplo corrigido adequado ao contexto.
IMPORTANTE: consulta o estado e a memória do computador antes de sugerir comandos ou caminhos. Não uses uma whitelist fixa. Nunca contradigas factos persistidos. A missão não limita a utilização do terminal.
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
    help_text = str(answer.get("help", "Não foi possível determinar o bloqueio."))[:1800]
    hint_text = str(answer.get("hint", ""))[:700]
    return {
        "help": help_text,
        "hint": hint_text,
        "suggested_command": suggested
    }

def call_world_builder(preferences):
    """Gera um mundo e tenta corrigir uma resposta inválida antes de falhar."""
    if not API_KEY:
        raise RuntimeError("AI_API_KEY não está configurada. O World Builder precisa de uma API de IA.")

    messages = [
        {"role": "system", "content": WORLD_BUILDER_PROMPT},
        {"role": "user", "content": json.dumps(preferences, ensure_ascii=False)[:12000]}
    ]
    last_error = "Resposta inválida."
    for attempt in range(2):
        payload = {
            "model": MODEL,
            "temperature": 0.35 if attempt else 0.45,
            "max_tokens": 6000,
            "response_format": {"type": "json_object"},
            "messages": messages
        }
        request = urllib.request.Request(
            BASE_URL + "/chat/completions",
            data=json_bytes(payload),
            headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:700]
            raise RuntimeError("World Builder HTTP " + str(exc.code) + ": " + detail)
        except urllib.error.URLError as exc:
            raise RuntimeError("Não foi possível contactar o fornecedor de IA: " + str(exc.reason))

        choices = result.get("choices") if isinstance(result, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content", "")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not isinstance(content, str) or not content.strip():
            last_error = "O World Builder devolveu uma resposta vazia."
        elif choice.get("finish_reason") == "length":
            last_error = "A resposta do World Builder foi truncada por limite de tokens."
        else:
            content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
            try:
                world = validate_world(json.loads(content), require_operator_home=True)
                world["world_id"] = "LAB-" + uuid.uuid4().hex[:8].upper()
                return world
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                last_error = str(exc)

        if attempt == 0:
            messages.extend([
                {"role": "assistant", "content": content if isinstance(content, str) else ""},
                {"role": "user", "content": (
                    "A tua resposta anterior foi rejeitada pelo validador: " + last_error + "\n"
                    "Corrige o objecto JSON completo. Não removas a rede, os quatro serviços, "
                    "as salas, a missão ou o sistema de ficheiros. O filesystem tem de incluir "
                    "a raiz '/', todos os directórios-pai e a home de operator como directórios. "
                    "Devolve apenas um JSON completo e válido, sem Markdown."
                )}
            ])

    raise RuntimeError("O mundo gerado pela IA não passou a validação após duas tentativas: " + last_error)



def serialize_terminal_context(command, context, max_chars=42000):
    """Serializa contexto limitado sem cortar JSON a meio de uma string."""
    data = json.loads(json.dumps({
        "command": str(command)[:500],
        "context": context
    }, ensure_ascii=False))
    world = data["context"].setdefault("world", {})
    state = data["context"].setdefault("state", {})
    raw_filesystem = world.get("filesystem", [])
    if not isinstance(raw_filesystem, list):
        raw_filesystem = []
    filesystem = [dict(entry) for entry in raw_filesystem if isinstance(entry, dict)]
    original_contents = [str(entry.get("content", "")) for entry in filesystem]
    filesystem_total = len(filesystem)

    raw_history = state.get("history", [])
    if not isinstance(raw_history, list):
        raw_history = []
    history = [
        {
            "command": str(item.get("command", ""))[:300],
            "output": str(item.get("output", ""))[:800],
            "exit_code": item.get("exit_code", 1),
            "timestamp": item.get("timestamp")
        }
        for item in raw_history if isinstance(item, dict)
    ]
    raw_memory = state.get("terminal_memory", [])
    if not isinstance(raw_memory, list):
        raw_memory = []
    memory = [
        {
            "command": str(item.get("command", ""))[:300],
            "note": str(item.get("note", ""))[:700],
            "timestamp": item.get("timestamp")
        }
        for item in raw_memory if isinstance(item, dict)
    ]

    content_limit = 1200
    file_limit = min(MAX_FILES_CONTEXT, filesystem_total)
    history_limit = 25
    memory_limit = 25

    while True:
        selected_files = filesystem[:file_limit]
        content_was_truncated = False
        for index, entry in enumerate(selected_files):
            original_content = original_contents[index]
            entry["content"] = original_content[:content_limit]
            if len(original_content) > content_limit:
                content_was_truncated = True
                entry["content_truncated"] = True
            else:
                entry.pop("content_truncated", None)

        world["filesystem"] = selected_files
        world["filesystem_total"] = filesystem_total
        world["filesystem_context_truncated"] = filesystem_total > file_limit
        world["filesystem_content_truncated"] = content_was_truncated
        state["history"] = history[-history_limit:] if history_limit else []
        state["history_truncated"] = len(history) > history_limit
        state["terminal_memory"] = memory[-memory_limit:] if memory_limit else []
        state["terminal_memory_truncated"] = len(memory) > memory_limit

        encoded = json.dumps(data, ensure_ascii=False)
        if len(encoded) <= max_chars:
            return encoded

        if content_limit:
            content_limit = max(0, content_limit // 2)
        elif file_limit:
            file_limit = max(0, file_limit // 2)
        elif history_limit:
            history_limit = max(0, history_limit // 2)
        elif memory_limit:
            memory_limit = max(0, memory_limit // 2)
        else:
            raise RuntimeError("Não foi possível reduzir o contexto do terminal ao limite seguro.")


def call_virtual_terminal(command, world_id):
    """A CYBER AI interpreta o terminal; o servidor valida e persiste a memória."""
    if not API_KEY:
        raise RuntimeError("A CYBER AI precisa de AI_API_KEY para funcionar como terminal generativo. Configura a chave no .env.")
    with world_execution_lock(world_id):
        record = WORLD_STORE.get(world_id)
        if record is None:
            raise RuntimeError("Mundo virtual não encontrado.")
        world, state = record["world"], record["state"]
        context = {
            "world": {
                "name": world.get("name"), "description": world.get("description"),
                "filesystem": world.get("filesystem", [])[:MAX_FILES_CONTEXT],
                "users": world.get("users", []), "processes": world.get("processes", []),
                "network": world.get("network", {}), "rooms": world.get("rooms", []),
                "hostname": world.get("hostname", ""),
                "installed_software": world.get("installed_software", []),
                "environment": world.get("environment", {})
            },
            "state": state, "mission": world.get("mission", {}),
            "instruction": "O estado recebido é a memória persistente. Continua exactamente a partir dele."
        }
        payload = {
            "model": MODEL, "temperature": 0.35, "max_tokens": 3000,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": VIRTUAL_TERMINAL_PROMPT},
                {"role": "user", "content": serialize_terminal_context(command, context)}
            ]
        }
        request = urllib.request.Request(
            BASE_URL + "/chat/completions", data=json_bytes(payload),
            headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json",
                     "HTTP-Referer": "http://localhost:8080", "X-Title": "CYBER LAB 3D Virtual OS"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError("Terminal AI HTTP " + str(exc.code) + ": " + exc.read().decode("utf-8", errors="replace")[:700])
        except urllib.error.URLError as exc:
            raise RuntimeError("Não foi possível contactar a CYBER AI: " + str(exc.reason))
        content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", str(content).strip(), flags=re.I)
        try:
            answer = json.loads(content)
        except json.JSONDecodeError:
            raise RuntimeError("A CYBER AI não devolveu JSON válido para o terminal.")
        if not isinstance(answer, dict):
            raise RuntimeError("A CYBER AI devolveu um formato de terminal inválido.")
        output = answer.get("terminal_output", "")
        if not isinstance(output, str):
            output = str(output)
        try:
            exit_code = max(0, min(int(answer.get("exit_code", 1)), 255))
        except (TypeError, ValueError):
            exit_code = 1
            output = output.rstrip() + ("\n" if output else "") + "cyberlab: código de saída inválido devolvido pela IA."
        before_filesystem = json.dumps(world.get("filesystem", []), ensure_ascii=False, sort_keys=True)
        state, errors = apply_operations(world, state, answer.get("operations", []))
        if errors:
            output = (output.rstrip() + ("\n" if output else "") +
                      "\n".join("cyberlab: " + str(error) for error in errors))
            exit_code = 1
        memory_note = answer.get("memory_note", "")
        if isinstance(memory_note, str) and memory_note.strip():
            notes = state.setdefault("terminal_memory", [])
            notes.append({"command": command[:500], "note": memory_note[:1500], "timestamp": int(time.time())})
            state["terminal_memory"] = notes[-200:]
        after_filesystem = json.dumps(world.get("filesystem", []), ensure_ascii=False, sort_keys=True)
        if before_filesystem != after_filesystem:
            state["filesystem_revision"] = int(state.get("filesystem_revision", 0)) + 1
        history = state.setdefault("history", [])
        history.append({"command": command[:500], "output": output[:4000],
                        "exit_code": exit_code, "timestamp": int(time.time())})
        state["history"] = history[-200:]
        updated = WORLD_STORE.save(world, state)
        return {"ok": True, "world_id": world_id, "terminal_output": output[:12000],
                "exit_code": exit_code,
                "current_directory": updated["state"].get("current_directory", "/"),
                "current_user": updated["state"].get("current_user", "operator"),
                "revision": updated["state"].get("filesystem_revision", 0),
                "history_length": len(updated["state"].get("history", []))}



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
                operator_home = next((u.get("home", "/") for u in world.get("users", []) if u.get("username") == "operator"), "/")
                known_paths = {entry.get("path") for entry in world.get("filesystem", [])}
                initial_directory = operator_home if operator_home in known_paths else "/"
                state = {
                    "current_directory": initial_directory,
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
    print("A CYBER AI interpreta o terminal virtual; nenhuma operação é executada no sistema anfitrião.")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
