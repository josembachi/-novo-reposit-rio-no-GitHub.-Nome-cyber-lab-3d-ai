"""Estado persistente e validação do mundo virtual do CYBER LAB.

Este módulo nunca executa comandos do sistema anfitrião. Toda a actividade
ocorre num sistema de ficheiros, rede e inventário virtuais guardados em SQLite.
"""
from __future__ import annotations

import ipaddress
import json
import posixpath
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_WORLD_ID = "LAB-DEFAULT"
MAX_MACHINES = 24
MAX_SERVICES_PER_MACHINE = 64
MAX_FILES = 5000
MAX_TEXT = 100_000

_ALLOWED_LAB_NETWORKS = tuple(
    ipaddress.ip_network(value) for value in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
        "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
        "fc00::/7", "2001:db8::/32"
    )
)


def _is_allowed_lab_ip(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return any(address.version == network.version and address in network for network in _ALLOWED_LAB_NETWORKS)


def _now() -> int:
    return int(time.time())



def ensure_linux_filesystem(world: dict[str, Any]) -> bool:
    """Compatibilidade retroactiva: não cria pastas nem ficheiros automaticamente."""
    return False


def default_world() -> dict[str, Any]:
    """Ambiente inicial seguro, totalmente fictício e editável pelo World Builder."""
    return {
        "world_id": DEFAULT_WORLD_ID,
        "name": "Cyber Laboratory",
        "difficulty": "intermediate",
        "description": "Laboratório fictício de treino de cibersegurança.",
        "network": {
            "subnets": ["10.10.10.0/24"],
            "machines": [{
                "id": "server-01",
                "hostname": "web-server",
                "ip": "10.10.10.5",
                "os": "Linux",
                "services": [
                    {"port": 22, "protocol": "tcp", "service": "ssh", "version": "OpenSSH", "state": "open"},
                    {"port": 80, "protocol": "tcp", "service": "http", "version": "nginx", "state": "open"},
                    {"port": 443, "protocol": "tcp", "service": "https", "version": "TLS", "state": "closed"},
                    {"port": 3306, "protocol": "tcp", "service": "mysql", "version": "MySQL", "state": "filtered"}
                ]
            }]
        },
        "users": [
            {"username": "operator", "groups": ["audit"], "home": "/home/operator", "shell": "/bin/bash"},
            {"username": "admin", "groups": ["admins"], "home": "/home/admin", "shell": "/bin/bash"}
        ],
        "filesystem": [
            {"path": "/", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""}
        ],
        "processes": [
            {"pid": 1, "user": "root", "name": "init", "state": "running"},
            {"pid": 412, "user": "root", "name": "sshd", "state": "running"},
            {"pid": 588, "user": "www-data", "name": "nginx", "state": "running"}
        ],
        "rooms": [
            {"id": "server-room", "name": "Sala de servidores", "port": 22, "unlocked": True},
            {"id": "database-room", "name": "Sala da base de dados", "port": 3306, "unlocked": False}
        ],
        "mission": {
            "id": "MISSION-01",
            "title": "Reconhecimento e investigação",
            "objective": "Identificar os serviços do servidor e investigar o serviço Web.",
            "status": "active",
            "completed": []
        }
    }


def validate_world(spec: Any, require_operator_home: bool = False) -> dict[str, Any]:
    """Valida e normaliza a especificação gerada pela IA antes de a guardar.

    require_operator_home=True é usado pelo World Builder; mundos de teste e
    o mundo predefinido podem continuar a começar apenas com a raiz.
    """
    if not isinstance(spec, dict):
        raise ValueError("A IA não devolveu um objecto de mundo válido.")
    network = spec.get("network")
    if not isinstance(network, dict) or not isinstance(network.get("machines"), list):
        raise ValueError("O mundo precisa de uma rede com uma lista de máquinas.")
    machines = network["machines"][:MAX_MACHINES]
    if not machines:
        raise ValueError("O mundo tem de conter pelo menos uma máquina.")
    raw_subnets = network.get("subnets") or []
    if not isinstance(raw_subnets, list) or not raw_subnets:
        raise ValueError("O laboratório tem de declarar pelo menos uma sub-rede privada ou de documentação.")
    clean_subnets = []
    for subnet in raw_subnets[:32]:
        try:
            parsed_subnet = ipaddress.ip_network(str(subnet), strict=False)
        except ValueError:
            raise ValueError(f"Sub-rede inválida: {subnet}")
        if not any(
            parsed_subnet.version == allowed.version and parsed_subnet.subnet_of(allowed)
            for allowed in _ALLOWED_LAB_NETWORKS
        ):
            raise ValueError(f"A sub-rede {subnet} não pertence a uma faixa privada/de documentação permitida.")
        clean_subnets.append(str(parsed_subnet))

    clean_machines = []
    seen_ids = set()
    for index, machine in enumerate(machines):
        if not isinstance(machine, dict):
            continue
        machine_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(machine.get("id") or f"machine-{index+1}"))[:48]
        if not machine_id or machine_id in seen_ids:
            raise ValueError("Identificadores de máquinas inválidos ou repetidos.")
        seen_ids.add(machine_id)
        try:
            ip = str(ipaddress.ip_address(str(machine.get("ip", ""))))
        except ValueError:
            raise ValueError(f"Endereço IP inválido na máquina {machine_id}.")
        if not _is_allowed_lab_ip(ip):
            raise ValueError(f"O IP {ip} não pertence a uma faixa privada/de documentação permitida.")
        parsed_ip = ipaddress.ip_address(ip)
        if not any(parsed_ip.version == ipaddress.ip_network(net).version and parsed_ip in ipaddress.ip_network(net) for net in clean_subnets):
            raise ValueError(f"O IP {ip} não pertence a nenhuma sub-rede declarada no laboratório.")
        services = []
        for service in (machine.get("services") or [])[:MAX_SERVICES_PER_MACHINE]:
            if not isinstance(service, dict):
                continue
            port = int(service.get("port", 0))
            if not 1 <= port <= 65535:
                raise ValueError(f"Porta inválida na máquina {machine_id}.")
            state = str(service.get("state", "closed")).lower()
            if state not in {"open", "closed", "filtered"}:
                state = "closed"
            protocol = str(service.get("protocol", "tcp")).lower()
            if protocol not in {"tcp", "udp"}:
                protocol = "tcp"
            services.append({
                "port": port, "protocol": protocol,
                "service": str(service.get("service", "unknown"))[:64],
                "version": str(service.get("version", "unknown"))[:80],
                "state": state
            })
        clean_machines.append({
            "id": machine_id,
            "hostname": str(machine.get("hostname") or machine_id)[:80],
            "ip": ip,
            "os": str(machine.get("os") or "Linux")[:80],
            "services": services
        })
    if not clean_machines:
        raise ValueError("Não foi possível validar nenhuma máquina.")
    service_ports = [
        service["port"]
        for machine in clean_machines
        for service in machine["services"]
    ]
    if len(service_ports) != 4:
        raise ValueError("O renderer CYBER LAB 3D exige exactamente quatro serviços virtuais.")
    if len(set(service_ports)) != 4:
        raise ValueError("Cada serviço virtual tem de usar uma porta única.")

    files = []
    seen_paths = set()
    raw_files = spec.get("filesystem") or []
    if not isinstance(raw_files, list):
        raise ValueError("O filesystem tem de ser uma lista.")
    for entry in raw_files[:MAX_FILES]:
        if not isinstance(entry, dict):
            continue
        raw_path = str(entry.get("path", ""))
        if (not raw_path.startswith("/") or "\x00" in raw_path
                or ".." in raw_path.split("/") or len(raw_path) > 240):
            raise ValueError("O filesystem contém um caminho absoluto inválido.")
        path = posixpath.normpath("/" + raw_path.lstrip("/"))
        if path in seen_paths:
            raise ValueError(f"Caminho repetido no filesystem: {path}")
        seen_paths.add(path)
        kind = "directory" if entry.get("type") == "directory" else "file"
        mode = str(entry.get("mode") or ("0755" if kind == "directory" else "0644"))
        if not re.fullmatch(r"[0-7]{3,4}", mode):
            raise ValueError(f"Permissões inválidas no caminho {path}.")
        files.append({
            "path": path,
            "type": kind,
            "owner": str(entry.get("owner") or "root")[:64],
            "group": str(entry.get("group") or "root")[:64],
            "mode": mode,
            "content": str(entry.get("content") or "")[:MAX_TEXT]
        })
    paths = {f["path"] for f in files}
    # A raiz é um invariante estrutural de qualquer filesystem Linux.
    # O motor acrescenta apenas esta entrada mínima se a IA a omitir.
    if "/" not in paths:
        files.insert(0, {
            "path": "/", "type": "directory", "owner": "root",
            "group": "root", "mode": "0755", "content": ""
        })
        paths.add("/")
    entries_by_path = {entry["path"]: entry for entry in files}
    for entry in files:
        if entry["path"] == "/":
            if entry["type"] != "directory":
                raise ValueError("A raiz '/' tem de ser um directório.")
            continue
        parent = posixpath.dirname(entry["path"]) or "/"
        parent_entry = entries_by_path.get(parent)
        if not parent_entry or parent_entry["type"] != "directory":
            raise ValueError(f"O directório pai '{parent}' não existe no filesystem.")

    users = []
    for user in (spec.get("users") or [])[:128]:
        if isinstance(user, dict) and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", str(user.get("username", ""))):
            users.append({
                "username": user["username"],
                "groups": [str(g)[:64] for g in (user.get("groups") or [])[:16]],
                "home": str(user.get("home") or f"/home/{user['username']}")[:240],
                "shell": str(user.get("shell") or "/bin/bash")[:80]
            })
    if not any(user["username"] == "operator" for user in users):
        users.append({"username": "operator", "groups": ["audit"], "home": "/home/operator", "shell": "/bin/bash"})
    if require_operator_home:
        operator = next(user for user in users if user["username"] == "operator")
        home_entry = entries_by_path.get(posixpath.normpath(operator["home"]))
        if not home_entry or home_entry["type"] != "directory":
            raise ValueError("A home do utilizador operator tem de existir como directório no filesystem.")
    
    processes = []
    for i, proc in enumerate((spec.get("processes") or [])[:256]):
        if isinstance(proc, dict):
            processes.append({
                "pid": int(proc.get("pid") or i + 100),
                "user": str(proc.get("user") or "root")[:64],
                "name": str(proc.get("name") or "process")[:80],
                "state": str(proc.get("state") or "running")[:24]
            })

    all_ports = [service["port"] for machine in clean_machines for service in machine["services"]]
    clean_rooms = []
    for index, room in enumerate((spec.get("rooms") or [])[:64]):
        if not isinstance(room, dict):
            continue
        room_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(room.get("id") or f"room-{index+1}"))[:48]
        room_port = int(room.get("port") or (all_ports[index] if index < len(all_ports) else 0))
        if room_port not in all_ports or any(existing["port"] == room_port for existing in clean_rooms):
            continue
        clean_rooms.append({
            "id": room_id,
            "name": str(room.get("name") or room_id)[:100],
            "port": room_port,
            "unlocked": bool(room.get("unlocked", False)) and any(
                service["port"] == room_port and service["state"] == "open"
                for machine in clean_machines
                for service in machine["services"]
            )
        })
    for index, port in enumerate(all_ports):
        if not any(room["port"] == port for room in clean_rooms):
            clean_rooms.append({"id": f"room-port-{port}", "name": f"Sala do serviço {port}", "port": port, "unlocked": False})

    mission = spec.get("mission") if isinstance(spec.get("mission"), dict) else {}
    briefing = mission.get("briefing") if isinstance(mission.get("briefing"), dict) else {}
    actual_ips = [machine["ip"] for machine in clean_machines]
    actual_subnets = clean_subnets
    # O briefing nunca pode divergir dos alvos que existem realmente no mundo.
    briefing = {
        "situation": str(briefing.get("situation") or spec.get("description") or "Investiga o laboratório virtual.")[:700],
        "target_ips": actual_ips,
        "primary_target_ip": actual_ips[0],
        "scope": actual_subnets,
        "starting_point": str(briefing.get("starting_point") or "Terminal Kali do laboratório virtual.")[:300],
        "known_information": [str(x)[:300] for x in (briefing.get("known_information") or [])[:12]],
        "tasks": [str(x)[:300] for x in (briefing.get("tasks") or [str(mission.get("objective") or "Identificar os serviços do alvo.")])[:12]],
        "success_criteria": [str(x)[:300] for x in (briefing.get("success_criteria") or ["Concluir os objectivos da missão e confirmar as descobertas no terminal."])[:8]]
    }
    mission_clean = {
        "id": str(mission.get("id") or "MISSION-01")[:64],
        "title": str(mission.get("title") or "Exploração")[:160],
        "objective": str(mission.get("objective") or "Investigar o ambiente virtual.")[:1000],
        "status": str(mission.get("status") or "active")[:24],
        "completed": mission.get("completed") if isinstance(mission.get("completed"), list) else [],
        "briefing": briefing
    }

    clean = {
        "world_id": re.sub(r"[^A-Za-z0-9_-]", "", str(spec.get("world_id") or "LAB-" + uuid.uuid4().hex[:8].upper()))[:48],
        "name": str(spec.get("name") or "Cyber Lab")[:100],
        "hostname": str(spec.get("hostname") or "cyberlab")[:63],
        "installed_software": [str(x)[:100] for x in (spec.get("installed_software") or [])[:500]],
        "environment": {str(k)[:128]: str(v)[:2000] for k, v in (spec.get("environment") or {}).items() if isinstance(k, str)} if isinstance(spec.get("environment"), dict) else {},
        "difficulty": str(spec.get("difficulty") or "intermediate")[:24],
        "description": str(spec.get("description") or "")[:1000],
        "network": {
            "subnets": clean_subnets,
            "machines": clean_machines
        },
        "users": users,
        "filesystem": files,
        "processes": processes,
        "rooms": clean_rooms,
        "mission": mission_clean
    }
    return clean


class WorldStore:
    """Persistência SQLite do mundo e do respectivo estado mutável."""
    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(str(self.database_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS worlds (
                    world_id TEXT PRIMARY KEY,
                    spec_json TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
            """)

    def save(self, spec: dict[str, Any], state: dict[str, Any] | None = None):
        spec = validate_world(spec)
        state = state or {"current_directory": "/", "current_user": "operator", "discovered": [], "history": [], "terminal_memory": []}
        now = _now()
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO worlds(world_id,spec_json,state_json,created_at,updated_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(world_id) DO UPDATE SET
                    spec_json=excluded.spec_json,
                    state_json=excluded.state_json,
                    updated_at=excluded.updated_at
            """, (spec["world_id"], json.dumps(spec, ensure_ascii=False), json.dumps(state, ensure_ascii=False), now, now))
        return self.get(spec["world_id"])

    def get(self, world_id: str = DEFAULT_WORLD_ID):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM worlds WHERE world_id=?", (world_id,)).fetchone()
        if not row:
            return None
        return {
            "world": json.loads(row["spec_json"]),
            "state": json.loads(row["state_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"]
        }

    def get_or_create_default(self):
        current = self.get(DEFAULT_WORLD_ID)
        if current:
            return current
        return self.save(default_world())

    def update_state(self, world_id: str, state: dict[str, Any]):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE worlds SET state_json=?, updated_at=? WHERE world_id=?",
                (json.dumps(state, ensure_ascii=False), _now(), world_id)
            )
            if cur.rowcount != 1:
                raise KeyError("Mundo não encontrado.")
        return self.get(world_id)

    def list_worlds(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT world_id,spec_json,created_at,updated_at FROM worlds ORDER BY updated_at DESC").fetchall()
        return [{
            "world_id": r["world_id"],
            "name": json.loads(r["spec_json"]).get("name", r["world_id"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"]
        } for r in rows]
