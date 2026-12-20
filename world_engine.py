"""Estado persistente e validação do mundo virtual do CYBER LAB.

Este módulo nunca executa comandos do sistema anfitrião. Toda a actividade
ocorre num sistema de ficheiros, rede e inventário virtuais guardados em SQLite.
"""
from __future__ import annotations

import ipaddress
import json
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


def _now() -> int:
    return int(time.time())



def ensure_linux_filesystem(world: dict[str, Any]) -> bool:
    """Migra mundos antigos e garante uma hierarquia Linux inicial coerente.

    Só acrescenta entradas em falta: nunca substitui ficheiros, conteúdos,
    permissões ou alterações já feitas pelo jogador/World Builder.
    """
    filesystem = world.setdefault("filesystem", [])
    by_path = {entry.get("path"): entry for entry in filesystem if isinstance(entry, dict)}
    changed = False

    directories = [
        ("/", "root", "root", "0755"),
        ("/bin", "root", "root", "0755"), ("/boot", "root", "root", "0755"),
        ("/dev", "root", "root", "0755"), ("/etc", "root", "root", "0755"),
        ("/home", "root", "root", "0755"), ("/lib", "root", "root", "0755"),
        ("/lib64", "root", "root", "0755"), ("/media", "root", "root", "0755"),
        ("/mnt", "root", "root", "0755"), ("/opt", "root", "root", "0755"),
        ("/proc", "root", "root", "0555"), ("/root", "root", "root", "0700"),
        ("/run", "root", "root", "0755"), ("/sbin", "root", "root", "0755"),
        ("/srv", "root", "root", "0755"), ("/sys", "root", "root", "0555"),
        ("/tmp", "root", "root", "1777"), ("/usr", "root", "root", "0755"),
        ("/usr/bin", "root", "root", "0755"), ("/usr/sbin", "root", "root", "0755"),
        ("/usr/local", "root", "root", "0755"),
        ("/usr/local/bin", "root", "root", "0755"),
        ("/usr/local/sbin", "root", "root", "0755"),
        ("/var", "root", "root", "0755"), ("/var/cache", "root", "root", "0755"),
        ("/var/log", "root", "root", "0755"), ("/var/tmp", "root", "root", "1777")
    ]
    users = world.get("users", [])
    operator = next((u for u in users if u.get("username") == "operator"), None)
    if operator is None:
        operator = {"username": "operator", "groups": ["audit"], "home": "/home/operator", "shell": "/bin/bash"}
        users.append(operator)
        world["users"] = users

    for user in users:
        if not isinstance(user, dict):
            continue
        home = str(user.get("home") or ("/home/" + str(user.get("username", "operator"))))
        username = str(user.get("username", "operator"))
        group = str((user.get("groups") or [username])[0])
        directories.append((home, username, group, "0750"))

    home = str(operator.get("home") or "/home/operator")
    if home == "/home/operator":
        for name in ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Public", "Templates", "Videos", "projects"):
            directories.append((home.rstrip("/") + "/" + name, "operator", "audit", "0755"))

    for path, owner, group, mode in directories:
        if path not in by_path:
            entry = {"path": path, "type": "directory", "owner": owner, "group": group, "mode": mode, "content": ""}
            filesystem.append(entry)
            by_path[path] = entry
            changed = True

    machine_lines = ["127.0.0.1 localhost"]
    for machine in world.get("network", {}).get("machines", []):
        ip = str(machine.get("ip", "")).strip()
        hostname = str(machine.get("hostname", "")).strip()
        if ip and hostname:
            machine_lines.append(ip + " " + hostname)

    generated_files = {
        "/etc/os-release": 'NAME="CyberLab Linux"\\nPRETTY_NAME="CyberLab Linux Virtual Environment"\\nID=cyberlab\\nVERSION_ID="1.0"\\n',
        "/etc/hostname": "cyberlab\\n",
        "/etc/hosts": "\\n".join(machine_lines) + "\\n",
        "/home/operator/.bashrc": "# CyberLab virtual shell profile\\nexport HOME=/home/operator\\nexport USER=operator\\nexport SHELL=/bin/bash\\n",
        "/home/operator/.profile": "# Loaded by the virtual login shell\\n",
        "/home/operator/README.txt": "Bem-vindo ao computador Linux virtual do CYBER LAB.\\nExplora o sistema de ficheiros e usa help para consultar os comandos disponíveis.\\n",
        "/var/log/README": "Registos do sistema virtual CYBER LAB.\\n"
    }
    for path, content in generated_files.items():
        if path not in by_path:
            parent = str(Path(path).parent).replace("\\\\", "/")
            if parent not in by_path:
                continue
            owner = "operator" if path.startswith("/home/operator/") else "root"
            group = "audit" if owner == "operator" else "root"
            entry = {"path": path, "type": "file", "owner": owner, "group": group, "mode": "0644", "content": content}
            filesystem.append(entry)
            by_path[path] = entry
            changed = True

    return changed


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
            {"path": "/", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "audit", "mode": "0750", "content": ""},
            {"path": "/home/admin", "type": "directory", "owner": "admin", "group": "admins", "mode": "0750", "content": ""},
            {"path": "/var", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/var/www", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/var/www/html", "type": "directory", "owner": "www-data", "group": "www-data", "mode": "0755", "content": ""},
            {"path": "/var/www/html/index.html", "type": "file", "owner": "www-data", "group": "www-data", "mode": "0644", "content": "<h1>Cyber Lab training portal</h1>"},
            {"path": "/etc", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/etc/hostname", "type": "file", "owner": "root", "group": "root", "mode": "0644", "content": "web-server\n"},
            {"path": "/root", "type": "directory", "owner": "root", "group": "root", "mode": "0700", "content": ""},
            {"path": "/tmp", "type": "directory", "owner": "root", "group": "root", "mode": "1777", "content": ""}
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


def validate_world(spec: Any) -> dict[str, Any]:
    """Valida e normaliza a especificação gerada pela IA antes de a guardar."""
    if not isinstance(spec, dict):
        raise ValueError("A IA não devolveu um objecto de mundo válido.")
    network = spec.get("network")
    if not isinstance(network, dict) or not isinstance(network.get("machines"), list):
        raise ValueError("O mundo precisa de uma rede com uma lista de máquinas.")
    machines = network["machines"][:MAX_MACHINES]
    if not machines:
        raise ValueError("O mundo tem de conter pelo menos uma máquina.")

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
    for entry in (spec.get("filesystem") or [])[:MAX_FILES]:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path", ""))
        if not path.startswith("/") or ".." in Path(path).parts or len(path) > 240:
            continue
        kind = "directory" if entry.get("type") == "directory" else "file"
        files.append({
            "path": str(Path(path)),
            "type": kind,
            "owner": str(entry.get("owner") or "root")[:64],
            "group": str(entry.get("group") or "root")[:64],
            "mode": str(entry.get("mode") or ("0755" if kind == "directory" else "0644"))[:4],
            "content": str(entry.get("content") or "")[:MAX_TEXT]
        })
    paths = {f["path"] for f in files}
    required_dirs = [
        ("/", "root", "root", "0755"),
        ("/home", "root", "root", "0755"),
        ("/home/operator", "operator", "audit", "0750"),
        ("/tmp", "root", "root", "1777")
    ]
    for required_path, owner, group, mode in required_dirs:
        if required_path not in paths:
            files.append({"path": required_path, "type": "directory", "owner": owner, "group": group, "mode": mode, "content": ""})
            paths.add(required_path)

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
    actual_subnets = [str(x)[:64] for x in (network.get("subnets") or [])[:32]]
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
        "difficulty": str(spec.get("difficulty") or "intermediate")[:24],
        "description": str(spec.get("description") or "")[:1000],
        "network": {
            "subnets": [str(x)[:64] for x in (network.get("subnets") or [])[:32]],
            "machines": clean_machines
        },
        "users": users,
        "filesystem": files,
        "processes": processes,
        "rooms": clean_rooms,
        "mission": mission_clean
    }
    ensure_linux_filesystem(clean)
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
        state = state or {"current_directory": "/home/operator", "current_user": "operator", "discovered": [], "history": []}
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
