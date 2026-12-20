"""Validação e aplicação de operações do terminal virtual.

Nenhuma função deste módulo chama subprocessos, shell ou comandos do sistema anfitrião.
"""
import posixpath
import re
from typing import Any


ALLOWED_OPERATIONS = {
    "create_directory", "create_file", "write_file", "delete_path",
    "change_directory", "chmod", "set_service_state", "set_room_state", "record_discovery", "unlock_service", "set_processes", "create_user", "set_hostname", "bootstrap_filesystem", "set_environment", "set_installed_software"
}


def virtual_path(path: str, cwd: str) -> str:
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("Caminho virtual inválido.")
    # Caminhos relativos como .. fazem parte do comportamento normal de uma shell.
    # normpath resolve-os dentro do filesystem virtual, sem acesso ao host.
    combined = path if path.startswith("/") else posixpath.join(cwd, path)
    result = posixpath.normpath("/" + combined.lstrip("/"))
    if not result.startswith("/") or len(result) > 240:
        raise ValueError("Caminho virtual fora dos limites.")
    return result


def _find_entry(filesystem: list[dict[str, Any]], path: str):
    return next((entry for entry in filesystem if entry.get("path") == path), None)


def _require_parent(filesystem: list[dict[str, Any]], path: str):
    parent = posixpath.dirname(path) or "/"
    entry = _find_entry(filesystem, parent)
    if not entry or entry.get("type") != "directory":
        raise ValueError(f"O directório pai '{parent}' não existe.")


def _permission_bits(entry: dict[str, Any], user: str, world: dict[str, Any]) -> int:
    if user == "root":
        return 7
    try:
        mode = int(str(entry.get("mode", "0000")), 8)
    except ValueError:
        return 0
    account = next((u for u in world.get("users", []) if u.get("username") == user), {})
    groups = set(account.get("groups", []))
    if entry.get("owner") == user:
        return (mode >> 6) & 7
    if entry.get("group") in groups:
        return (mode >> 3) & 7
    return mode & 7


def _can_write(world: dict[str, Any], path: str, user: str, existing=None) -> bool:
    if user == "root":
        return True
    target = existing or _find_entry(world.get("filesystem", []), posixpath.dirname(path) or "/")
    bits = _permission_bits(target, user, world) if target else 0
    return bool(bits & 2) and (existing is not None or bool(bits & 1))


def _can_enter(entry: dict[str, Any], user: str, world: dict[str, Any]) -> bool:
    return bool(_permission_bits(entry, user, world) & 1)


def apply_operations(world: dict[str, Any], state: dict[str, Any], operations: Any):
    """Aplica apenas operações permitidas e devolve (novo estado, erros)."""
    if not isinstance(operations, list):
        return state, ["A lista de operações da IA é inválida."]
    if len(operations) > 100:
        return state, ["Limite de 100 operações por comando excedido; nenhuma operação foi aplicada."]
    filesystem = world.setdefault("filesystem", [])
    current_user = str(state.get("current_user", "operator"))
    cwd = str(state.get("current_directory", "/"))
    errors = []

    for op in operations[:100]:
        if not isinstance(op, dict):
            errors.append("Operação ignorada: formato inválido.")
            continue
        kind = op.get("type")
        if kind not in ALLOWED_OPERATIONS:
            errors.append("Operação ignorada: tipo não permitido.")
            continue
        try:
            if kind in {"create_directory", "create_file", "write_file", "delete_path", "change_directory", "chmod"}:
                path = virtual_path(op.get("path", ""), cwd)
                existing = _find_entry(filesystem, path)

                if kind == "change_directory":
                    if not existing or existing.get("type") != "directory":
                        raise ValueError(f"cd: '{path}': directório inexistente.")
                    if not _can_enter(existing, current_user, world):
                        raise ValueError(f"cd: '{path}': permissão negada.")
                    state["current_directory"] = path
                    cwd = path
                    continue

                if kind == "create_directory":
                    if existing:
                        raise ValueError(f"mkdir: '{path}': já existe.")
                    _require_parent(filesystem, path)
                    if not _can_write(world, path, current_user):
                        raise ValueError("Permissão negada.")
                    filesystem.append({"path": path, "type": "directory", "owner": current_user, "group": current_user, "mode": "0755", "content": ""})
                    continue

                if kind == "create_file":
                    if existing:
                        raise ValueError(f"touch: '{path}': já existe.")
                    _require_parent(filesystem, path)
                    if not _can_write(world, path, current_user):
                        raise ValueError("Permissão negada.")
                    filesystem.append({"path": path, "type": "file", "owner": current_user, "group": current_user, "mode": "0644", "content": str(op.get("content", ""))[:100000]})
                    continue

                if kind == "write_file":
                    if not existing or existing.get("type") != "file":
                        raise ValueError(f"Ficheiro inexistente: {path}")
                    if not _can_write(world, path, current_user, existing):
                        raise ValueError("Permissão negada.")
                    existing["content"] = str(op.get("content", ""))[:100000]
                    continue

                if kind == "delete_path":
                    operator_home = next((u.get("home", "/home/operator") for u in world.get("users", []) if u.get("username") == "operator"), "/home/operator")
                    if path in {"/", "/home", operator_home, "/tmp"} or not existing:
                        raise ValueError(f"Não é possível remover '{path}'.")
                    if not _can_write(world, path, current_user):
                        raise ValueError("Permissão negada.")
                    prefix = path.rstrip("/") + "/"
                    filesystem[:] = [entry for entry in filesystem if entry.get("path") != path and not entry.get("path", "").startswith(prefix)]
                    if state.get("current_directory") == path or str(state.get("current_directory", "")).startswith(prefix):
                        state["current_directory"] = operator_home if _find_entry(filesystem, operator_home) else "/"
                    continue

                if kind == "chmod":
                    if not existing:
                        raise ValueError(f"chmod: '{path}': ficheiro inexistente.")
                    if current_user != "root" and existing.get("owner") != current_user:
                        raise ValueError("Permissão negada.")
                    mode = str(op.get("mode", ""))
                    if not re.fullmatch(r"[0-7]{3,4}", mode):
                        raise ValueError("Modo chmod inválido; usa permissões octais como 0644 ou 0755.")
                    existing["mode"] = mode
                    continue

            if kind == "bootstrap_filesystem":
                if state.get("history") or state.get("filesystem_bootstrapped"):
                    raise ValueError("O bootstrap inicial do sistema já foi utilizado.")
                if any(entry.get("path") != "/" for entry in filesystem):
                    raise ValueError("O bootstrap só é permitido quando o filesystem contém apenas '/'.")
                entries = op.get("entries", [])
                if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
                    raise ValueError("Estrutura inicial inválida.")
                prepared = []
                incoming_paths = set()
                for item in entries:
                    if not isinstance(item, dict):
                        raise ValueError("Entrada inicial inválida.")
                    path = str(item.get("path", ""))
                    if not path.startswith("/") or "\x00" in path or ".." in path.split("/") or len(path) > 240:
                        raise ValueError("Caminho inicial inválido.")
                    path = posixpath.normpath("/" + path.lstrip("/"))
                    if path == "/":
                        continue
                    if path in incoming_paths:
                        raise ValueError("Caminho inicial repetido: " + path)
                    incoming_paths.add(path)
                    kind_entry = "directory" if item.get("type") == "directory" else "file"
                    mode = str(item.get("mode", "0755" if kind_entry == "directory" else "0644"))
                    if not re.fullmatch(r"[0-7]{3,4}", mode):
                        raise ValueError("Permissões iniciais inválidas: " + path)
                    prepared.append((path, kind_entry, item, mode))
                # Ordenar por profundidade torna o bootstrap independente da ordem
                # em que o modelo devolve as entradas. Validar tudo antes de mutar
                # o filesystem evita instalações iniciais parcialmente aplicadas.
                prepared.sort(key=lambda row: (row[0].count("/"), row[0]))
                planned = {entry.get("path"): entry.get("type") for entry in filesystem}
                for path, kind_entry, item, mode in prepared:
                    if path in planned:
                        raise ValueError("Caminho inicial já existente: " + path)
                    parent_path = posixpath.dirname(path) or "/"
                    if planned.get(parent_path) != "directory":
                        raise ValueError("Directório pai inicial inexistente: " + path)
                    planned[path] = kind_entry
                for path, kind_entry, item, mode in prepared:
                    filesystem.append({
                        "path": path, "type": kind_entry,
                        "owner": str(item.get("owner", "root"))[:64],
                        "group": str(item.get("group", "root"))[:64],
                        "mode": mode,
                        "content": str(item.get("content", ""))[:100000]
                    })
                state["filesystem_bootstrapped"] = True
            if kind == "set_processes":
                if current_user != "root":
                    raise ValueError("É necessário root para alterar processos do sistema.")
                processes = op.get("processes", [])
                if not isinstance(processes, list) or len(processes) > 256:
                    raise ValueError("Lista de processos inválida.")
                world["processes"] = [
                    {"pid": int(p.get("pid", i + 100)), "user": str(p.get("user", "root"))[:64],
                     "name": str(p.get("name", "process"))[:80], "state": str(p.get("state", "running"))[:24]}
                    for i, p in enumerate(processes) if isinstance(p, dict)
                ]
            if kind == "create_user":
                username = str(op.get("username", ""))
                if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username):
                    raise ValueError("Nome de utilizador inválido.")
                if current_user != "root":
                    raise ValueError("É necessário root para criar utilizadores.")
                users = world.setdefault("users", [])
                if any(u.get("username") == username for u in users):
                    raise ValueError(f"useradd: utilizador '{username}' já existe.")
                users.append({"username": username, "groups": [str(g)[:64] for g in op.get("groups", ["users"])[:16]],
                              "home": str(op.get("home") or "/home/" + username)[:240],
                              "shell": str(op.get("shell") or "/bin/bash")[:80]})
            if kind == "set_environment":
                key = str(op.get("key", ""))
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key):
                    raise ValueError("Nome de variável inválido.")
                environment = world.setdefault("environment", {})
                if op.get("delete"):
                    environment.pop(key, None)
                else:
                    environment[key] = str(op.get("value", ""))[:2000]
            if kind == "set_installed_software":
                if current_user != "root":
                    raise ValueError("É necessário root para alterar software instalado.")
                packages = op.get("packages", [])
                if not isinstance(packages, list) or len(packages) > 500:
                    raise ValueError("Lista de software inválida.")
                world["installed_software"] = [str(x)[:100] for x in packages]
            if kind == "set_hostname":
                hostname = str(op.get("hostname", ""))
                if current_user != "root":
                    raise ValueError("É necessário root para alterar o hostname.")
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", hostname):
                    raise ValueError("Hostname inválido.")
                world["hostname"] = hostname
            if kind == "set_service_state":
                if current_user != "root":
                    raise ValueError("É necessário root para alterar serviços.")
                port = int(op.get("port", 0))
                new_state = str(op.get("state", ""))
                if new_state not in {"open", "closed", "filtered"}:
                    raise ValueError("Estado de serviço inválido.")
                found = False
                for machine in world.get("network", {}).get("machines", []):
                    for service in machine.get("services", []):
                        if int(service.get("port", -1)) == port:
                            service["state"] = new_state
                            found = True
                if not found:
                    raise ValueError(f"Serviço na porta {port} não existe neste mundo.")

            if kind == "set_room_state":
                port = int(op.get("port", 0))
                unlocked = bool(op.get("unlocked", False))
                service_states = [
                    str(service.get("state", "closed"))
                    for machine in world.get("network", {}).get("machines", [])
                    for service in machine.get("services", [])
                    if int(service.get("port", -1)) == port
                ]
                if not service_states:
                    raise ValueError(f"Serviço na porta {port} não existe neste mundo.")
                if unlocked and "open" not in service_states:
                    raise ValueError(f"A porta {port} não pode ser aberta: serviço não está open.")
                if unlocked and port not in state.get("discovered", []):
                    raise ValueError(f"A porta {port} ainda não foi descoberta. Faz primeiro um scan no terminal.")
                room = next((r for r in world.get("rooms", []) if int(r.get("port", -1)) == port), None)
                if room is None:
                    raise ValueError(f"Não existe sala associada à porta {port}.")
                room["unlocked"] = unlocked
            if kind == "record_discovery":
                port = int(op.get("port", 0))
                exists = any(
                    int(service.get("port", -1)) == port
                    for machine in world.get("network", {}).get("machines", [])
                    for service in machine.get("services", [])
                )
                if not exists:
                    raise ValueError(f"Serviço na porta {port} não existe neste mundo.")
                discovered = state.setdefault("discovered", [])
                if port not in discovered:
                    discovered.append(port)
            if kind == "unlock_service":
                port = int(op.get("port", 0))
                code = str(op.get("code", "")).strip()
                if not code or len(code) > 120:
                    raise ValueError("Código de acesso inválido.")
                accessible_match = False
                for entry in world.get("filesystem", []):
                    if entry.get("type") != "file" or not re.search(
                        r"(?<![A-Za-z0-9_-])" + re.escape(code) + r"(?![A-Za-z0-9_-])",
                        str(entry.get("content", ""))
                    ):
                        continue
                    readable = bool(_permission_bits(entry, current_user, world) & 4)
                    if readable:
                        accessible_match = True
                        break
                if not accessible_match:
                    raise ValueError("Código inválido ou não encontrado num ficheiro legível.")
                target_service = None
                for machine in world.get("network", {}).get("machines", []):
                    for service in machine.get("services", []):
                        if int(service.get("port", -1)) == port:
                            target_service = service
                            break
                if target_service is None:
                    raise ValueError(f"Serviço na porta {port} não existe neste mundo.")
                target_service["state"] = "open"
                room = next((r for r in world.get("rooms", []) if int(r.get("port", -1)) == port), None)
                if room is not None:
                    room["unlocked"] = True
        except (ValueError, TypeError) as exc:
            errors.append(str(exc))

    # A revisão é incrementada uma única vez pelo servidor após comparar
    # o estado anterior e posterior da operação completa.
    return state, errors
