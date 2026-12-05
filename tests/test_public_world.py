"""Public integration checks with fictional characters and a disposable ledger."""
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from fsbot.room_sense import grant_founder_skill, reading
from fsbot.world_fabric import Balance, allows
from fsbot.world_markets import Markets


class PublicWorldTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.room_balance = Balance(1, 0)
        self.fabric = SimpleNamespace(
            key=b"public-test-fixture",
            transaction=lambda: self.db,
            balance=lambda scopes: self.room_balance,
            voice=lambda kind, key: 0,
        )
        self.character = {
            "id": "pilot", "name": "Efiishent", "current_room": "dock_gate",
            "flags": {}, "credits": 20,
        }
        self.storage = SimpleNamespace(
            characters={"pilot": self.character}, save_characters=Mock(),
            rooms={"dock_gate": {}, "lounge_stardock_overlook": {}},
        )
        self.markets = Markets(self.fabric, self.storage, clock=lambda: 1000)
        self.world = SimpleNamespace(storage=self.storage, markets=self.markets, fabric=self.fabric)

    def test_job_pays_its_own_currency_once(self):
        self.markets.command("pilot", ["sign"], "offer")
        self.character["current_room"] = "lounge_stardock_overlook"
        self.markets.command("pilot", ["mine"], "sample")
        self.character["current_room"] = "dock_gate"
        receipt = self.markets.command("pilot", ["deliver"], "customs")
        self.assertEqual(self.markets.command("pilot", ["deliver"], "customs"), receipt)
        statement = self.markets.statement("pilot")
        self.assertIn("8 seam marks", statement)
        self.assertIn("20 Triton credits", statement)
        with self.assertRaises(ValueError):
            self.markets.statement("pilot", "seam-assembly")
        self.markets.authorise_book("pilot", "seam-assembly")
        self.assertIn("seam marks", self.markets.statement("pilot", "seam-assembly"))

    def test_room_reading_requires_training_and_observes_the_current_scene(self):
        self.assertIsNone(reading(self.world, "pilot"))
        grant_founder_skill(self.storage, "pilot")
        grant_founder_skill(self.storage, "pilot")
        self.storage.save_characters.assert_called_once()
        initial = reading(self.world, "pilot")
        self.assertNotIn("insight", initial)
        self.room_balance = Balance(0, 12)
        self.assertLess(reading(self.world, "pilot")["score"], initial["score"])
        self.markets.command("pilot", ["sign"], "offer")
        self.storage.characters["pilot"]["current_room"] = "lounge_stardock_overlook"
        self.assertIn("sampling tug", reading(self.world, "pilot", detailed=True)["insight"])

    def test_rules_use_the_supplied_context(self):
        self.room_balance = Balance(4, 2)
        self.assertTrue(allows(self.fabric, [("room", "dock_gate")], {
            "all": [{"measure": "balance", "minimum": 1},
                    {"measure": "resonance", "reference": [2, 1], "minimum": 0.99}],
        }))
        self.room_balance = Balance(0, 0)
        self.assertFalse(allows(self.fabric, [], {"measure": "resonance", "minimum": 0}))
