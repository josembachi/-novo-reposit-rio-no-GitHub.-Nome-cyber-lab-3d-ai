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
