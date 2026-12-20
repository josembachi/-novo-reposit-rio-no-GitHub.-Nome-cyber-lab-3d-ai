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


if __name__ == "__main__":
    unittest.main()
