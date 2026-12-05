"""Synthetic fixed-clock tests of the durable F18 undertaking boundary."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from fsbot.comet_crew import CometCrew, CrewError
from fsbot import comet_simulation as simulation


class CometCrewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="future-sky-w4f18-core-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "crew.sqlite"
        self.now = 1_800_000_000.0
        self.store = CometCrew(self.path, clock=lambda: self.now)
        self.addCleanup(lambda: self.store.close())
        self.serial = 0

    def key(self):
        self.serial += 1
        return f"request-{self.serial}"

    def create(self, mode="solo", actor="pilot"):
        return self.store.create(actor, mode=mode, request_id=self.key(),
                                 world_ref={"seconds": 4321, "realm": "synthetic"})

    def act(self, run_id, action, payload=None, actor="pilot", **overrides):
        view = self.store.view(actor, run_id)
        args = {"generation": view["run"]["generation"], "sequence": view["next_sequence"],
                "request_id": self.key(), "action": action, "payload": payload}
        args.update(overrides)
        return self.store.act(actor, run_id, **args)

    def launch(self, mode="solo"):
        run_id = self.create(mode)["run"]["id"]
        if mode == "crew":
            self.store.join("net", run_id, request_id=self.key())
            self.act(run_id, "ready", {"ready": True}, "net")
        self.act(run_id, "ready", {"ready": True})
        return self.act(run_id, "launch")

    def assert_error(self, code, callback, status=None):
        with self.assertRaises(CrewError) as raised:
            callback()
        self.assertEqual(raised.exception.code, code)
        if status is not None:
            self.assertEqual(raised.exception.status, status)

    def rows(self, table, run_id):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(f"SELECT * FROM {table} WHERE run_id=?", (run_id,)).fetchall()

    def steer_to_lock(self, view):
        run_id, start = view["run"]["id"], view["run"]["started_at"]
        for tick in range(1, 301):
            target = view["state"]["target"]
            self.act(run_id, "pilot_input", {"x": target["x"], "y": target["y"]})
            self.now = start + tick * simulation.STEP
            view = self.store.view("pilot", run_id)
            if view["state"]["locked"]:
                return view
        self.fail("A genuine pointer pursuit never achieved lock.")

    def test_a_real_shared_catch_has_one_attributed_result_after_restart(self):
        view = self.steer_to_lock(self.launch("crew"))
        run_id = view["run"]["id"]
        cast = self.act(run_id, "cast", actor="net")
        self.assertEqual(cast["state"]["nets"], 2)
        self.now += 0.45
        caught = self.store.view("pilot", run_id)
        self.assertEqual(caught["state"]["phase"], "captured")
        outcome = caught["state"]["result"]
        self.assertTrue(outcome["caught"])
        self.assertEqual(outcome["cast_by"], "net")
        self.assertEqual(outcome["participants"], [
            {"actor": "pilot", "roles": ["pilot"]}, {"actor": "net", "roles": ["net"]}])
        self.assertEqual(self.store.view("net", run_id)["state"], caught["state"])
        self.store.close()
        self.now += 400
        self.store = CometCrew(self.path, clock=lambda: self.now)
        recalled = self.store.view("net", run_id)
        self.assertEqual(recalled["state"], caught["state"])
        self.assertEqual(len(self.rows("comet_results", run_id)), 1)
        self.assertEqual([event["action"] for event in recalled["history"]].count("completed"), 1)
        self.assertEqual(self.store.list_runs("pilot")[0]["result"], outcome)
        self.assertEqual(self.store.list_runs("net")[0]["result"], outcome)
        self.assertEqual(self.store.active_run_ids(), [])

    def test_large_restart_gap_replays_all_time_and_saves_one_missed_outcome(self):
        view = self.launch()
        run_id, start = view["run"]["id"], view["run"]["started_at"]
        self.assertEqual(self.store.active_run_ids(), [run_id])
        self.now = start + 12.35
        self.assertAlmostEqual(self.store.view("pilot", run_id)["state"]["elapsed"], 12.35)
        self.store.close()
        self.now = start + 100_000
        self.store = CometCrew(self.path, clock=lambda: self.now)
        missed = self.store.view("pilot", run_id)
        self.assertEqual(missed["state"]["elapsed"], 65.0)
        self.assertEqual(missed["state"]["result"]["reason"], "time")
        self.assertEqual(missed["run"]["completed_at"], start + 65)
        self.assertEqual(missed["run"]["world_ref"], {"seconds": 4321, "realm": "synthetic"})
        for _ in range(3):
            self.assertEqual(self.store.tick(run_id)["state"], missed["state"])
        self.assertEqual(len(self.rows("comet_results", run_id)), 1)

    def test_split_ticks_and_restart_catchup_are_identical_including_active_projectile(self):
        view = self.steer_to_lock(self.launch())
        run_id = view["run"]["id"]
        self.act(run_id, "lead", {"x": 0.01, "y": -0.005})
        self.act(run_id, "cast")
        self.now += 0.15
        in_flight = self.store.view("pilot", run_id)
        self.assertIsNotNone(in_flight["state"]["net"])
        backup_path = Path(self.temp.name) / "restart.sqlite"
        with closing(sqlite3.connect(self.path)) as original, closing(sqlite3.connect(backup_path)) as backup:
            original.backup(backup)
        base = self.now
        clone_now = [base]
        clone = CometCrew(backup_path, clock=lambda: clone_now[0])
        self.addCleanup(clone.close)
        for i in range(1, 31):
            self.now = base + i * simulation.STEP
            self.store.tick(run_id)
        clone_now[0] = self.now
        resumed = clone.view("pilot", run_id)
        uninterrupted = self.store.view("pilot", run_id)
        self.assertEqual(resumed["state"], uninterrupted["state"])
        self.assertEqual(resumed["run"]["result_id"], uninterrupted["run"]["result_id"])

    def test_duplicate_cast_keeps_original_receipt_and_cannot_spend_another_net(self):
        view = self.launch()
        self.assertTrue(view["state"]["castReady"])
        run_id = view["run"]["id"]
        args = {"generation": view["run"]["generation"], "sequence": view["next_sequence"],
                "request_id": "one-cast", "action": "cast", "payload": {}}
        first = self.store.act("pilot", run_id, **args)
        self.assertFalse(first["state"]["castReady"])
        self.now += 0.45
        cooling = self.store.view("pilot", run_id)
        self.assertIsNone(cooling["state"]["net"])
        self.assertFalse(cooling["state"]["castReady"])
        self.now += 0.75
        second = self.store.act("pilot", run_id, **args)
        self.assertTrue(second["state"]["castReady"])
        self.assertEqual(second["state"]["nets"], 2)
        self.assertEqual(second["receipt"]["event_id"], first["receipt"]["event_id"])
        self.assertTrue(second["receipt"]["duplicate"])
        self.assertEqual(second["next_sequence"], first["next_sequence"])
        self.store.close()
        self.store = CometCrew(self.path, clock=lambda: self.now)
        third = self.store.act("pilot", run_id, **args)
        self.assertEqual(third["state"]["nets"], 2)
        self.assertEqual(third["receipt"], second["receipt"])
        self.assertEqual([event["action"] for event in third["history"]].count("cast"), 1)

    def test_three_unlocked_casts_miss_with_one_terminal_record(self):
        view = self.launch()
        run_id = view["run"]["id"]
        for i in range(3):
            self.act(run_id, "cast")
            self.now += 1.0
            view = self.store.view("pilot", run_id)
        self.assertEqual(view["state"]["phase"], "missed")
        self.assertEqual(view["state"]["result"]["reason"], "nets")
        self.assertEqual(view["state"]["result"]["castsUsed"], 3)
        self.assertEqual(len(self.rows("comet_results", run_id)), 1)

    def test_join_changes_generation_and_requires_both_humans_ready(self):
        view = self.create("crew")
        run_id = view["run"]["id"]
        old = self.act(run_id, "ready", {"ready": True})
        self.assert_error("crew_not_ready", lambda: self.act(run_id, "launch"))
        joined = self.store.join("net", run_id, request_id="join-net")
        self.assertEqual(joined["run"]["generation"], old["run"]["generation"] + 1)
        self.assertTrue(all(not row["ready"] for row in joined["crew"]))
        self.assertEqual(joined["next_sequence"], 1)
        self.assert_error("stale_generation", lambda: self.act(run_id, "launch", generation=old["run"]["generation"]))
        self.assert_error("seat_unavailable", lambda: self.store.join("pilot", run_id, request_id="duplicate-seat"))
        self.assert_error("crew_not_ready", lambda: self.act(run_id, "launch"))
        self.act(run_id, "ready", {"ready": True})
        self.assert_error("crew_not_ready", lambda: self.act(run_id, "launch"))
        self.act(run_id, "ready", {"ready": True}, "net")
        launched = self.act(run_id, "launch")
        generation = launched["run"]["generation"]
        self.now += 2
        self.assertEqual(self.store.view("net", run_id)["run"]["generation"], generation)

    def test_membership_and_roles_cannot_be_forged_by_knowing_a_run_id(self):
        view = self.launch("crew")
        run_id = view["run"]["id"]
        before = deepcopy(view)
        for actor, action, payload in [("pilot", "cast", {}), ("pilot", "lead", {"x": 0, "y": 0}),
                                       ("net", "launch", {}), ("net", "pilot_input", {"x": 0.5, "y": 0.5})]:
            self.assert_error("forbidden_role", lambda a=actor, c=action, p=payload:
                              self.act(run_id, c, p, a), 403)
        for unknown in (run_id, "comet_no_such_run"):
            self.assert_error("not_found", lambda rid=unknown: self.store.view("stranger", rid), 404)
            self.assert_error("not_found", lambda rid=unknown: self.store.act("stranger", rid,
                generation=1, sequence=1, request_id="guess", action="cast"), 404)
        self.assertEqual(self.store.list_runs("stranger"), [])
        after = self.store.view("pilot", run_id)
        for key in ("run", "crew", "state", "history", "next_sequence"):
            self.assertEqual(after[key], before[key])

    def test_create_retry_preserves_original_server_metadata_and_request_keys_are_bound(self):
        original = self.store.create("pilot", mode="solo", request_id="creation", world_ref={"seconds": 4}, seed=1701)
        again = self.store.create("pilot", mode="solo", request_id="creation", world_ref={"seconds": 900}, seed=2)
        self.assertEqual(again["run"]["id"], original["run"]["id"])
        self.assertEqual(again["run"]["world_ref"], {"seconds": 4})
        self.assertEqual(again["state"]["seed"], 1701)
        self.assertTrue(again["receipt"]["duplicate"])
        self.assert_error("request_conflict", lambda: self.store.create("pilot", mode="crew", request_id="creation"))
        other = self.store.create("net", mode="solo", request_id="creation")
        self.assertNotEqual(other["run"]["id"], original["run"]["id"])
        first = self.act(original["run"]["id"], "ready", {"ready": True}, request_id="ready-first")
        own_other = self.create()["run"]["id"]
        self.assert_error("request_conflict", lambda: self.act(own_other, "ready", {"ready": True}, request_id="ready-first"))
        self.assertEqual(self.store.view("pilot", own_other)["next_sequence"], 1)
        self.assertEqual(first["next_sequence"], 2)

    def test_stale_sequence_and_changed_retries_do_not_consume_a_command(self):
        run_id = self.create()["run"]["id"]
        first = self.act(run_id, "ready", {"ready": True}, request_id="first-ready")
        self.assert_error("stale_sequence", lambda: self.act(run_id, "ready", {"ready": False}, sequence=1))
        self.assert_error("stale_sequence", lambda: self.act(run_id, "ready", {"ready": False}, sequence=3))
        self.assert_error("request_conflict", lambda: self.act(run_id, "ready", {"ready": False},
                                                              sequence=1, request_id="first-ready"))
        self.assertEqual(self.store.view("pilot", run_id)["next_sequence"], first["next_sequence"])

    def test_nonfinite_boolean_and_extra_controls_fail_without_a_saved_input(self):
        view = self.launch()
        run_id = view["run"]["id"]
        for bad in (True, float("nan"), float("inf"), -float("inf"), "0.5", 10**1000, -0.01, 1.01):
            self.assert_error("invalid_request", lambda value=bad: self.act(run_id, "pilot_input", {"x": value, "y": 0.5}), 400)
        for payload in ({"x": 0.5}, {"axisX": 0, "axisY": 0, "dt": 10}, {"x": 0.5, "y": 0.5, "result": True}):
            self.assert_error("invalid_request", lambda value=payload: self.act(run_id, "pilot_input", value), 400)
        for value in (True, float("nan"), 0.10001, -0.10001):
            self.assert_error("invalid_request", lambda x=value: self.act(run_id, "lead", {"x": x, "y": 0}), 400)
        for field in ("sequence", "generation"):
            self.assert_error("invalid_request", lambda name=field: self.act(run_id, "cast", **{name: True}), 400)
        self.assertEqual(self.store.view("pilot", run_id)["next_sequence"], view["next_sequence"])
        json.dumps(self.store.view("pilot", run_id), allow_nan=False)

    def test_disconnected_input_decays_to_neutral_without_pausing_or_npc_takeover(self):
        view = self.launch("crew")
        run_id, start = view["run"]["id"], view["run"]["started_at"]
        self.act(run_id, "pilot_input", {"axisX": 0.2, "axisY": 0})
        self.now = start + 0.25
        moving = self.store.view("net", run_id)
        self.assertGreater(moving["state"]["pilot"]["vx"], 0.05)
        self.now = start + 2
        coasted = self.store.view("net", run_id)
        self.assertLess(abs(coasted["state"]["pilot"]["vx"]), 0.00001)
        self.assertEqual(coasted["state"]["elapsed"], 2)
        self.assertEqual(coasted["state"]["phase"], "flight")
        self.assertEqual([row["actor"] for row in coasted["crew"]], ["pilot", "net"])
        self.assert_error("invalid_request", lambda: self.act(run_id, "pause"), 400)
        self.assertEqual(self.store.view("pilot", run_id)["state"], coasted["state"])

    def test_different_claimants_competing_for_one_net_seat_have_one_atomic_winner(self):
        run_id = self.create("crew")["run"]["id"]
        barrier = threading.Barrier(2)
        def attempt(actor):
            contender = CometCrew(self.path, clock=lambda: self.now)
            try:
                barrier.wait(timeout=3)
                try:
                    return contender.join(actor, run_id, request_id="seat-claim")
                except CrewError as error:
                    return error.code
            finally:
                contender.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt, actor) for actor in ("net-one", "net-two")]
            outcomes = [future.result(timeout=5) for future in futures]
        winners = [value for value in outcomes if isinstance(value, dict)]
        self.assertEqual(len(winners), 1)
        self.assertIn("seat_unavailable", outcomes)
        current = self.store.view("pilot", run_id)
        self.assertEqual(len(current["crew"]), 2)
        self.assertEqual(current["run"]["generation"], 2)
        self.assertEqual([event["action"] for event in current["history"]].count("joined"), 1)

    def test_duplicate_commands_from_two_connections_have_one_receipt(self):
        view = self.launch()
        run_id = view["run"]["id"]
        barrier = threading.Barrier(2)
        def attempt():
            contender = CometCrew(self.path, clock=lambda: self.now)
            try:
                barrier.wait(timeout=3)
                return contender.act("pilot", run_id, generation=view["run"]["generation"],
                    sequence=view["next_sequence"], request_id="race-cast", action="cast")
            finally:
                contender.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt) for _ in range(2)]
            outcomes = [future.result(timeout=5) for future in futures]
        self.assertEqual(sorted(value["receipt"]["duplicate"] for value in outcomes), [False, True])
        self.assertEqual(len({value["receipt"]["event_id"] for value in outcomes}), 1)
        self.assertEqual(self.store.view("pilot", run_id)["state"]["nets"], 2)

    def test_failure_to_save_receipt_rolls_back_input_event_sequence_and_simulation(self):
        before = self.launch()
        run_id = before["run"]["id"]
        count_before = len(self.rows("comet_events", run_id))
        with patch.object(self.store, "_save_receipt", side_effect=sqlite3.OperationalError("disk fault")):
            with self.assertRaises(sqlite3.OperationalError):
                self.act(run_id, "cast")
        after = self.store.view("pilot", run_id)
        for key in ("run", "crew", "state", "history", "next_sequence"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(len(self.rows("comet_events", run_id)), count_before)
        retry = self.act(run_id, "cast")
        self.assertEqual(retry["state"]["nets"], 2)

    def test_failed_result_commit_replays_and_commits_exactly_once_on_retry(self):
        view = self.launch()
        run_id = view["run"]["id"]
        self.now += 70
        original_event = self.store._event
        def failing_event(db, run, actor, role, action, now, detail):
            if action == "completed":
                raise sqlite3.OperationalError("completion fault")
            return original_event(db, run, actor, role, action, now, detail)
        with patch.object(self.store, "_event", side_effect=failing_event):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.view("pilot", run_id)
        self.assertEqual(len(self.rows("comet_results", run_id)), 0)
        missed = self.store.view("pilot", run_id)
        self.assertEqual(missed["state"]["phase"], "missed")
        self.assertEqual(len(self.rows("comet_results", run_id)), 1)

    def test_late_action_commits_elapsed_terminal_outcome_without_accepting_command(self):
        view = self.launch()
        run_id = view["run"]["id"]
        self.now += 70
        self.assert_error("wrong_phase", lambda: self.store.act("pilot", run_id,
            generation=view["run"]["generation"], sequence=view["next_sequence"],
            request_id="late-cast", action="cast"))
        after = self.store.view("pilot", run_id)
        self.assertEqual(after["state"]["phase"], "missed")
        self.assertEqual(after["next_sequence"], view["next_sequence"])
        self.assertEqual(len(self.rows("comet_results", run_id)), 1)

    def test_world_anchor_and_views_are_detached_and_clock_cannot_rewind_progress(self):
        view = self.launch()
        run_id = view["run"]["id"]
        self.now += 3
        saved = self.store.view("pilot", run_id)
        saved["run"]["world_ref"]["seconds"] = 999999
        saved["state"]["pilot"]["x"] = 999999
        self.now -= 2
        still = self.store.view("pilot", run_id)
        self.assertEqual(still["state"]["elapsed"], 3)
        self.assertEqual(still["run"]["world_ref"]["seconds"], 4321)
        self.assertLess(still["state"]["pilot"]["x"], 1)

    def test_refuses_unrelated_database_and_bounds_owned_history(self):
        unrelated = Path(self.temp.name) / "characters.sqlite"
        with closing(sqlite3.connect(unrelated)) as db:
            db.execute("CREATE TABLE characters(id INTEGER)")
        with self.assertRaises(ValueError):
            CometCrew(unrelated)
        with closing(sqlite3.connect(unrelated)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("characters",)])
        for _ in range(3):
            self.create()
        self.assertEqual(len(self.store.list_runs("pilot", limit=2)), 2)
        self.assert_error("invalid_request", lambda: self.store.list_runs("pilot", limit=51), 400)


class PureCometTests(unittest.TestCase):
    def test_lead_changes_intercept_and_is_frozen_when_net_is_cast(self):
        # Construct a single physical instant, not a saved outcome. At impact,
        # the target is 0.06 to the right of the stationary casting position.
        good = simulation.new()
        simulation.start(good)
        future = simulation.target_at(good["seed"], 0.4)
        good["pilot"].update(x=future["x"] - 0.06, y=future["y"], vx=0, vy=0)
        good["lock"] = 1
        bad = deepcopy(good)
        good["lead"] = {"x": 0.06 * simulation.NET_FLIGHT / 0.4, "y": 0}
        self.assertTrue(simulation.fire(good))
        self.assertTrue(simulation.fire(bad))
        frozen = good["net"]["lead"].copy()
        good["lead"] = {"x": -0.1, "y": 0.1}
        self.assertEqual(good["net"]["lead"], frozen)
        for _ in range(8):
            simulation.step(good)
            simulation.step(bad)
        self.assertEqual(good["phase"], "captured")
        self.assertEqual(bad["phase"], "flight")
        self.assertEqual(good["result"]["accuracy"], 100)

    def test_fixed_steps_port_the_f17_trajectory_and_hide_all_restart_internals(self):
        state = simulation.new(1701)
        simulation.start(state)
        for _ in range(200):
            simulation.step(state, {"axisX": 0.15, "axisY": -0.1})
        self.assertEqual(state["elapsed"], 10)
        self.assertEqual(state["target"], simulation.target_at(1701, 10))
        public = simulation.public(state)
        self.assertNotIn("_internal", public)
        self.assertEqual(state["_internal"]["tick"], 200)
        self.assertEqual(simulation.input_strength(0.25), 1)
        self.assertEqual(simulation.input_strength(0.75), 0)
        self.assertEqual(simulation.input_strength(100), 0)


if __name__ == "__main__":
    unittest.main()
