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

    def test_virtual_mkdir_and_cd(self):
        world = default_world()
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
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "create_file", "path": "/root/owned.txt", "content": "no"}
        ])
        self.assertTrue(any("Permissão negada" in error for error in errors))

    def test_parent_directory_must_exist(self):
        world = default_world()
        state = {"current_directory": "/home/operator", "current_user": "operator"}
        _, errors = apply_operations(world, state, [
            {"type": "create_directory", "path": "missing/child"}
        ])
        self.assertTrue(any("directório pai" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
