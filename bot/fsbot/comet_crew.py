"""Durable, server-owned F18 comet undertakings.

The HTTP layer binds a verified actor to these methods; it never accepts an actor
from a command body. This store still enforces membership, roles, generations,
sequences and idempotency. Its database is separate from live character/world
storage. ``tick`` and ``active_run_ids`` are private server operations.

Each call is one SQLite transaction. Full simulation state, accepted command,
receipt and the unique outcome are durable before a snapshot is returned.
Disconnection does not pause the mission or transfer a human seat to an NPC.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from . import comet_simulation as simulation

SCHEMA_VERSION = 1
ACTIONS = frozenset({"ready", "launch", "pilot_input", "lead", "cast"})
TERMINAL = frozenset({"captured", "missed"})
ROLE_FOR = {"launch": "pilot", "pilot_input": "pilot", "lead": "net", "cast": "net"}


class CrewError(Exception):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _text(value, name, limit=128):
    if not isinstance(value, str) or not value or len(value) > limit or value.strip() != value:
        raise CrewError("invalid_request", f"A valid {name} is required.", 400)
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise CrewError("invalid_request", f"A valid {name} is required.", 400)
    return value


def _integer(value, name, low=1, high=2**53 - 1):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CrewError("invalid_request", f"Invalid {name}.", 400)
    return value


def _number(value, name, low, high):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not low <= value <= high or not math.isfinite(value)):
        raise CrewError("invalid_request", f"Invalid {name}.", 400)
    return float(value)


def _roles(role):
    return ["pilot", "net"] if role == "solo" else [role]


def _fingerprint(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


class CometCrew:
    """A synchronous stdlib store; use a server-owned path and UTC clock.

    Connections from different processes serialize through BEGIN IMMEDIATE.
    Calls on one instance are thread-safe. Seed/world_ref are server arguments,
    never browser authority. There is deliberately no reset, result injection,
    character reward, clock adjustment or human-to-NPC takeover operation.
    """

    def __init__(self, path, clock=time.time, *, single_active=False):
        if not isinstance(single_active, bool):
            raise ValueError("The active-flight policy must be true or false.")
        self.path = str(path)
        self.clock = clock
        self.single_active = single_active
        self._lock = threading.RLock()
        self._closed = False
        if self.path != ":memory:":
            location = Path(self.path)
            if location.is_symlink():
                raise ValueError("The undertaking database must not be a symlink.")
            location.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(location, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        self._db = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._initialize()
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _transaction(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("The undertaking store is closed.")
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def _initialize(self):
        with self._transaction() as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            expected = {"comet_meta", "comet_runs", "comet_participants", "comet_requests", "comet_events", "comet_results"}
            if names:
                if names != expected:
                    raise ValueError("Refusing an unrelated or incomplete undertaking database.")
                row = db.execute("SELECT version FROM comet_meta").fetchall()
                if len(row) != 1 or row[0][0] != SCHEMA_VERSION:
                    raise ValueError("Unsupported undertaking database version.")
                return
            statements = [
                "CREATE TABLE comet_meta (version INTEGER NOT NULL)",
                """CREATE TABLE comet_runs (
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL CHECK(mode IN ('solo','crew')),
                    generation INTEGER NOT NULL, revision INTEGER NOT NULL,
                    created_at REAL NOT NULL, started_at REAL, completed_at REAL,
                    world_ref TEXT NOT NULL, simulation TEXT NOT NULL,
                    pilot_input TEXT NOT NULL, pilot_input_at REAL,
                    phase TEXT NOT NULL, result_id TEXT)""",
                """CREATE TABLE comet_participants (
                    run_id TEXT NOT NULL REFERENCES comet_runs(id), actor TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('solo','pilot','net')),
                    ready INTEGER NOT NULL DEFAULT 0, sequence INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(run_id,actor), UNIQUE(run_id,role))""",
                """CREATE TABLE comet_requests (
                    actor TEXT NOT NULL, request_id TEXT NOT NULL,
                    run_id TEXT NOT NULL REFERENCES comet_runs(id), fingerprint TEXT NOT NULL,
                    receipt TEXT NOT NULL, PRIMARY KEY(actor,request_id))""",
                """CREATE TABLE comet_events (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES comet_runs(id),
                    actor TEXT, role TEXT NOT NULL, action TEXT NOT NULL,
                    generation INTEGER NOT NULL, elapsed REAL NOT NULL, utc REAL NOT NULL,
                    detail TEXT NOT NULL)""",
                """CREATE TABLE comet_results (
                    run_id TEXT PRIMARY KEY REFERENCES comet_runs(id), id TEXT UNIQUE NOT NULL,
                    result TEXT NOT NULL, committed_at REAL NOT NULL)""",
                "CREATE INDEX comet_participants_actor ON comet_participants(actor,run_id)",
                "CREATE INDEX comet_events_run ON comet_events(run_id,id)",
                "CREATE INDEX comet_runs_phase ON comet_runs(phase)",
            ]
            for statement in statements:
                db.execute(statement)
            db.execute("INSERT INTO comet_meta(version) VALUES (?)", (SCHEMA_VERSION,))

    def close(self):
        with self._lock:
            if not self._closed:
                self._db.close()
                self._closed = True

    def _now(self):
        return _number(self.clock(), "server time", 0, 10**12)

    @staticmethod
    def _load(db, run_id):
        row = db.execute("SELECT * FROM comet_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise CrewError("not_found", "Undertaking not found.", 404)
        run = dict(row)
        for key in ("world_ref", "simulation", "pilot_input"):
            run[key] = json.loads(run[key])
        simulation.restore_profile(run["simulation"])
        return run

    @staticmethod
    def _member(db, actor, run_id):
        row = db.execute("SELECT * FROM comet_participants WHERE run_id=? AND actor=?", (run_id, actor)).fetchone()
        if row is None:
            # Use the identical response for an unknown run and a stranger's run.
            raise CrewError("not_found", "Undertaking not found.", 404)
        return dict(row)

    @staticmethod
    def _members(db, run_id):
        return [dict(row) for row in db.execute(
            "SELECT * FROM comet_participants WHERE run_id=? ORDER BY CASE role WHEN 'net' THEN 1 ELSE 0 END,actor", (run_id,))]

    @staticmethod
    def _persist(db, run):
        run["phase"] = run["simulation"]["phase"]
        db.execute("""UPDATE comet_runs SET generation=?,revision=?,started_at=?,completed_at=?,
            simulation=?,pilot_input=?,pilot_input_at=?,phase=?,result_id=? WHERE id=?""",
            (run["generation"], run["revision"], run["started_at"], run["completed_at"],
             _json(run["simulation"]), _json(run["pilot_input"]), run["pilot_input_at"],
             run["phase"], run["result_id"], run["id"]))

    @staticmethod
    def _event(db, run, actor, role, action, now, detail):
        cursor = db.execute("""INSERT INTO comet_events
            (run_id,actor,role,action,generation,elapsed,utc,detail) VALUES (?,?,?,?,?,?,?,?)""",
            (run["id"], actor, role, action, run["generation"], run["simulation"]["elapsed"], now, _json(detail)))
        return cursor.lastrowid

    @staticmethod
    def _receipt(db, actor, request_id, fingerprint, legacy_fingerprint=None):
        row = db.execute("SELECT * FROM comet_requests WHERE actor=? AND request_id=?", (actor, request_id)).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint and row["fingerprint"] != legacy_fingerprint:
            raise CrewError("request_conflict", "That request identifier already belongs to a different command.")
        receipt = json.loads(row["receipt"])
        receipt["duplicate"] = True
        return receipt

    @staticmethod
    def _save_receipt(db, actor, request_id, run, fingerprint, action, now, event_id, sequence=None):
        receipt = {"request_id": request_id, "run_id": run["id"], "action": action,
                   "generation": run["generation"], "sequence": sequence,
                   "event_id": event_id, "accepted_at": now, "duplicate": False}
        db.execute("INSERT INTO comet_requests(actor,request_id,run_id,fingerprint,receipt) VALUES (?,?,?,?,?)",
                   (actor, request_id, run["id"], fingerprint, _json(receipt)))
        return receipt

    def _complete(self, db, run, now):
        state = run["simulation"]
        if state["phase"] not in TERMINAL or run["result_id"] is not None:
            return
        result_id = run["id"] + ":result"
        outcome = deepcopy(state["result"])
        outcome.update({"id": result_id, "run_id": run["id"], "mode": run["mode"],
                        **simulation.metadata(state),
                        "participants": [{"actor": row["actor"], "roles": _roles(row["role"])}
                                         for row in self._members(db, run["id"])],
                        "cast_by": state["_internal"].get("last_cast_by") if outcome["caught"] else None})
        db.execute("INSERT INTO comet_results(run_id,id,result,committed_at) VALUES (?,?,?,?)",
                   (run["id"], result_id, _json(outcome), now))
        state["result"], run["result_id"] = outcome, result_id
        run["completed_at"] = run["started_at"] + state["elapsed"]
        self._event(db, run, None, "server", "completed", now, {"result_id": result_id, "caught": outcome["caught"]})

    def _advance(self, db, run, now):
        state = run["simulation"]
        if state["phase"] != "flight":
            return
        # Every elapsed step is replayed, including across a process restart.
        # At most 1,300 steps exist in this bounded mission. A backwards UTC
        # correction cannot rewind an accepted simulation tick or command.
        target_tick = min(round(simulation.duration(state) / simulation.STEP),
                          max(0, math.floor((now - run["started_at"]) / simulation.STEP + 1e-5)))
        changed = False
        while state["_internal"]["tick"] < target_tick and state["phase"] == "flight":
            step_at = run["started_at"] + (state["_internal"]["tick"] + 1) * simulation.STEP
            strength = (simulation.input_strength(step_at - run["pilot_input_at"])
                        if run["pilot_input_at"] is not None else 0.0)
            simulation.step(state, run["pilot_input"], strength)
            changed = True
        if changed:
            self._complete(db, run, now)
            run["revision"] += 1
            self._persist(db, run)

    def _view(self, db, actor, run, receipt=None):
        members = self._members(db, run["id"])
        own = next((row for row in members if row["actor"] == actor), None)
        rows = db.execute("""SELECT id,actor,role,action,generation,elapsed,utc,detail
            FROM comet_events WHERE run_id=? AND action NOT IN ('pilot_input','lead')
            ORDER BY id DESC LIMIT 50""", (run["id"],)).fetchall()
        history = []
        for row in reversed(rows):
            event = dict(row)
            event["detail"] = json.loads(event["detail"])
            history.append(event)
        return {
            "run": {**{key: deepcopy(run[key]) for key in
                    ("id", "mode", "generation", "revision", "world_ref", "created_at", "started_at", "completed_at", "result_id")},
                    **simulation.metadata(run["simulation"])},
            "crew": [{"actor": row["actor"], "roles": _roles(row["role"]),
                      "ready": bool(row["ready"]), "sequence": row["sequence"]} for row in members],
            "your_roles": _roles(own["role"]) if own else [],
            "next_sequence": own["sequence"] + 1 if own else None,
            "state": simulation.public(run["simulation"]), "history": history,
            "receipt": deepcopy(receipt),
        }

    def _has_active_flight(self, db, actors, now):
        """Check all participated flights under the caller's write transaction.

        The history window is deliberately irrelevant. Catch up every candidate
        first so completed flights release their seat without losing a result.
        """
        placeholders = ",".join("?" for _ in actors)
        rows = db.execute(f"""SELECT DISTINCT r.id FROM comet_runs r
            JOIN comet_participants p ON p.run_id=r.id
            WHERE r.phase='flight' AND p.actor IN ({placeholders})""", tuple(actors)).fetchall()
        active = False
        for row in rows:
            run = self._load(db, row[0])
            self._advance(db, run, now)
            active = active or run["simulation"]["phase"] == "flight"
        return active

    def create(self, actor, *, mode, request_id, world_ref=None, seed=1701, difficulty="standard"):
        actor = _text(actor, "actor")
        request_id = _text(request_id, "request identifier", 96)
        if mode not in ("solo", "crew"):
            raise CrewError("invalid_request", "Choose solo or crew.", 400)
        _integer(seed, "server seed", 0, 2**32 - 1)
        try:
            initial = simulation.new(seed, difficulty)
        except ValueError as error:
            raise CrewError("invalid_request", str(error), 400) from None
        try:
            anchor = _json(world_ref)
        except (ValueError, TypeError, RecursionError):
            raise CrewError("invalid_request", "Invalid world reference.", 400) from None
        if len(anchor.encode("utf-8")) > 4096:
            raise CrewError("invalid_request", "World reference is too large.", 400)
        # Seed and world_ref are trusted metadata selected by the server at the
        # first commit, not new user intent on an HTTP retry. Preserve the first
        # values even if the server's current world reference has moved on.
        fingerprint = _fingerprint({"action": "create", "mode": mode, "difficulty": difficulty})
        # F18 creations predate the selector and always used Standard v1. An
        # explicit Standard retry can recover that receipt; another setting
        # remains different user intent and must conflict.
        legacy = _fingerprint({"action": "create", "mode": mode}) if difficulty == "standard" else None
        rejected = None
        with self._transaction() as db:
            receipt = self._receipt(db, actor, request_id, fingerprint, legacy)
            now = self._now()
            if receipt:
                run = self._load(db, receipt["run_id"])
                self._member(db, actor, run["id"])
                self._advance(db, run, now)
                result = self._view(db, actor, run, receipt)
            elif self.single_active and self._has_active_flight(db, [actor], now):
                rejected = CrewError("active_flight", "Reopen your simulator flight or wait for its result before starting another.")
            else:
                run = {"id": "comet_" + uuid.uuid4().hex, "mode": mode,
                       "generation": 1, "revision": 1, "created_at": now,
                       "started_at": None, "completed_at": None, "result_id": None,
                       "world_ref": json.loads(anchor), "simulation": initial,
                       "pilot_input": {}, "pilot_input_at": None, "phase": "briefing"}
                db.execute("""INSERT INTO comet_runs
                    (id,mode,generation,revision,created_at,started_at,completed_at,world_ref,
                     simulation,pilot_input,pilot_input_at,phase,result_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run["id"], mode, 1, 1, now, None, None, anchor, _json(run["simulation"]), "{}", None, "briefing", None))
                role = "solo" if mode == "solo" else "pilot"
                db.execute("INSERT INTO comet_participants(run_id,actor,role) VALUES (?,?,?)", (run["id"], actor, role))
                event = self._event(db, run, actor, role, "created", now,
                                    {"mode": mode, **simulation.metadata(initial)})
                receipt = self._save_receipt(db, actor, request_id, run, fingerprint, "create", now, event)
                result = self._view(db, actor, run, receipt)
        if rejected is not None:
            raise rejected
        return result

    def join(self, actor, run_id, *, request_id):
        actor, run_id = _text(actor, "actor"), _text(run_id, "run identifier")
        request_id = _text(request_id, "request identifier", 96)
        fingerprint = _fingerprint({"action": "join", "run_id": run_id})
        with self._transaction() as db:
            run = self._load(db, run_id)
            receipt = self._receipt(db, actor, request_id, fingerprint)
            now = self._now()
            if receipt:
                self._member(db, actor, run_id)
                self._advance(db, run, now)
                result = self._view(db, actor, run, receipt)
            else:
                members = self._members(db, run_id)
                if (run["mode"] != "crew" or run["phase"] != "briefing"
                        or len(members) != 1 or any(row["actor"] == actor for row in members)):
                    raise CrewError("seat_unavailable", "That crew seat is unavailable.")
                db.execute("INSERT INTO comet_participants(run_id,actor,role) VALUES (?,?,'net')", (run_id, actor))
                db.execute("UPDATE comet_participants SET ready=0 WHERE run_id=?", (run_id,))
                run["generation"] += 1
                run["revision"] += 1
                self._persist(db, run)
                event = self._event(db, run, actor, "net", "joined", now, {})
                receipt = self._save_receipt(db, actor, request_id, run, fingerprint, "join", now, event)
                result = self._view(db, actor, run, receipt)
        return result

    @staticmethod
    def _payload(action, payload):
        payload = {} if payload is None else payload
        if not isinstance(payload, dict):
            raise CrewError("invalid_request", "A command payload must be an object.", 400)
        keys = set(payload)
        if action == "ready":
            if keys != {"ready"} or not isinstance(payload["ready"], bool):
                raise CrewError("invalid_request", "Ready must be true or false.", 400)
            return {"ready": payload["ready"]}
        if action in ("launch", "cast"):
            if keys:
                raise CrewError("invalid_request", "This command takes no controls.", 400)
            return {}
        if action == "pilot_input":
            if keys == {"x", "y"}:
                return {key: _number(payload[key], key, 0, 1) for key in ("x", "y")}
            if keys == {"axisX", "axisY"}:
                return {key: _number(payload[key], key, -1, 1) for key in ("axisX", "axisY")}
            raise CrewError("invalid_request", "Supply a normalized pointer or both steering axes.", 400)
        if action == "lead" and keys == {"x", "y"}:
            return {key: _number(payload[key], key, -0.1, 0.1) for key in ("x", "y")}
        raise CrewError("invalid_request", "Invalid net lead controls.", 400)

    def act(self, actor, run_id, *, generation, sequence, request_id, action, payload=None):
        actor, run_id = _text(actor, "actor"), _text(run_id, "run identifier")
        request_id = _text(request_id, "request identifier", 96)
        _integer(generation, "generation")
        _integer(sequence, "sequence")
        if not isinstance(action, str) or action not in ACTIONS:
            raise CrewError("invalid_request", "Unknown crew command.", 400)
        payload = self._payload(action, payload)
        fingerprint = _fingerprint({"run_id": run_id, "action": action, "generation": generation,
                                    "sequence": sequence, "payload": payload})
        rejected = None
        with self._transaction() as db:
            member = self._member(db, actor, run_id)
            run = self._load(db, run_id)
            receipt = self._receipt(db, actor, request_id, fingerprint)
            now = self._now()
            if receipt:
                self._advance(db, run, now)
                result = self._view(db, actor, run, receipt)
            else:
                if generation != run["generation"]:
                    raise CrewError("stale_generation", "The crew changed. Refresh this undertaking.")
                if sequence != member["sequence"] + 1:
                    raise CrewError("stale_sequence", "Refresh before sending the next command.")
                if ROLE_FOR.get(action) and ROLE_FOR[action] not in _roles(member["role"]):
                    raise CrewError("forbidden_role", "That control belongs to the other crew seat.", 403)
                self._advance(db, run, now)
                # A late command may discover a terminal outcome. Persist that
                # clock-driven result even though the command itself is refused.
                try:
                    self._apply(db, run, member, action, payload, now)
                except CrewError as error:
                    rejected = error
                if rejected is None:
                    db.execute("UPDATE comet_participants SET sequence=? WHERE run_id=? AND actor=?", (sequence, run_id, actor))
                    run["revision"] += 1
                    self._persist(db, run)
                    event = self._event(db, run, actor, ROLE_FOR.get(action, member["role"]), action, now, payload)
                    receipt = self._save_receipt(db, actor, request_id, run, fingerprint, action, now, event, sequence)
                    result = self._view(db, actor, run, receipt)
        if rejected is not None:
            raise rejected
        return result

    def _apply(self, db, run, member, action, payload, now):
        state = run["simulation"]
        if action == "ready":
            if state["phase"] != "briefing":
                raise CrewError("wrong_phase", "Readiness is fixed once the mission launches.")
            db.execute("UPDATE comet_participants SET ready=? WHERE run_id=? AND actor=?", (int(payload["ready"]), run["id"], member["actor"]))
            return
        if action == "launch":
            members = self._members(db, run["id"])
            if state["phase"] != "briefing":
                raise CrewError("wrong_phase", "This undertaking has already launched.")
            if len(members) != (2 if run["mode"] == "crew" else 1) or not all(row["ready"] for row in members):
                raise CrewError("crew_not_ready", "Every assigned crew member must be ready.")
            if self.single_active and self._has_active_flight(db, [row["actor"] for row in members], now):
                # Do not expose another participant's private flight identifier.
                raise CrewError("active_flight", "A crew member already has a simulator flight underway. Wait for that flight to finish.")
            simulation.start(state)
            run["started_at"] = now
            return
        if state["phase"] != "flight":
            raise CrewError("wrong_phase", "The flight controls are not active.")
        if action == "pilot_input":
            run["pilot_input"] = payload
            # After a backwards clock adjustment, accept controls at the current
            # simulation boundary rather than assigning them to an earlier tick.
            run["pilot_input_at"] = max(now, run["started_at"] + state["elapsed"])
        elif action == "lead":
            state["lead"] = payload
        elif action == "cast":
            if not simulation.fire(state):
                raise CrewError("net_not_ready", "Wait for the net to finish its cast.")
            state["_internal"]["last_cast_by"] = member["actor"]

    def view(self, actor, run_id):
        actor, run_id = _text(actor, "actor"), _text(run_id, "run identifier")
        with self._transaction() as db:
            self._member(db, actor, run_id)
            run = self._load(db, run_id)
            self._advance(db, run, self._now())
            result = self._view(db, actor, run)
        return result

    def tick(self, run_id):
        """Server-only clock operation. Do not expose this method as a route."""
        run_id = _text(run_id, "run identifier")
        with self._transaction() as db:
            run = self._load(db, run_id)
            self._advance(db, run, self._now())
            result = self._view(db, None, run)
        return result

    def active_run_ids(self):
        """Private ticker inventory; never an actor-facing list of other runs."""
        with self._transaction() as db:
            result = [row[0] for row in db.execute("SELECT id FROM comet_runs WHERE phase='flight' ORDER BY created_at,id")]
        return result

    def list_runs(self, actor, *, limit=20):
        actor = _text(actor, "actor")
        _integer(limit, "history limit", 1, 50)
        with self._transaction() as db:
            rows = db.execute("""SELECT r.id FROM comet_runs r JOIN comet_participants p
                ON r.id=p.run_id WHERE p.actor=? ORDER BY r.created_at DESC,r.id DESC LIMIT ?""", (actor, limit)).fetchall()
            result = []
            now = self._now()
            for row in rows:
                run = self._load(db, row[0])
                self._advance(db, run, now)
                member = self._member(db, actor, run["id"])
                result.append({"id": run["id"], "mode": run["mode"], "phase": run["phase"],
                    **simulation.metadata(run["simulation"]),
                    "generation": run["generation"], "created_at": run["created_at"],
                    "started_at": run["started_at"], "completed_at": run["completed_at"],
                    "your_roles": _roles(member["role"]), "result": deepcopy(run["simulation"]["result"])})
        return result
