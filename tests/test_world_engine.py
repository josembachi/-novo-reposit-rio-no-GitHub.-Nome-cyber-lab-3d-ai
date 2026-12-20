import tempfile
import unittest
from pathlib import Path

from world_engine import WorldStore, default_world, validate_world
from terminal_engine import apply_operations


class WorldEngineTests(unittest.TestCase):
    def test_default_world_is_valid(self):
        world = validate_world(default_world())
        self.assertEqual(world["network"]["machines"][0]["ip"], "10.10.10.5")
        self.assertIn("/", [entry["path"] for entry in world["filesystem"]])

    def test_world_persists_in_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = WorldStore(Path(tmp) / "world.db")
            store.save(default_world())
            loaded = store.get("LAB-DEFAULT")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["state"]["current_user"], "operator")


    def test_ai_world_builder_filesystem_is_not_filled_by_validator(self):
        world = validate_world(default_world())
        self.assertEqual({entry["path"] for entry in world["filesystem"]}, {"/"})

    def test_legacy_filesystem_initializer_does_not_invent_directories(self):
        from world_engine import ensure_linux_filesystem
        world = default_world()
        self.assertFalse(ensure_linux_filesystem(world))
        self.assertEqual([entry["path"] for entry in world["filesystem"]], ["/"])

    def test_ai_can_bootstrap_and_persist_its_own_filesystem(self):
        world = default_world()
        state = {"current_directory": "/", "current_user": "operator", "history": []}
        state, errors = apply_operations(world, state, [{
            "type": "bootstrap_filesystem",
            "entries": [
                {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755"},
                {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0750"},
                {"path": "/home/operator/created-by-ai", "type": "directory", "owner": "operator", "group": "operator", "mode": "0755"},
                {"path": "/home/operator/created-by-ai/note.txt", "type": "file", "owner": "operator", "group": "operator", "mode": "0644", "content": "memória persistente"}
            ]
        }])
        self.assertEqual(errors, [])
        self.assertTrue(state["filesystem_bootstrapped"])
        self.assertIn("/home/operator/created-by-ai/note.txt", [x["path"] for x in world["filesystem"]])
        state["history"] = [{"command": "ls", "output": "created-by-ai"}]
        _, second_errors = apply_operations(world, state, [{
            "type": "bootstrap_filesystem",
            "entries": [{"path": "/var", "type": "directory"}]
        }])
        self.assertTrue(second_errors)

    def test_virtual_mkdir_and_cd(self):
        world = default_world()
        world["filesystem"].extend([
            {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0750", "content": ""}
        ])
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        state, errors = apply_operations(world, state, [
            {"type": "create_directory", "path": "projectos"},
            {"type": "change_directory", "path": "projectos"}
        ])
        self.assertEqual(errors, [])
        self.assertEqual(state["current_directory"], "/home/operator/projectos")
        self.assertIn("/home/operator/projectos", [x["path"] for x in world["filesystem"]])

    def test_operator_cannot_write_root(self):
        world = default_world()
        world["filesystem"].append({"path": "/root", "type": "directory", "owner": "root", "group": "root", "mode": "0700", "content": ""})
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "create_file", "path": "/root/owned.txt", "content": "no"}
        ])
        self.assertTrue(any("Permissão negada" in error for error in errors))

    def test_parent_directory_must_exist(self):
        world = default_world()
        world["filesystem"].extend([
            {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0750", "content": ""}
        ])
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "create_directory", "path": "missing/child"}
        ])
        self.assertTrue(any("directório pai" in error for error in errors))

    def test_world_rooms_are_linked_to_service_ports(self):
        world = validate_world(default_world())
        room_ports = {room["port"] for room in world["rooms"]}
        service_ports = {
            service["port"]
            for machine in world["network"]["machines"]
            for service in machine["services"]
        }
        self.assertTrue(service_ports.issubset(room_ports))

    def test_terminal_records_service_discovery(self):
        world = validate_world(default_world())
        state = {"current_directory": "/home/operator", "current_user": "operator", "discovered": []}
        port = world["network"]["machines"][0]["services"][0]["port"]
        state, errors = apply_operations(world, state, [{"type": "record_discovery", "port": port}])
        self.assertEqual(errors, [])
        self.assertIn(port, state["discovered"])

    def test_room_only_opens_when_service_is_open(self):
        world = validate_world(default_world())
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        service = world["network"]["machines"][0]["services"][0]
        room = next(room for room in world["rooms"] if room["port"] == service["port"])
        service["state"] = "filtered"
        room["unlocked"] = False
        _, errors = apply_operations(world, state, [{"type": "set_room_state", "port": service["port"], "unlocked": True}])
        self.assertTrue(errors)
        self.assertFalse(room["unlocked"])

    def test_unlock_requires_code_in_readable_virtual_file(self):
        world = validate_world(default_world())
        world["filesystem"].append({
            "path": "/home/operator/access.txt",
            "type": "file",
            "owner": "operator",
            "group": "audit",
            "mode": "0640",
            "content": "ACCESS-CODE=LAB-7788"
        })
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        state, errors = apply_operations(world, state, [
            {"type": "unlock_service", "port": 3306, "code": "LAB-7788"}
        ])
        self.assertEqual(errors, [])
        service = next(s for s in world["network"]["machines"][0]["services"] if s["port"] == 3306)
        room = next(r for r in world["rooms"] if r["port"] == 3306)
        self.assertEqual(service["state"], "open")
        self.assertTrue(room["unlocked"])

    def test_unlock_rejects_invented_code(self):
        world = validate_world(default_world())
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "unlock_service", "port": 3306, "code": "MADE-UP"}
        ])
        self.assertTrue(errors)




    def test_world_rejects_public_target_addresses(self):
        world = default_world()
        world["network"]["machines"][0]["ip"] = "8.8.8.8"
        with self.assertRaisesRegex(ValueError, "faixa privada/de documentação"):
            validate_world(world)

    def test_world_rejects_machine_outside_declared_subnet(self):
        world = default_world()
        world["network"]["machines"][0]["ip"] = "10.20.30.5"
        with self.assertRaisesRegex(ValueError, "nenhuma sub-rede declarada"):
            validate_world(world)


    def test_world_builder_requires_a_real_operator_home(self):
        with self.assertRaisesRegex(ValueError, "home do utilizador operator"):
            validate_world(default_world(), require_operator_home=True)

    def test_filesystem_rejects_missing_parent_directories(self):
        world = default_world()
        world["filesystem"].append({
            "path": "/etc/ssh/sshd_config", "type": "file",
            "owner": "root", "group": "root", "mode": "0644", "content": ""
        })
        with self.assertRaisesRegex(ValueError, "directório pai '/etc/ssh'"):
            validate_world(world)

    def test_filesystem_rejects_duplicate_paths(self):
        world = default_world()
        world["filesystem"].append({
            "path": "/", "type": "directory", "owner": "root",
            "group": "root", "mode": "0755", "content": ""
        })
        with self.assertRaisesRegex(ValueError, "Caminho repetido"):
            validate_world(world)

    def test_filesystem_normalizes_redundant_separators(self):
        world = default_world()
        world["filesystem"].extend([
            {"path": "//home", "type": "directory", "owner": "root", "group": "root", "mode": "0755"},
            {"path": "/home//operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0750"}
        ])
        clean = validate_world(world, require_operator_home=True)
        self.assertIn("/home/operator", {entry["path"] for entry in clean["filesystem"]})

    def test_bootstrap_is_independent_of_entry_order(self):
        world = default_world()
        state = {"current_directory": "/", "current_user": "operator", "history": []}
        entries = [
            {"path": "/home/operator/docs/readme.txt", "type": "file", "content": "hello"},
            {"path": "/home/operator/docs", "type": "directory"},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator"},
            {"path": "/home", "type": "directory"}
        ]
        state, errors = apply_operations(world, state, [{"type": "bootstrap_filesystem", "entries": entries}])
        self.assertEqual(errors, [])
        self.assertIn("/home/operator/docs/readme.txt", {entry["path"] for entry in world["filesystem"]})

    def test_virtual_path_supports_parent_navigation(self):
        from terminal_engine import virtual_path
        self.assertEqual(virtual_path("..", "/home/operator"), "/home")
        self.assertEqual(virtual_path("../../etc", "/home/operator"), "/etc")

    def test_apply_operations_does_not_increment_revision_twice(self):
        world = default_world()
        state = {"current_directory": "/", "current_user": "root", "filesystem_revision": 0}
        _, errors = apply_operations(world, state, [{"type": "create_directory", "path": "/var"}])
        self.assertEqual(errors, [])
        self.assertEqual(state["filesystem_revision"], 0)

    def test_room_requires_service_discovery_before_opening(self):
        world = default_world()
        port = world["network"]["machines"][0]["services"][0]["port"]
        room = next(room for room in world["rooms"] if room["port"] == port)
        room["unlocked"] = False
        state = {"current_directory": "/", "current_user": "operator", "discovered": []}
        _, errors = apply_operations(world, state, [
            {"type": "set_room_state", "port": port, "unlocked": True}
        ])
        self.assertTrue(any("ainda não foi descoberta" in error for error in errors))
        state["discovered"] = [port]
        _, errors = apply_operations(world, state, [
            {"type": "set_room_state", "port": port, "unlocked": True}
        ])
        self.assertEqual(errors, [])
        self.assertTrue(room["unlocked"])

    def test_unlock_accepts_group_readable_evidence(self):
        world = default_world()
        world["users"][0]["groups"] = ["audit"]
        world["filesystem"].append({
            "path": "/evidence.txt", "type": "file", "owner": "root",
            "group": "audit", "mode": "0640", "content": "ACCESS=GROUP-KEY-42"
        })
        state = {"current_directory": "/", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "unlock_service", "port": 3306, "code": "GROUP-KEY-42"}
        ])
        self.assertEqual(errors, [])

    def test_chmod_rejects_non_octal_modes(self):
        world = default_world()
        world["filesystem"].append({
            "path": "/note.txt", "type": "file", "owner": "operator",
            "group": "operator", "mode": "0644", "content": ""
        })
        state = {"current_directory": "/", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "chmod", "path": "/note.txt", "mode": "0888"}
        ])
        self.assertTrue(any("Modo chmod inválido" in error for error in errors))


class VirtualShellTests(unittest.TestCase):
    def setUp(self):
        self.world = validate_world(default_world())
        # O conjunto de testes do interpretador legado cria o seu próprio cenário.
        self.world["filesystem"].extend([
            {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0755", "content": ""},
            *[{"path": "/home/operator/" + name, "type": "directory", "owner": "operator", "group": "operator", "mode": "0755", "content": ""} for name in ("Desktop", "Documents", "Downloads", "Pictures", "projects")]
        ])
        self.state = {"current_directory": "/home/operator", "current_user": "operator", "history": []}

    def run_cmd(self, command):
        from virtual_shell import execute_virtual_command
        return execute_virtual_command(command, self.world, self.state)


    def test_legacy_shell_fixture_has_home_directories(self):
        result = self.run_cmd("ls")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("Documents/", result["terminal_output"])

    def test_tree_groups_free_and_mount_are_available(self):
        self.assertIn("Documents", self.run_cmd("tree -L 1").get("terminal_output", ""))
        self.assertEqual(self.run_cmd("groups")["exit_code"], 0)
        self.assertIn("Mem:", self.run_cmd("free")["terminal_output"])
        self.assertIn("virtualfs", self.run_cmd("mount")["terminal_output"])

    def test_command_names_are_case_sensitive(self):
        result = self.run_cmd("LS")
        self.assertEqual(result["exit_code"], 127)
        self.assertIn("LS: command not found", result["terminal_output"])
        self.assertEqual(self.run_cmd("ls")["exit_code"], 0)

    def test_pwd_and_cd_parent(self):
        self.assertEqual(self.run_cmd("pwd")["terminal_output"].strip(), "/home/operator")
        self.assertEqual(self.run_cmd("cd ..")["exit_code"], 0)
        self.assertEqual(self.run_cmd("pwd")["terminal_output"].strip(), "/home")

    def test_file_create_redirect_and_cat(self):
        self.assertEqual(self.run_cmd("echo laboratorio > nota.txt")["exit_code"], 0)
        result = self.run_cmd("cat nota.txt")
        self.assertEqual(result["terminal_output"], "laboratorio\n")

    def test_append_redirection(self):
        self.run_cmd("echo primeira > log.txt")
        self.run_cmd("echo segunda >> log.txt")
        self.assertEqual(self.run_cmd("cat log.txt")["terminal_output"], "primeira\nsegunda\n")

    def test_pipeline_grep_and_wc(self):
        result = self.run_cmd("echo alpha beta | grep beta")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("alpha beta", result["terminal_output"])

    def test_and_or_operators(self):
        result = self.run_cmd("false && echo nao || echo sim")
        self.assertEqual(result["terminal_output"].strip(), "sim")

    def test_unmatched_quote_is_syntax_error(self):
        result = self.run_cmd('echo "texto')
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("quotation", result["terminal_output"].lower())

    def test_ping_uses_only_virtual_network(self):
        result = self.run_cmd("ping -c 2 10.10.10.5")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("2 packets transmitted, 2 received", result["terminal_output"])
        missing = self.run_cmd("ping -c 1 192.0.2.99")
        self.assertNotEqual(missing["exit_code"], 0)

    def test_nmap_reports_virtual_services(self):
        result = self.run_cmd("nmap -p 22,80 10.10.10.5")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("22/tcp", result["terminal_output"])
        self.assertIn("80/tcp", result["terminal_output"])

    def test_permissions_are_enforced(self):
        result = self.run_cmd("cat /root/secret.txt")
        self.assertNotEqual(result["exit_code"], 0)
        self.assertIn("No such file", result["terminal_output"])

    def test_unknown_command_returns_bash_127(self):
        result = self.run_cmd("definitely-not-a-command")
        self.assertEqual(result["exit_code"], 127)

    def test_invalid_operator_syntax(self):
        result = self.run_cmd("echo test |")
        self.assertEqual(result["exit_code"], 2)

    def test_mkdir_touch_rm(self):
        self.assertEqual(self.run_cmd("mkdir project")["exit_code"], 0)
        self.assertEqual(self.run_cmd("touch project/a.txt")["exit_code"], 0)
        self.assertEqual(self.run_cmd("rm project/a.txt")["exit_code"], 0)
        self.assertIsNone(next((x for x in self.world["filesystem"] if x["path"] == "/home/operator/project/a.txt"), None))


    def test_nmap_records_discovered_ports(self):
        result = self.run_cmd("nmap -p 22,80 10.10.10.5")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn(22, self.state.get("discovered", []))
        self.assertIn(80, self.state.get("discovered", []))

    def test_open_requires_open_service(self):
        scan = self.run_cmd("nmap -p 22 10.10.10.5")
        self.assertEqual(scan["exit_code"], 0)
        result = self.run_cmd("open 22")
        self.assertEqual(result["exit_code"], 0)
        room = next(room for room in self.world["rooms"] if room["port"] == 22)
        self.assertTrue(room["unlocked"])
        denied = self.run_cmd("open 3306")
        self.assertEqual(denied["exit_code"], 1)

    def test_unlock_requires_virtual_evidence(self):
        self.world["filesystem"].append({
            "path": "/home/operator/backup_config.txt", "type": "file",
            "owner": "operator", "group": "audit", "mode": "0640",
            "content": "MYSQL_ACCESS=DB-9942"
        })
        result = self.run_cmd("unlock 3306 DB-9942")
        self.assertEqual(result["exit_code"], 0)
        service = next(s for m in self.world["network"]["machines"] for s in m["services"] if s["port"] == 3306)
        self.assertEqual(service["state"], "open")


if __name__ == "__main__":
    unittest.main()
