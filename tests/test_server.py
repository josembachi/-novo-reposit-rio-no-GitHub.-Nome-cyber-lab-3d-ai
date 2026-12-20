import json
import unittest
from unittest.mock import patch

import server
from world_engine import default_world


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def completion(world, finish_reason="stop"):
    return {
        "choices": [{
            "message": {"content": json.dumps(world, ensure_ascii=False)},
            "finish_reason": finish_reason
        }]
    }


class WorldBuilderRetryTests(unittest.TestCase):
    def valid_world(self):
        world = default_world()
        world["filesystem"].extend([
            {"path": "/home", "type": "directory", "owner": "root", "group": "root", "mode": "0755", "content": ""},
            {"path": "/home/operator", "type": "directory", "owner": "operator", "group": "operator", "mode": "0750", "content": ""}
        ])
        return world

    def test_virtual_terminal_persists_operations_and_increments_revision_once(self):
        import tempfile
        from pathlib import Path
        from world_engine import WorldStore

        with tempfile.TemporaryDirectory() as tmp:
            store = WorldStore(Path(tmp) / "terminal.db")
            world = default_world()
            world["world_id"] = "LAB-TERMINAL-TEST"
            state = {
                "current_directory": "/",
                "current_user": "root",
                "discovered": [],
                "history": [],
                "terminal_memory": [],
                "filesystem_revision": 0
            }
            store.save(world, state)
            first_answer = {
                "terminal_output": "",
                "exit_code": 0,
                "operations": [{"type": "create_directory", "path": "/var"}],
                "memory_note": "A pasta /var foi criada."
            }
            second_answer = {
                "terminal_output": "/",
                "exit_code": 0,
                "operations": [],
                "memory_note": ""
            }
            with patch.object(server, "API_KEY", "test-key"), \
                 patch.object(server, "BASE_URL", "https://provider.invalid/v1"), \
                 patch.object(server, "MODEL", "test-model"), \
                 patch.object(server, "WORLD_STORE", store), \
                 patch("server.urllib.request.urlopen", side_effect=[
                     FakeResponse({"choices": [{"message": {"content": json.dumps(first_answer)}}]}),
                     FakeResponse({"choices": [{"message": {"content": json.dumps(second_answer)}}]})
                 ]):
                first = server.call_virtual_terminal("mkdir /var", "LAB-TERMINAL-TEST")
                second = server.call_virtual_terminal("pwd", "LAB-TERMINAL-TEST")

            saved = store.get("LAB-TERMINAL-TEST")
            paths = {entry["path"] for entry in saved["world"]["filesystem"]}
            self.assertIn("/var", paths)
            self.assertEqual(first["revision"], 1)
            self.assertEqual(second["revision"], 1)
            self.assertEqual(len(saved["state"]["history"]), 2)
            self.assertEqual(saved["state"]["terminal_memory"][0]["note"], "A pasta /var foi criada.")

    def test_terminal_context_is_valid_json_and_respects_size_budget(self):
        context = {
            "world": {
                "filesystem": [
                    {"path": f"/data/file-{i}.txt", "type": "file", "content": "x" * 10000}
                    for i in range(100)
                ],
                "users": [],
                "processes": [],
                "network": {},
                "rooms": []
            },
            "state": {
                "history": [
                    {"command": "echo test", "output": "y" * 4000, "exit_code": 0}
                    for _ in range(200)
                ],
                "terminal_memory": [
                    {"command": "ls", "note": "z" * 3000}
                    for _ in range(200)
                ]
            }
        }
        encoded = server.serialize_terminal_context("ls -la", context)
        parsed = json.loads(encoded)
        self.assertLessEqual(len(encoded), 42000)
        self.assertEqual(parsed["command"], "ls -la")
        self.assertTrue(
            parsed["context"]["world"]["filesystem_content_truncated"]
            or parsed["context"]["world"]["filesystem_context_truncated"]
            or parsed["context"]["state"]["history_truncated"]
            or parsed["context"]["state"]["terminal_memory_truncated"]
        )

    def test_ai_actions_accept_ports_from_generated_world(self):
        context = {
            "world": {
                "scanned": True,
                "doors": [{"port": 8443, "state": "open", "isOpen": False}]
            }
        }
        actions = server.validate_actions([
            {"type": "open_door", "port": 8443}
        ], context)
        self.assertEqual(actions, [{"type": "open_door", "port": 8443}])

    def test_world_builder_repairs_missing_operator_home(self):
        first = default_world()
        second = self.valid_world()
        with patch.object(server, "API_KEY", "test-key"), \
             patch.object(server, "BASE_URL", "https://provider.invalid/v1"), \
             patch.object(server, "MODEL", "test-model"), \
             patch("server.urllib.request.urlopen", side_effect=[
                 FakeResponse(completion(first)),
                 FakeResponse(completion(second))
             ]) as mocked:
            result = server.call_world_builder({"difficulty": "easy"})
        self.assertEqual(mocked.call_count, 2)
        self.assertIn("/home/operator", {entry["path"] for entry in result["filesystem"]})

    def test_world_builder_reports_validation_after_two_failed_attempts(self):
        invalid = default_world()
        with patch.object(server, "API_KEY", "test-key"), \
             patch.object(server, "BASE_URL", "https://provider.invalid/v1"), \
             patch.object(server, "MODEL", "test-model"), \
             patch("server.urllib.request.urlopen", side_effect=[
                 FakeResponse(completion(invalid)),
                 FakeResponse(completion(invalid))
             ]) as mocked:
            with self.assertRaisesRegex(RuntimeError, "após duas tentativas"):
                server.call_world_builder({"difficulty": "easy"})
        self.assertEqual(mocked.call_count, 2)

    def test_world_builder_retries_truncated_generation(self):
        valid = self.valid_world()
        with patch.object(server, "API_KEY", "test-key"), \
             patch.object(server, "BASE_URL", "https://provider.invalid/v1"), \
             patch.object(server, "MODEL", "test-model"), \
             patch("server.urllib.request.urlopen", side_effect=[
                 FakeResponse(completion(valid, finish_reason="length")),
                 FakeResponse(completion(valid))
             ]) as mocked:
            result = server.call_world_builder({"difficulty": "easy"})
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(result["filesystem"])


if __name__ == "__main__":
    unittest.main()
