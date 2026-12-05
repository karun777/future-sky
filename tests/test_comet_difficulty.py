"""Bounded F19 simulator profile, persistence and compatibility checks."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from fsbot.comet_crew import CometCrew, CrewError
from fsbot import comet_simulation as simulation


class CometDifficultyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="future-sky-w4f19-profiles-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "simulator.sqlite"
        self.now = 1_800_000_000.0
        self.store = CometCrew(self.path, clock=lambda: self.now)
        self.addCleanup(lambda: self.store.close())
        self.serial = 0

    def key(self):
        self.serial += 1
        return f"profile-request-{self.serial}"

    def create(self, difficulty="standard", **kwargs):
        return self.store.create("pilot", mode="solo", request_id=self.key(),
                                 difficulty=difficulty, **kwargs)

    def act(self, run_id, action, payload=None, actor="pilot"):
        view = self.store.view(actor, run_id)
        return self.store.act(actor, run_id, generation=view["run"]["generation"],
                              sequence=view["next_sequence"], request_id=self.key(),
                              action=action, payload=payload)

    def launch(self, difficulty):
        view = self.create(difficulty)
        self.assertEqual(view["state"]["remaining"], 65)
        self.assertEqual(view["state"]["nets"], 3)
        run_id = view["run"]["id"]
        self.act(run_id, "ready", {"ready": True})
        return self.act(run_id, "launch")

    def track_and_cast(self, difficulty):
        view = self.launch(difficulty)
        run_id, start = view["run"]["id"], view["run"]["started_at"]
        for tick in range(1, 301):
            target = view["state"]["target"]
            self.act(run_id, "pilot_input", {"x": target["x"], "y": target["y"]})
            self.now = start + tick * simulation.STEP
            view = self.store.view("pilot", run_id)
            if view["state"]["locked"]:
                return self.act(run_id, "cast")
        self.fail(f"A genuine pursuit could not acquire {difficulty} tracking lock.")

    def assert_error(self, code, callback):
        with self.assertRaises(CrewError) as raised:
            callback()
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def enable_single_active(self):
        self.store.close()
        self.store = CometCrew(self.path, clock=lambda: self.now, single_active=True)

    def test_allowlist_metadata_and_create_receipt_bind_the_selected_difficulty(self):
        catalog = simulation.difficulty_catalog()
        self.assertEqual(catalog, [{"id": key, "label": key.title(), "version": 1}
                                  for key in ("guided", "standard", "expert")])
        catalog[0]["label"] = "Changed in browser"
        self.assertEqual(simulation.difficulty_catalog()[0]["label"], "Guided")
        for bad in (None, True, 1, {}, [], "", "Standard", "easy", "expert "):
            with self.subTest(bad=bad):
                error = self.assert_error("invalid_request", lambda value=bad: self.create(value))
                self.assertEqual(error.status, 400)
        self.assertEqual(self.store.list_runs("pilot"), [])

        first = self.store.create("pilot", mode="solo", request_id="chosen-setting", difficulty="guided")
        run_id = first["run"]["id"]
        descriptor = {"id": "guided", "label": "Guided", "version": 1}
        for section in ("run", "state"):
            self.assertEqual(first[section]["difficulty"], descriptor)
            self.assertEqual(first[section]["purpose"], "simulator")
        self.assertNotIn("_internal", first["state"])
        self.assertNotIn("rules", first["state"])
        repeated = self.store.create("pilot", mode="solo", request_id="chosen-setting",
                                     difficulty="guided", seed=2, world_ref={"new": True})
        self.assertEqual(repeated["run"]["id"], run_id)
        self.assertEqual(repeated["state"], first["state"])
        self.assertTrue(repeated["receipt"]["duplicate"])
        self.assert_error("request_conflict", lambda: self.store.create("pilot", mode="solo",
                          request_id="chosen-setting", difficulty="expert"))
        self.assert_error("invalid_request", lambda: self.act(run_id, "ready",
                          {"ready": True, "difficulty": "expert"}))
        first["run"]["difficulty"]["id"] = "expert"
        first["state"]["difficulty"]["version"] = 999
        self.assertEqual(self.store.view("pilot", run_id)["state"]["difficulty"], descriptor)
        self.assertEqual(self.store.list_runs("pilot")[0]["difficulty"], descriptor)
        # New simulator runs remain available; a fresh request does not edit the old one.
        other = self.create("expert")
        self.assertNotEqual(other["run"]["id"], run_id)
        self.assertEqual(self.store.view("pilot", run_id)["state"]["difficulty"], descriptor)

    def test_profiles_change_tracking_and_physical_interception(self):
        gains = {}
        for difficulty in ("guided", "standard", "expert"):
            centered = simulation.new(difficulty=difficulty)
            simulation.start(centered)
            target = simulation.target_at(centered["seed"], simulation.STEP)
            centered["pilot"].update(x=target["x"], y=target["y"])
            simulation.step(centered)
            gains[difficulty] = centered["lock"]

            wide = simulation.new(difficulty=difficulty)
            simulation.start(wide)
            wide["pilot"].update(x=target["x"] - 0.135 / simulation.ASPECT, y=target["y"])
            simulation.step(wide)
            self.assertEqual(wide["near"], difficulty == "guided")
            self.assertEqual(wide["lock"] > 0, difficulty == "guided")
        self.assertGreater(gains["guided"], gains["standard"])
        self.assertGreater(gains["standard"], gains["expert"])
        self.assertGreater(gains["expert"], 0)

        # The same locked physical cast lands at the same error. Only the saved
        # capture tolerance differs; no result, elapsed time or winner is injected.
        for error, expected in [(0.095, {"guided"}), (0.07, {"guided", "standard"}),
                                (0.035, {"guided", "standard", "expert"})]:
            caught = set()
            for difficulty in ("guided", "standard", "expert"):
                state = simulation.new(difficulty=difficulty)
                simulation.start(state)
                impact = simulation.target_at(state["seed"], 0.4)
                state["pilot"].update(x=impact["x"] - error / simulation.ASPECT,
                                      y=impact["y"], vx=0, vy=0)
                state["lock"] = 1
                self.assertTrue(simulation.fire(state))
                self.assertIsNone(state["result"])
                for _ in range(8):
                    simulation.step(state)
                if state["phase"] == "captured":
                    caught.add(difficulty)
            self.assertEqual(caught, expected)

    def test_each_profile_can_be_caught_through_controls_and_never_wins_by_timeout(self):
        for difficulty in ("guided", "standard", "expert"):
            with self.subTest(difficulty=difficulty):
                thrown = self.track_and_cast(difficulty)
                self.now += 0.45
                captured = self.store.view("pilot", thrown["run"]["id"])
                self.assertEqual(captured["state"]["phase"], "captured")
                outcome = captured["state"]["result"]
                self.assertEqual(outcome["castsUsed"], 1)
                self.assertEqual(outcome["difficulty"], captured["run"]["difficulty"])
                self.assertEqual(outcome["purpose"], "simulator")

                unattended = self.launch(difficulty)
                self.now += 1000
                missed = self.store.view("pilot", unattended["run"]["id"])
                self.assertEqual(missed["state"]["phase"], "missed")
                self.assertEqual(missed["state"]["elapsed"], 65)
                self.assertEqual(missed["state"]["remaining"], 0)
                self.assertEqual(missed["state"]["result"]["reason"], "time")
                self.assertEqual(missed["state"]["result"]["castsUsed"], 0)
                self.assertEqual(missed["state"]["nets"], 3)

    def test_restart_with_a_cast_in_flight_uses_saved_rules_after_catalog_tuning(self):
        thrown = self.track_and_cast("guided")
        run_id = thrown["run"]["id"]
        self.now += 0.15
        before = self.store.view("pilot", run_id)
        self.assertIsNotNone(before["state"]["net"])
        backup_path = Path(self.temp.name) / "restart.sqlite"
        with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(backup_path)) as backup:
            source.backup(backup)
        self.now += 0.4
        expected = self.store.view("pilot", run_id)
        self.assertEqual(expected["state"]["phase"], "captured")
        changed = {"label": "Guided retuned", "version": 2, "rules": {
            **simulation._PROFILES["guided"]["rules"], "capture_radius": 1e-9,
            "lock_required": 2, "duration": 5, "nets": 1}}
        with patch.dict(simulation._PROFILES, {"guided": changed}):
            with closing(CometCrew(backup_path, clock=lambda: self.now)) as restored:
                actual = restored.view("pilot", run_id)
                self.assertEqual(actual["state"], expected["state"])
                self.assertEqual(actual["run"]["difficulty"], before["run"]["difficulty"])
                self.assertEqual(actual["run"]["result_id"], expected["run"]["result_id"])
                fresh = restored.create("pilot", mode="solo", request_id="after-tuning", difficulty="guided")
                self.assertEqual(fresh["state"]["difficulty"]["version"], 2)
                self.assertEqual(fresh["state"]["remaining"], 5)
                self.assertEqual(fresh["state"]["nets"], 1)

    def test_old_f18_standard_receipt_and_recording_keep_the_original_rules(self):
        created = self.store.create("pilot", mode="solo", request_id="f18-creation")
        run_id = created["run"]["id"]
        self.act(run_id, "ready", {"ready": True})
        self.act(run_id, "launch")
        self.store.close()
        # Version-1 F18 fixture: simulation and create fingerprint predate profiles.
        old_intent = json.dumps({"action": "create", "mode": "solo"}, sort_keys=True, separators=(",", ":"))
        with closing(sqlite3.connect(self.path)) as db:
            state = json.loads(db.execute("SELECT simulation FROM comet_runs WHERE id=?", (run_id,)).fetchone()[0])
            state.pop("difficulty")
            state.pop("purpose")
            state["_internal"].pop("rules")
            db.execute("UPDATE comet_runs SET simulation=? WHERE id=?", (json.dumps(state), run_id))
            db.execute("UPDATE comet_requests SET fingerprint=? WHERE actor='pilot' AND request_id='f18-creation'",
                       (hashlib.sha256(old_intent.encode()).hexdigest(),))
            db.commit()
        changed = {"label": "Standard retuned", "version": 2, "rules": {
            **simulation._PROFILES["standard"]["rules"], "duration": 5, "nets": 1}}
        with patch.dict(simulation._PROFILES, {"standard": changed}):
            self.store = CometCrew(self.path, clock=lambda: self.now)
            recalled = self.store.create("pilot", mode="solo", request_id="f18-creation", difficulty="standard")
            self.assertTrue(recalled["receipt"]["duplicate"])
            self.assertEqual(recalled["run"]["id"], run_id)
            self.assertEqual(recalled["state"]["difficulty"], {"id": "standard", "label": "Standard", "version": 1})
            self.assert_error("request_conflict", lambda: self.store.create("pilot", mode="solo",
                              request_id="f18-creation", difficulty="expert"))
            self.now += 70
            ended = self.store.view("pilot", run_id)
            self.assertEqual(ended["state"]["elapsed"], 65)
            self.assertEqual(ended["state"]["nets"], 3)
            self.assertEqual(ended["state"]["result"]["castsUsed"], 0)
            self.assertEqual(ended["state"]["difficulty"]["version"], 1)

    def test_single_active_preserves_receipts_and_allows_another_run_after_timeout(self):
        self.enable_single_active()
        created = self.store.create("pilot", mode="solo", request_id="first-flight")
        run_id = created["run"]["id"]
        self.act(run_id, "ready", {"ready": True})
        launched = self.act(run_id, "launch")
        error = self.assert_error("active_flight", lambda: self.create("guided"))
        self.assertEqual(error.status, 409)
        duplicate = self.store.create("pilot", mode="solo", request_id="first-flight")
        self.assertTrue(duplicate["receipt"]["duplicate"])
        self.assertEqual(duplicate["run"]["id"], run_id)
        receipt = launched["receipt"]
        duplicate_launch = self.store.act("pilot", run_id, action="launch", payload={},
            generation=receipt["generation"], sequence=receipt["sequence"], request_id=receipt["request_id"])
        self.assertTrue(duplicate_launch["receipt"]["duplicate"])
        self.assertEqual(duplicate_launch["run"]["started_at"], launched["run"]["started_at"])
        self.now += 70
        fresh = self.create("expert")
        self.assertNotEqual(fresh["run"]["id"], run_id)
        previous = self.store.view("pilot", run_id)
        self.assertEqual(previous["state"]["phase"], "missed")
        self.assertEqual(previous["state"]["elapsed"], 65)
        self.assertEqual([event["action"] for event in previous["history"]].count("completed"), 1)

    def test_single_active_serializes_launches_from_briefings_outside_recent_history(self):
        self.enable_single_active()
        old = []
        for _ in range(2):
            view = self.create()
            old.append(self.act(view["run"]["id"], "ready", {"ready": True}))
            self.now += 0.01
        for _ in range(51):
            self.create()
            self.now += 0.01
        recent = {run["id"] for run in self.store.list_runs("pilot", limit=50)}
        self.assertTrue(all(view["run"]["id"] not in recent for view in old))
        barrier = threading.Barrier(2)
        def launch(view):
            with closing(CometCrew(self.path, clock=lambda: self.now, single_active=True)) as contender:
                barrier.wait(timeout=3)
                try:
                    return contender.act("pilot", view["run"]["id"], action="launch", payload={},
                        generation=view["run"]["generation"], sequence=view["next_sequence"],
                        request_id="race-" + view["run"]["id"])
                except CrewError as error:
                    return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(launch, view) for view in old]
            outcomes = [future.result(timeout=5) for future in futures]
        self.assertEqual(sum(isinstance(value, dict) for value in outcomes), 1)
        self.assertIn("active_flight", outcomes)
        self.assertEqual(len(self.store.active_run_ids()), 1)
        for view in old:
            current = self.store.view("pilot", view["run"]["id"])
            launched = current["state"]["phase"] == "flight"
            self.assertEqual(current["next_sequence"], view["next_sequence"] + int(launched))
            self.assertEqual([event["action"] for event in current["history"]].count("launch"), int(launched))

    def test_single_active_checks_a_crew_members_other_flight_without_exposing_it(self):
        self.enable_single_active()
        crew = self.store.create("pilot", mode="crew", request_id="shared-briefing")
        solo = self.store.create("net", mode="solo", request_id="net-solo")
        solo_id, crew_id = solo["run"]["id"], crew["run"]["id"]
        self.act(solo_id, "ready", {"ready": True}, actor="net")
        self.act(solo_id, "launch", actor="net")
        # Joining a briefing is harmless; launch still checks both assigned people.
        self.store.join("net", crew_id, request_id="join-shared")
        self.act(crew_id, "ready", {"ready": True}, actor="net")
        self.act(crew_id, "ready", {"ready": True})
        before = self.store.view("pilot", crew_id)
        error = self.assert_error("active_flight", lambda: self.act(crew_id, "launch"))
        self.assertNotIn(solo_id, str(error))
        self.assertEqual(self.store.view("pilot", crew_id)["next_sequence"], before["next_sequence"])
        self.now += 70
        launched = self.act(crew_id, "launch")
        self.assertEqual(launched["state"]["phase"], "flight")
        self.assertEqual(self.store.view("net", solo_id)["state"]["phase"], "missed")
        self.assert_error("active_flight", lambda: self.store.create("net", mode="solo", request_id="another-net-flight"))


if __name__ == "__main__":
    unittest.main()
