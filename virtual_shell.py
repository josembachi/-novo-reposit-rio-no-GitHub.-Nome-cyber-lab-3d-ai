"""Interpretador determinístico de uma shell Linux virtual.

Não invoca shell, subprocessos, executáveis nem ficheiros do anfitrião.
Todo o acesso é feito aos objectos world/state guardados pelo CYBER LAB.
"""
from __future__ import annotations

import fnmatch
import posixpath
import shlex
import socket
from typing import Any

from terminal_engine import apply_operations

INSTALLED_COMMANDS = {
    "pwd", "whoami", "id", "hostname", "uname", "echo", "printf", "true",
    "false", "clear", "ls", "cat", "touch", "mkdir", "rm", "rmdir", "cd",
    "chmod", "head", "tail", "wc", "grep", "find", "stat", "file", "ps",
    "ip", "ifconfig", "ping", "nmap", "ss", "netstat", "history", "which",
    "help", "env", "date", "df", "du", "sleep", "sudo", "man", "open", "unlock",
    "tree", "groups", "free", "mount"
}
MAX_COMMAND_LENGTH = 500
MAX_PIPE_STAGES = 8
MAX_OUTPUT = 12000


class ShellSyntaxError(ValueError):
    pass


def _path(value: str, cwd: str, state: dict[str, Any]) -> str:
    if value == "~":
        value = "/home/" + str(state.get("current_user", "operator"))
    elif value.startswith("~/"):
        value = "/home/" + str(state.get("current_user", "operator")) + value[1:]
    result = posixpath.normpath(value if value.startswith("/") else posixpath.join(cwd, value))
    if not result.startswith("/"):
        result = "/" + result
    if len(result) > 240:
        raise ValueError("File name too long")
    return result


def _entry(world: dict[str, Any], path: str):
    return next((x for x in world.get("filesystem", []) if x.get("path") == path), None)


def _mode_bits(entry: dict[str, Any], user: str, world: dict[str, Any]) -> int:
    mode = str(entry.get("mode", "0644"))
    try:
        numeric = int(mode, 8)
    except (TypeError, ValueError):
        numeric = 0
    if user == "root":
        return 7
    users = {u.get("username"): u for u in world.get("users", []) if isinstance(u, dict)}
    groups = set(users.get(user, {}).get("groups", []))
    if entry.get("owner") == user:
        return (numeric >> 6) & 7
    if entry.get("group") in groups:
        return (numeric >> 3) & 7
    return numeric & 7


def _read_file(world: dict[str, Any], path: str, user: str) -> str:
    entry = _entry(world, path)
    if not entry:
        raise FileNotFoundError(path)
    if entry.get("type") != "file":
        raise IsADirectoryError(path)
    if not (_mode_bits(entry, user, world) & 4):
        raise PermissionError(path)
    return str(entry.get("content", ""))


def _write_file(world: dict[str, Any], path: str, content: str, user: str, append: bool = False):
    entry = _entry(world, path)
    if entry:
        if entry.get("type") != "file":
            raise IsADirectoryError(path)
        if user != "root" and entry.get("owner") != user and not (_mode_bits(entry, user, world) & 2):
            raise PermissionError(path)
        entry["content"] = (str(entry.get("content", "")) if append else "") + content
        return
    parent = _entry(world, posixpath.dirname(path) or "/")
    if not parent or parent.get("type") != "directory":
        raise FileNotFoundError(posixpath.dirname(path))
    if not (_mode_bits(parent, user, world) & 2) or not (_mode_bits(parent, user, world) & 1):
        raise PermissionError(posixpath.dirname(path))
    world.setdefault("filesystem", []).append({
        "path": path, "type": "file", "owner": user, "group": user,
        "mode": "0644", "content": content
    })


def _children(world: dict[str, Any], path: str):
    prefix = path.rstrip("/") + "/"
    found = {}
    for item in world.get("filesystem", []):
        candidate = item.get("path", "")
        if not candidate.startswith(prefix) or candidate == path:
            continue
        rest = candidate[len(prefix):]
        if not rest:
            continue
        name = rest.split("/", 1)[0]
        child = _entry(world, prefix.rstrip("/") + "/" + name)
        if child:
            found[name] = child
    return found


def _require_dir(world: dict[str, Any], path: str):
    item = _entry(world, path)
    if not item:
        raise FileNotFoundError(path)
    if item.get("type") != "directory":
        raise NotADirectoryError(path)
    return item


def _remove(world: dict[str, Any], path: str, recursive: bool, force: bool):
    protected = {"/", "/home", "/home/operator", "/tmp"}
    item = _entry(world, path)
    if not item:
        if force:
            return
        raise FileNotFoundError(path)
    if path in protected:
        raise PermissionError("Operation not permitted")
    descendants = [x for x in world.get("filesystem", []) if x.get("path", "").startswith(path.rstrip("/") + "/")]
    if item.get("type") == "directory" and descendants and not recursive:
        raise OSError("Directory not empty")
    world["filesystem"] = [
        x for x in world.get("filesystem", [])
        if x.get("path") != path and not (recursive and x.get("path", "").startswith(path.rstrip("/") + "/"))
    ]


def _network_host(world: dict[str, Any], target: str):
    for machine in world.get("network", {}).get("machines", []):
        if target in (str(machine.get("ip")), str(machine.get("hostname")), str(machine.get("id"))):
            return machine
    return None


def _tokenize(command: str):
    lexer = shlex.shlex(command, posix=True, punctuation_chars="|;&<>")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise ShellSyntaxError(f"bash: {exc}")
    if any(token in {"|", "||", "&&", ";", ">", ">>", "<"} for token in tokens):
        for index, token in enumerate(tokens):
            if token in {"|", "||", "&&", ";", ">", ">>", "<"}:
                if index == 0 or index == len(tokens) - 1:
                    raise ShellSyntaxError("bash: syntax error near unexpected token")
                if tokens[index - 1] in {"|", "||", "&&", ";", ">", ">>", "<"}:
                    raise ShellSyntaxError("bash: syntax error near unexpected token")
    return tokens


def _split(tokens: list[str], separator: str):
    result, current = [], []
    for token in tokens:
        if token == separator:
            result.append(current)
            current = []
        else:
            current.append(token)
    result.append(current)
    return result


def _run_one(argv: list[str], stdin: str, world: dict[str, Any], state: dict[str, Any]):
    if not argv:
        return "", 0
    name, args = argv[0], argv[1:]
    user = str(state.get("current_user", "operator"))
    cwd = str(state.get("current_directory", "/home/operator"))
    fs = world.setdefault("filesystem", [])

    if name not in INSTALLED_COMMANDS:
        return f"bash: {name}: command not found", 127

    try:
        if name == "pwd":
            return cwd + "\n", 0
        if name == "whoami":
            return user + "\n", 0
        if name == "hostname":
            return str(world.get("name", "cyber-lab")) + "\n", 0
        if name == "id":
            account = next((u for u in world.get("users", []) if u.get("username") == user), {})
            groups = account.get("groups", [])
            return f"uid={0 if user == 'root' else 1000}({user}) gid={0 if user == 'root' else 1000}({user}) groups=" + ",".join(groups or [user]) + "\n", 0
        if name == "uname":
            if "-a" in args:
                return "Linux cyber-lab 6.1.0-virtual #1 SMP PREEMPT_DYNAMIC x86_64 GNU/Linux\n", 0
            return "Linux\n", 0
        if name == "echo":
            return " ".join(args) + "\n", 0
        if name == "printf":
            if not args:
                return "", 0
            fmt = args[0]
            values = iter(args[1:])
            out = fmt
            for value in values:
                out = out.replace("%s", value, 1).replace("%d", value, 1)
            return out.replace(r"\n", "\n").replace(r"\t", "\t"), 0
        if name == "true":
            return "", 0
        if name == "false":
            return "", 1
        if name == "clear":
            return "\x1b[2J\x1b[H", 0
        if name == "cd":
            target = args[0] if args else "~"
            path = _path(target, cwd, state)
            entry = _require_dir(world, path)
            if not (_mode_bits(entry, user, world) & 1):
                raise PermissionError(path)
            state["previous_directory"] = cwd
            state["current_directory"] = path
            return "", 0
        if name == "ls":
            long = "-l" in args or "-la" in args or "-al" in args
            show_all = any(x in args for x in ("-a", "-la", "-al"))
            targets = [x for x in args if not x.startswith("-")] or [cwd]
            lines = []
            for target in targets:
                path = _path(target, cwd, state)
                entry = _entry(world, path)
                if not entry:
                    return f"ls: cannot access '{target}': No such file or directory", 2
                if entry.get("type") == "file":
                    items = {posixpath.basename(path): entry}
                else:
                    if not (_mode_bits(entry, user, world) & 5):
                        raise PermissionError(path)
                    items = _children(world, path)
                names = sorted(items)
                if show_all:
                    names = [".", ".."] + names
                for item_name in names:
                    child = items.get(item_name)
                    if long and child:
                        lines.append(f"{child.get('mode','0644')} 1 {child.get('owner','root')} {child.get('group','root')} {len(str(child.get('content',''))):>6} {item_name}")
                    else:
                        lines.append(item_name + ("/" if child and child.get("type") == "directory" else ""))
            return ("\n".join(lines) + ("\n" if lines else "")), 0
        if name == "cat":
            if not args:
                return stdin, 0
            out = []
            for target in args:
                path = _path(target, cwd, state)
                try:
                    out.append(_read_file(world, path, user))
                except FileNotFoundError:
                    return f"cat: {target}: No such file or directory", 1
                except IsADirectoryError:
                    return f"cat: {target}: Is a directory", 1
                except PermissionError:
                    return f"cat: {target}: Permission denied", 1
            return "".join(out), 0
        if name == "touch":
            if not args:
                return "touch: missing file operand", 1
            for target in args:
                path = _path(target, cwd, state)
                if not _entry(world, path):
                    _write_file(world, path, "", user)
            return "", 0
        if name == "mkdir":
            parents = "-p" in args
            targets = [x for x in args if not x.startswith("-")]
            if not targets:
                return "mkdir: missing operand", 1
            for target in targets:
                path = _path(target, cwd, state)
                if _entry(world, path):
                    if parents and _entry(world, path).get("type") == "directory":
                        continue
                    return f"mkdir: cannot create directory '{target}': File exists", 1
                parent_path = posixpath.dirname(path) or "/"
                if parents and not _entry(world, parent_path):
                    _run_one(["mkdir", "-p", parent_path], "", world, state)
                parent = _require_dir(world, parent_path)
                if not (_mode_bits(parent, user, world) & 3):
                    raise PermissionError(parent_path)
                fs.append({"path": path, "type": "directory", "owner": user, "group": user, "mode": "0755", "content": ""})
            return "", 0
        if name in {"rm", "rmdir"}:
            recursive = any(x in args for x in ("-r", "-rf", "-fr", "-R"))
            force = any(x in args for x in ("-f", "-rf", "-fr"))
            targets = [x for x in args if not x.startswith("-")]
            if not targets:
                return f"{name}: missing operand", 1
            for target in targets:
                path = _path(target, cwd, state)
                item = _entry(world, path)
                if name == "rmdir":
                    if not item:
                        return f"rmdir: failed to remove '{target}': No such file or directory", 1
                    if item.get("type") != "directory":
                        return f"rmdir: failed to remove '{target}': Not a directory", 1
                    if _children(world, path):
                        return f"rmdir: failed to remove '{target}': Directory not empty", 1
                if item and user != "root" and item.get("owner") != user:
                    parent = _entry(world, posixpath.dirname(path) or "/")
                    if not parent or not (_mode_bits(parent, user, world) & 2):
                        raise PermissionError(path)
                _remove(world, path, recursive, force)
            return "", 0
        if name == "chmod":
            if len(args) < 2:
                return "chmod: missing operand", 1
            mode, targets = args[0], args[1:]
            if not mode.isdigit() or len(mode) not in (3, 4) or any(ch not in "01234567" for ch in mode):
                return f"chmod: invalid mode: '{mode}'", 1
            for target in targets:
                path = _path(target, cwd, state)
                entry = _entry(world, path)
                if not entry:
                    return f"chmod: cannot access '{target}': No such file or directory", 1
                if user != "root" and entry.get("owner") != user:
                    raise PermissionError(path)
                entry["mode"] = mode.zfill(4)
            return "", 0
        if name in {"head", "tail"}:
            count = 10
            rest = list(args)
            if rest and rest[0] == "-n":
                if len(rest) < 2 or not rest[1].isdigit():
                    return f"{name}: invalid number of lines", 1
                count = int(rest[1]); rest = rest[2:]
            text = stdin if not rest else _read_file(world, _path(rest[-1], cwd, state), user)
            lines = text.splitlines(keepends=True)
            chosen = lines[:count] if name == "head" else lines[-count:]
            return "".join(chosen), 0
        if name == "wc":
            flags = [x for x in args if x.startswith("-")]
            targets = [x for x in args if not x.startswith("-")]
            if any(flag not in {"-l", "-w", "-c", "-m"} for flag in flags):
                return f"wc: invalid option -- '{flags[0][1:]}'", 1
            text = stdin if not targets else _read_file(world, _path(targets[-1], cwd, state), user)
            values = {"-l": len(text.splitlines()), "-w": len(text.split()), "-c": len(text.encode("utf-8")), "-m": len(text)}
            selected = [values[x] for x in flags] if flags else [values["-l"], values["-w"], values["-c"]]
            return " ".join(str(x) for x in selected) + (f" {targets[-1]}" if targets else "") + "\n", 0
        if name == "grep":
            insensitive = "-i" in args
            numbered = "-n" in args
            invert = "-v" in args
            positional = [x for x in args if not x.startswith("-")]
            if not positional:
                return "grep: missing pattern", 2
            pattern = positional[0]
            text = stdin if len(positional) == 1 else _read_file(world, _path(positional[1], cwd, state), user)
            matched = []
            for number, line in enumerate(text.splitlines(), 1):
                yes = (pattern.lower() in line.lower()) if insensitive else (pattern in line)
                if yes != invert:
                    matched.append((f"{number}:" if numbered else "") + line)
            return ("\n".join(matched) + ("\n" if matched else "")), (0 if matched else 1)
        if name == "find":
            root = _path(args[0], cwd, state) if args and not args[0].startswith("-") else cwd
            pattern = None
            if "-name" in args:
                index = args.index("-name")
                if index + 1 >= len(args):
                    return "find: missing argument to '-name'", 1
                pattern = args[index + 1]
            if not _entry(world, root):
                return f"find: '{root}': No such file or directory", 1
            found = [x["path"] for x in fs if x["path"] == root or x["path"].startswith(root.rstrip("/") + "/")]
            if pattern:
                found = [x for x in found if fnmatch.fnmatch(posixpath.basename(x), pattern)]
            return "".join(x + "\n" for x in sorted(found)), 0
        if name == "groups":
            account = next((u for u in world.get("users", []) if u.get("username") == user), {})
            return " ".join(account.get("groups", []) or [user]) + "\n", 0
        if name == "free":
            return "               total        used        free      shared  buff/cache   available\nMem:         3072000      524288     2557712           0           0     2557712\nSwap:        3145728           0     3145728\n", 0
        if name == "mount":
            return "/dev/virtualfs on / type virtualfs (rw,relatime)\nproc on /proc type proc (ro,nosuid,nodev)\nsysfs on /sys type sysfs (ro,nosuid,nodev)\ntmpfs on /tmp type tmpfs (rw,nosuid,nodev)\n", 0
        if name == "tree":
            targets = []
            max_depth = 8
            skip_next = False
            for index, value in enumerate(args):
                if skip_next:
                    skip_next = False
                    continue
                if value == "-L":
                    if index + 1 < len(args) and args[index + 1].isdigit():
                        max_depth = max(0, min(int(args[index + 1]), 8))
                    skip_next = True
                    continue
                if value.startswith("-"):
                    continue
                targets.append(value)
            root = _path(targets[-1], cwd, state) if targets else cwd
            if not _entry(world, root):
                return "tree: '" + root + "': No such file or directory\n", 1
            rows = [root]
            def walk_tree(parent, prefix="", depth=0):
                if depth >= max_depth:
                    return
                children = _children(world, parent)
                names = sorted(children)
                for index, child_name in enumerate(names):
                    last = index == len(names) - 1
                    child = children[child_name]
                    rows.append(prefix + ("└── " if last else "├── ") + child_name + ("/" if child.get("type") == "directory" else ""))
                    if child.get("type") == "directory":
                        walk_tree(posixpath.join(parent, child_name), prefix + ("    " if last else "│   "), depth + 1)
            walk_tree(root)
            return "\n".join(rows) + "\n", 0
        if name == "stat":
            if not args:
                return "stat: missing operand", 1
            path = _path(args[-1], cwd, state)
            entry = _entry(world, path)
            if not entry:
                return f"stat: cannot statx '{args[-1]}': No such file or directory", 1
            return f"  File: {path}\n  Size: {len(str(entry.get('content','')))}\n  Type: {entry.get('type')}\nAccess: ({entry.get('mode','0644')})  Uid: ({entry.get('owner','root')})\n", 0
        if name == "file":
            if not args:
                return "file: missing operand", 1
            path = _path(args[-1], cwd, state)
            entry = _entry(world, path)
            if not entry:
                return f"{args[-1]}: cannot open (No such file or directory)", 1
            return f"{path}: {'directory' if entry.get('type') == 'directory' else 'ASCII text'}\n", 0
        if name == "ps":
            rows = ["PID TTY          TIME CMD"]
            for process in world.get("processes", []):
                rows.append(f"{int(process.get('pid',0)):>4} ?        00:00:00 {process.get('name','unknown')}")
            return "\n".join(rows) + "\n", 0
        if name in {"ip", "ifconfig"}:
            machines = world.get("network", {}).get("machines", [])
            if name == "ifconfig" or (args and args[0] in {"addr", "a"}):
                return "".join(f"eth{index}: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>\n    inet {m.get('ip')}  netmask 255.255.255.0\n" for index, m in enumerate(machines)), 0
            if args and args[0] == "route":
                return "default via 10.10.10.1 dev eth0\n" if machines else "", 0
            return "Usage: ip [ OPTIONS ] OBJECT\n       ip addr | route | link\n", 0
        if name == "ping":
            count = 4
            rest = list(args)
            if "-c" in rest:
                index = rest.index("-c")
                if index + 1 >= len(rest) or not rest[index + 1].isdigit():
                    return "ping: invalid argument: count", 2
                count = min(int(rest[index + 1]), 10)
                del rest[index:index+2]
            targets = [x for x in rest if not x.startswith("-")]
            if not targets:
                return "ping: usage error: Destination address required", 2
            target = targets[-1]
            machine = _network_host(world, target)
            if not machine:
                return f"ping: {target}: Name or service not known\n", 2
            if not any(s.get("state") == "open" for s in machine.get("services", [])):
                return f"PING {target}: Destination Host Unreachable\n", 1
            lines = [f"PING {target} ({machine.get('ip')}) 56(84) bytes of data."]
            for seq in range(1, count + 1):
                lines.append(f"64 bytes from {machine.get('ip')}: icmp_seq={seq} ttl=64 time=0.{seq+1} ms")
            lines.append(f"\n--- {target} ping statistics ---")
            lines.append(f"{count} packets transmitted, {count} received, 0% packet loss")
            return "\n".join(lines) + "\n", 0
        if name == "nmap":
            targets = [x for x in args if not x.startswith("-") and x != "default"]
            if not targets:
                return "Nmap: target specification required", 2
            target = targets[-1]
            machine = _network_host(world, target)
            if not machine:
                return f"Failed to resolve '{target}'.", 1
            services = machine.get("services", [])
            ports = None
            if "-p" in args:
                pindex = args.index("-p")
                if pindex + 1 >= len(args):
                    return "nmap: option '-p' requires an argument", 2
                try:
                    ports = {int(x) for x in args[pindex+1].split(",")}
                except ValueError:
                    return "nmap: invalid port specification", 2
            rows = [f"Starting Nmap (Virtual Engine)", f"Nmap scan report for {machine.get('hostname')} ({machine.get('ip')})", "PORT     STATE    SERVICE"]
            for service in services:
                if ports is not None and int(service.get("port")) not in ports:
                    continue
                rows.append(f"{service.get('port')}/{service.get('protocol','tcp'):<6} {service.get('state','closed'):<8} {service.get('service','unknown')}")
            rows.append("Nmap done: 1 IP address (1 host up) scanned")
            # O scan regista apenas as portas efectivamente incluídas no resultado.
            for service in services:
                if ports is None or int(service.get("port")) in ports:
                    state, errors = apply_operations(world, state, [{"type": "record_discovery", "port": int(service.get("port"))}])
                    if errors:
                        return "\n".join(rows + errors) + "\n", 1
            return "\n".join(rows) + "\n", 0
        if name in {"ss", "netstat"}:
            rows = ["Netid State  Local Address:Port Peer Address:Port"]
            for machine in world.get("network", {}).get("machines", []):
                for service in machine.get("services", []):
                    if service.get("state") == "open":
                        rows.append(f"{service.get('protocol','tcp')} LISTEN 0.0.0.0:{service.get('port')} 0.0.0.0:*")
            return "\n".join(rows) + "\n", 0
        if name == "open":
            if len(args) != 1 or not args[0].isdigit():
                return "open: usage: open PORT", 2
            port = int(args[0])
            state, errors = apply_operations(world, state, [{"type": "set_room_state", "port": port, "unlocked": True}])
            if errors:
                return "open: " + errors[0], 1
            return f"Porta {port} aberta. A sala virtual está agora acessível.\n", 0
        if name == "unlock":
            if len(args) != 2 or not args[0].isdigit():
                return "unlock: usage: unlock PORT ACCESS_CODE", 2
            port, code = int(args[0]), args[1]
            state, errors = apply_operations(world, state, [{"type": "unlock_service", "port": port, "code": code}])
            if errors:
                return "unlock: " + errors[0], 1
            return f"Serviço {port} desbloqueado. A porta virtual foi aberta.\n", 0
        if name == "history":
            return "".join(f"{i+1:5}  {x.get('command','')}\n" for i, x in enumerate(state.get("history", []))), 0
        if name == "which":
            if not args:
                return "which: no command specified", 1
            return "".join(f"/usr/bin/{x}\n" for x in args if x in INSTALLED_COMMANDS), (0 if any(x in INSTALLED_COMMANDS for x in args) else 1)
        if name == "help":
            return "Comandos virtuais: " + " ".join(sorted(INSTALLED_COMMANDS)) + "\n", 0
        if name == "env":
            values = state.get("environment", {"HOME": "/home/operator", "USER": user, "SHELL": "/bin/bash", "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"})
            return "".join(f"{k}={v}\n" for k, v in values.items()), 0
        if name == "date":
            return "Sun Dec 20 14:00:00 WAT 2026\n", 0
        if name == "df":
            return "Filesystem      Size  Used Avail Use% Mounted on\nvirtualfs       10G   1G   9G  10% /\n", 0
        if name == "du":
            path = _path(args[-1], cwd, state) if args else cwd
            size = sum(len(str(x.get("content", ""))) for x in fs if x.get("path") == path or x.get("path", "").startswith(path.rstrip("/") + "/"))
            return f"{size}\t{path}\n", 0
        if name == "sleep":
            return ("", 0) if args and args[0].isdigit() else ("sleep: missing operand", 1)
        if name == "sudo":
            if user == "root":
                return "", 0
            return "sudo: a password is required\n", 1
        if name == "man":
            return (f"No manual entry for {args[0]}\n", 16) if args else ("What manual page do you want?\n", 0)
    except FileNotFoundError as exc:
        return f"{name}: {exc.args[0]}: No such file or directory", 1
    except NotADirectoryError as exc:
        return f"{name}: {exc.args[0]}: Not a directory", 1
    except IsADirectoryError as exc:
        return f"{name}: {exc.args[0]}: Is a directory", 1
    except PermissionError as exc:
        return f"{name}: {exc.args[0] if exc.args else 'Permission denied'}: Permission denied", 1
    except OSError as exc:
        return f"{name}: {exc}", 1
    return f"{name}: unsupported operation", 2


def execute_virtual_command(command: str, world: dict[str, Any], state: dict[str, Any]):
    """Executa sintaxe shell limitada e comandos simulados; nunca executa código do host."""
    if not isinstance(command, str) or not command.strip():
        return {"handled": True, "terminal_output": "bash: missing command", "exit_code": 2}
    if len(command) > MAX_COMMAND_LENGTH:
        return {"handled": True, "terminal_output": "bash: command line too long", "exit_code": 2}
    try:
        tokens = _tokenize(command.strip())
    except ShellSyntaxError as exc:
        return {"handled": True, "terminal_output": str(exc), "exit_code": 2}
    if not tokens:
        return {"handled": True, "terminal_output": "", "exit_code": 0}

    # Separa comandos encadeados sem delegar a sintaxe a uma shell real.
    segments, current, operators = [], [], []
    for token in tokens:
        if token in {";", "&&", "||"}:
            if not current:
                return {"handled": True, "terminal_output": "bash: syntax error near unexpected token", "exit_code": 2}
            segments.append(current); current = []; operators.append(token)
        else:
            current.append(token)
    if not current:
        return {"handled": True, "terminal_output": "bash: syntax error near unexpected token", "exit_code": 2}
    segments.append(current)

    all_output, previous_code = [], 0
    for index, segment in enumerate(segments):
        if index and operators[index-1] == "&&" and previous_code != 0:
            continue
        if index and operators[index-1] == "||" and previous_code == 0:
            continue
        stages = _split(segment, "|")
        if len(stages) > MAX_PIPE_STAGES or any(not stage for stage in stages):
            return {"handled": True, "terminal_output": "bash: syntax error near unexpected token '|'", "exit_code": 2}
        pipe_data, code = "", 0
        for stage in stages:
            argv, redirect = [], None
            iterator = iter(range(len(stage)))
            skip = set()
            for pos, token in enumerate(stage):
                if pos in skip:
                    continue
                if token in {">", ">>", "<"}:
                    if pos + 1 >= len(stage):
                        return {"handled": True, "terminal_output": "bash: syntax error near unexpected token", "exit_code": 2}
                    redirect = (token, stage[pos+1])
                    skip.add(pos+1)
                else:
                    argv.append(token)
            if not argv:
                return {"handled": True, "terminal_output": "bash: syntax error near unexpected token", "exit_code": 2}
            code_input = pipe_data
            if redirect and redirect[0] == "<":
                try:
                    code_input = _read_file(world, _path(redirect[1], state.get("current_directory", "/home/operator"), state), state.get("current_user", "operator"))
                except Exception:
                    return {"handled": True, "terminal_output": f"{argv[0]}: {redirect[1]}: No such file or directory", "exit_code": 1}
            pipe_data, code = _run_one(argv, code_input, world, state)
            if redirect and redirect[0] in {">", ">>"}:
                try:
                    _write_file(world, _path(redirect[1], state.get("current_directory", "/home/operator"), state), pipe_data, state.get("current_user", "operator"), redirect[0] == ">>")
                    pipe_data = ""
                    code = 0
                except Exception as exc:
                    return {"handled": True, "terminal_output": f"bash: {redirect[1]}: {exc}", "exit_code": 1}
        if pipe_data:
            all_output.append(pipe_data.rstrip("\n"))
        previous_code = code

    output = "\n".join(all_output)
    if output:
        output += "\n"
    state["filesystem_revision"] = int(state.get("filesystem_revision", 0)) + 1
    return {"handled": True, "terminal_output": output[:MAX_OUTPUT], "exit_code": previous_code}
