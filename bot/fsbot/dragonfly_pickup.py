"""One authored Dragonfly outing, prepared without I/O for the shared game.

The character remains in an actual source-owned flight-deck room while the
vessel is out. The small outing record is not a general ship/world-time model.
Navigation commits room and encounter changes together. No view advances play.
"""
from copy import deepcopy
import json
from pathlib import Path

from fsbot.encounter_memory import EncounterMemory, EncounterUnavailable
from fsbot.recovery import recovering

KEY = "dragonfly_pickup_v1"
BRIDGE = "dragonfly_flight_deck"
BRIEFING = "lounge_conference_room_a"
VELA_KEY = "vela_table_v1"
IMAGE = "https://future-sky.net/assets/images/world/manzo/dragonfly/flight_deck/v1/flight.png"
SCRIPT = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
TABLE = json.loads(Path(__file__).with_name("vela_table.json").read_text(encoding="utf-8"))
ORDER_IDS = tuple(row["id"] for row in TABLE["observations"])
PHASES = ("aboard", "outbound", "approach", "second_pass", "caught", "secured", "docked", "returned")
COMMANDS = ("board dragonfly", "inspect approach card", "inspect net", "launch",
            "follow the chart", "catch on vela's call", "hold one pass",
            "secure pickup", "return to dock", "leave ship", "give the report",
            "read flight log")
ROOM = {
    "title": "Dragonfly — Flight Deck",
    "description": "The approach card is clipped beside the pilot’s seat. The net reel is somewhere aft. "
                   "Use !vela to attend to the flight and its current commands.",
    "era": "Manzo", "exits": {}, "image": IMAGE, "items": [],
    "content_owner": KEY,
}


def register_room(rooms):
    """Register authored content in memory; preserve any existing room contents."""
    existing = rooms.get(BRIDGE)
    if existing is not None:
        if (not isinstance(existing, dict) or existing.get("content_owner") != KEY
                or existing.get("exits") != {}):
            raise EncounterUnavailable("The Dragonfly flight-deck location is already in use.")
        return
    rooms[BRIDGE] = deepcopy(ROOM)


def _require(ok, message):
    if not ok:
        raise EncounterUnavailable(message)


def _ready(ch):
    if not isinstance(ch, dict) or not isinstance(ch.get("extra", {}), dict):
        return False
    flags = ch.get("flags") or {}
    threads = ch.get("extra", {}).get("thread_nodes") or {}
    return (isinstance(flags, dict) and isinstance(threads, dict)
            and not flags.get("in_combat") and not ch.get("in_cube") and not recovering(ch)
            and not threads.get("active_thread_node") and not threads.get("active_encounter_id")
            and threads.get("pending_answer") is None)


def state_of(ch):
    extra = ch.get("extra", {})
    _require(isinstance(extra, dict), "Your flight record is unavailable.")
    if KEY not in extra:
        return None
    record = extra[KEY]
    _require(isinstance(record, dict), "Your flight record is unavailable.")
    phase, orders, outcome = record.get("phase"), record.get("orders"), record.get("outcome")
    _require(type(record.get("version")) is int and record["version"] == 1
             and phase in PHASES and isinstance(orders, list)
             and all(isinstance(x, str) and x in ORDER_IDS for x in orders)
             and len(set(orders)) == len(orders)
             and outcome in (None, "first_pass", "later_pass", "empty_return")
             and type(record.get("recorded")) is bool and type(record.get("reported")) is bool
             and type(record.get("heard_third")) is bool,
             "Your flight record is unavailable.")
    if phase in ("aboard", "outbound", "approach", "second_pass"):
        _require(outcome is None and not record["reported"], "Your flight record is unavailable.")
    if phase in ("aboard", "outbound", "approach"):
        _require(not record["recorded"], "Your flight record is unavailable.")
    if phase in ("aboard", "outbound"):
        _require(not record["heard_third"], "Your flight record is unavailable.")
    if phase in ("approach", "second_pass", "caught", "secured") or record["recorded"]:
        _require(record["heard_third"], "Your flight record is unavailable.")
    if phase == "aboard":
        _require(not orders, "Your flight record is unavailable.")
    if phase == "second_pass":
        _require(record["recorded"], "Your flight record is unavailable.")
    if phase in ("caught", "secured"):
        _require(outcome in ("first_pass", "later_pass") and not record["reported"],
                 "Your flight record is unavailable.")
    if phase in ("docked", "returned"):
        _require(outcome is not None, "Your flight record is unavailable.")
    if phase != "returned":
        _require(not record["reported"], "Your flight record is unavailable.")
    if outcome in ("first_pass", "later_pass"):
        _require(record["heard_third"] and record["recorded"] == (outcome == "later_pass"),
                 "Your flight record is unavailable.")
    if outcome == "first_pass":
        _require("runup" in orders, "Your flight record is unavailable.")
    return record


def _shared(ch):
    memory = EncounterMemory.read(ch, VELA_KEY)
    _require("invited" in memory.seen, "There is no Dragonfly crew call available to you.")
    return [key for key in ORDER_IDS if key in memory.shared]


def _orders(ch, record):
    # Before launch the crew's current shared card is available for inspection.
    # Once departed, later table edits cannot rewrite the card actually flown.
    return _shared(ch) if not record or record["phase"] == "aboard" else list(record["orders"])


def card(ch, record):
    orders = _orders(ch, record)
    heading = "Dragonfly · Departure card" if record and record["phase"] != "aboard" else "Dragonfly · Working approach card"
    return heading + "\n" + "\n".join(
        row["order"] if row["id"] in orders else row["draft"] for row in TABLE["observations"])


def _outcome(record):
    if record["phase"] == "caught":
        return ("The net is holding a pickup from the first pass; it still needs securing."
                if record["outcome"] == "first_pass" else
                "The net is holding a pickup after one additional circuit; it still needs securing. "
                "The third note was deliberately recorded.")
    return {"first_pass": "One pickup secured on the first pass.",
            "later_pass": "One pickup secured after one additional circuit; the third note was deliberately recorded.",
            "empty_return": "Dragonfly returned without a pickup."}.get(record["outcome"],
            "The outing is still in progress; no secured pickup has been recorded.")


def flight_log(ch, record):
    if not record:
        return []
    if record["phase"] == "aboard":
        return ["Dragonfly Rescue · You have boarded for this outing. Departure is still your choice.", card(ch, record)]
    notes = ["Dragonfly Rescue · " + _outcome(record), card(ch, record)]
    if record["phase"] in ("approach", "second_pass", "caught", "secured", "docked", "returned"):
        # An early outbound abort has not witnessed the anomaly.
        if record.get("heard_third", False):
            notes.append("You heard an extra note after the beacon’s familiar pair. Its source is unknown.")
    if record["recorded"] and record["outcome"] != "later_pass":
        notes.append("Your flight log contains the third note recorded during the additional circuit.")
    if record["outcome"] is not None:
        notes.append("The crew has heard your flight report." if record["reported"] else
                     "Your flight report has not been given. It can wait until you return to the briefing.")
    return notes


def _commands(ch, record):
    room = ch.get("current_room")
    if not record:
        return ["board dragonfly"] if room == BRIEFING else []
    if record["phase"] == "returned":
        return ["read flight log", "inspect approach card"] + (
            ["give the report"] if room == BRIEFING and not record["reported"] else [])
    _require(room == BRIDGE, "Your place aboard Dragonfly has changed. Check your current location.")
    base = ["inspect approach card", "inspect net", "read flight log"]
    actions = {
        "aboard": ["launch", "leave ship"],
        "outbound": ["follow the chart", "return to dock"],
        "approach": (["catch on vela's call"] if "runup" in record["orders"] else [])
                    + ["hold one pass", "return to dock"],
        "second_pass": ["catch on vela's call", "return to dock"],
        "caught": ["secure pickup"],
        "secured": ["return to dock"],
        "docked": ["leave ship"],
    }
    return actions[record["phase"]] + base


def _scene(ch, record):
    phase = record["phase"]
    if phase == "aboard":
        return SCRIPT["boarded"] + ("\n\n" + SCRIPT["boarded_runup"] if "runup" in _shared(ch) else "")
    if phase == "outbound":
        return SCRIPT["launch"]
    if phase == "approach":
        scene = SCRIPT["approach"] + "\n\n" + SCRIPT[
            "approach_runup" if "runup" in record["orders"] else "approach_short"]
        if "contact" in record["orders"]:
            scene += "\n\nThe clearance line you shared leaves space between the bow and the crossing."
        if "gap" in record["orders"]:
            scene += "\n\nAt the reel, they keep a hand off the switch until Vela calls the lit pass—just as you agreed."
        return scene
    if phase == "second_pass":
        return SCRIPT["held_pass"]
    if phase == "caught":
        return SCRIPT["caught_later" if record["outcome"] == "later_pass" else "caught_first"]
    if phase == "secured":
        return SCRIPT["secured"]
    if phase == "docked":
        return SCRIPT["empty_return" if record["outcome"] == "empty_return" else "loaded_return"]
    suffix = {"first_pass": "first", "later_pass": "later", "empty_return": "empty"}[record["outcome"]]
    scene = SCRIPT[("report_ack_" if record["reported"] else "report_pending_") + suffix]
    if record["outcome"] == "empty_return" and record["recorded"]:
        scene += ("\n\nThe recording is still in your console. You can include it when you give the report."
                  if not record["reported"] else
                  "\n\nThe crew listened to the third note you recorded before returning empty. Its source remains unknown.")
    return scene


def extend_view(ch, existing):
    """Project current story truth through the existing encounter channel."""
    try:
        if not _ready(ch):
            return None
        _shared(ch)
        record = state_of(ch)
        commands = _commands(ch, record)
        view = deepcopy(existing)
        if not record:
            view["commands"] += commands
            if commands:
                view["message"] += ("\n\nThe card can go aboard when you are ready. "
                                    "Board Dragonfly to take the pilot’s seat for this outing; you can still leave before launch.")
            return view
        # A completed job no longer projects the old 'crew call open' line.
        view["journal"] = [note for note in view.get("journal", [])
                           if not note.startswith("Dragonfly Rescue · Crew call open")]
        view["journal"] += flight_log(ch, record)
        if record["phase"] != "returned":
            view.update(message=_scene(ch, record), commands=commands, at_table=False,
                        at_briefing=False, at_flight=True, flight_stage=record["phase"])
        else:
            view["commands"] += commands
            view["at_flight"] = False
            if ch.get("current_room") == BRIEFING:
                view["message"] = _scene(ch, record) + "\n\n" + card(ch, record)
        return view
    except EncounterUnavailable:
        return None


def prepare(ch, command):
    """Validate an explicit action and return a detached character plus prose.

    The caller commits this through Navigation's guarded transaction so room and
    record cannot diverge on a failed save. A passive action returns the original.
    """
    _require(_ready(ch), "Another encounter or your condition needs attention before this outing.")
    _shared(ch)
    record = state_of(ch)
    command = " ".join(command.lower().split()) if isinstance(command, str) else ""
    _require(command in _commands(ch, record), "That flight action is unavailable now. Check the current commands.")
    if command == "inspect approach card":
        return ch, card(ch, record)
    if command == "inspect net":
        return ch, SCRIPT["net"]
    if command == "read flight log":
        return ch, "\n\n".join(flight_log(ch, record))
    updated = deepcopy(ch)
    extra = updated.setdefault("extra", {})
    if command == "board dragonfly":
        extra[KEY] = {"version": 1, "phase": "aboard", "orders": [], "outcome": None,
                      "recorded": False, "reported": False, "heard_third": False}
        updated["current_room"] = BRIDGE
        return updated, _scene(updated, extra[KEY]) + "\n\n" + card(updated, extra[KEY])
    current = extra[KEY]
    if command == "launch":
        current.update(phase="outbound", orders=_shared(ch))
    elif command == "follow the chart":
        current.update(phase="approach", heard_third=True)
    elif command == "hold one pass":
        current.update(phase="second_pass", recorded=True)
    elif command == "catch on vela's call":
        current.update(phase="caught", outcome="later_pass" if record["phase"] == "second_pass" else "first_pass")
    elif command == "secure pickup":
        current["phase"] = "secured"
    elif command == "return to dock":
        current.update(phase="docked", outcome=record["outcome"] or "empty_return")
    elif command == "leave ship":
        updated["current_room"] = BRIEFING
        if record["phase"] == "aboard":
            del extra[KEY]
            return updated, SCRIPT["stand_down"]
        current["phase"] = "returned"
        return updated, SCRIPT["disembark"] + "\n\n" + _scene(updated, current)
    elif command == "give the report":
        current["reported"] = True
        suffix = {"first_pass": "first", "later_pass": "later", "empty_return": "empty"}[current["outcome"]]
        message = SCRIPT["report_" + suffix]
        if current["outcome"] == "empty_return" and current["heard_third"]:
            message += ("\n\nYou play the third note you recorded before turning home. "
                        "The crew listens. Its source remains unknown."
                        if current["recorded"] else
                        "\n\nYou tell them about the extra note in your headset. There is no recording to play. "
                        "Vela writes heard beside the familiar pair and leaves its source blank.")
        state_of(updated)
        return updated, message
    state_of(updated)
    return updated, _scene(updated, current)
