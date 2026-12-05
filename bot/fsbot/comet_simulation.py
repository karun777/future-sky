"""The bounded F18 comet simulation, ported from the F17 practice engine.

All state, including cooldowns and the fixed-step counter, is serializable.
This module has no clock, storage, randomness, character, or network authority.
The undertaking store supplies accepted controls and advances the 20 Hz clock.
"""

from __future__ import annotations

from copy import deepcopy
import math

STEP = 0.05
DURATION = 65.0
ASPECT = 16 / 9
NET_FLIGHT = 0.38
LOCK_REQUIRED = 0.72
INPUT_HOLD = 0.25
INPUT_TIMEOUT = 0.75

# Only these three tolerances differ between simulator settings. The complete
# effective profile is copied into each run; tuning a later catalog never
# changes a saved run. These v1 defaults also describe pre-F19 F18 recordings.
_STANDARD_RULES_V1 = {
    "duration": 65.0, "nets": 3, "tracking_radius": 0.11,
    "drift_limit": 0.27, "lock_gain": 1.65, "lock_loss": 0.9,
    "lock_required": 0.72, "capture_radius": 0.083,
    "net_flight": 0.38, "cooldown": 0.95,
}
_PROFILES = {
    "guided": {"label": "Guided", "version": 1, "rules": {
        **_STANDARD_RULES_V1, "tracking_radius": 0.15,
        "capture_radius": 0.115, "lock_gain": 2.1}},
    "standard": {"label": "Standard", "version": 1,
                 "rules": dict(_STANDARD_RULES_V1)},
    "expert": {"label": "Expert", "version": 1, "rules": {
        **_STANDARD_RULES_V1, "tracking_radius": 0.085,
        "capture_radius": 0.055, "lock_gain": 1.2}},
}


def difficulty_catalog():
    """Detached labels for the server's exact, versioned difficulty allowlist."""
    return [{"id": key, "label": value["label"], "version": value["version"]}
            for key, value in _PROFILES.items()]


def _profile(difficulty):
    if not isinstance(difficulty, str) or difficulty not in _PROFILES:
        raise ValueError("Choose Guided, Standard or Expert simulator difficulty.")
    selected = _PROFILES[difficulty]
    return ({"id": difficulty, "label": selected["label"], "version": selected["version"]},
            deepcopy(selected["rules"]))


def restore_profile(state):
    """Pin an old F18 recording to its original Standard v1 rules in memory.

    The ordinary transaction persists this addition when that run next changes.
    A completed historic result is never rewritten just to attach a label.
    """
    internal = state["_internal"]
    if "rules" not in internal:
        if "difficulty" in state:
            raise ValueError("The saved simulator profile is incomplete.")
        internal["rules"] = deepcopy(_STANDARD_RULES_V1)
        state["difficulty"] = {"id": "standard", "label": "Standard", "version": 1}
    elif "difficulty" not in state:
        raise ValueError("The saved simulator profile is incomplete.")
    state["purpose"] = "simulator"


def metadata(state):
    return {"purpose": "simulator", "difficulty": deepcopy(state.get("difficulty",
            {"id": "standard", "label": "Standard", "version": 1}))}


def rules(state):
    return state["_internal"].get("rules", _STANDARD_RULES_V1)


def duration(state):
    return rules(state)["duration"]


def clamp(value, low, high):
    return max(low, min(high, value))


def distance(a, b):
    return math.hypot((a["x"] - b["x"]) * ASPECT, a["y"] - b["y"])


def target_at(seed, elapsed):
    offset = ((seed % 997) / 997) * math.pi * 2
    a = elapsed * 0.37 + offset
    b = elapsed * 0.53 + offset * 0.7
    return {
        "x": 0.5 + math.sin(a) * 0.29,
        "y": 0.44 + math.sin(b) * 0.19 + math.sin(a * 1.7) * 0.025,
        "vx": math.cos(a) * 0.29 * 0.37,
        "vy": math.cos(b) * 0.19 * 0.53 + math.cos(a * 1.7) * 0.025 * 0.37 * 1.7,
    }


def new(seed=1701, difficulty="standard"):
    descriptor, effective = _profile(difficulty)
    return {
        "purpose": "simulator", "difficulty": descriptor,
        "phase": "briefing", "elapsed": 0.0, "remaining": effective["duration"],
        "target": target_at(seed, 0),
        "pilot": {"x": 0.5, "y": 0.5, "vx": 0.0, "vy": 0.0},
        "lock": 0.0, "locked": False, "nets": effective["nets"], "net": None,
        "lastCast": None, "result": None,
        "message": "Follow the comet. Match its drift. Cast on cyan.",
        "title": "Catch the comet", "range": 0, "near": False,
        "drift": 0.0, "seed": seed, "lead": {"x": 0.0, "y": 0.0},
        "_internal": {"version": 1, "rules": effective, "tick": 0, "cooldown": 0.0,
                      "message_time": 0.0, "last_signal": ""},
    }


def public(state):
    snapshot = deepcopy({key: value for key, value in state.items() if key != "_internal"})
    snapshot.update(metadata(state))
    snapshot["castReady"] = (state["phase"] == "flight" and state["nets"] > 0
                             and state["net"] is None
                             and state["_internal"]["cooldown"] <= 1e-9)
    return snapshot


def say(state, message, seconds=1.6):
    state["message"] = message
    state["_internal"]["message_time"] = seconds


def start(state):
    if state["phase"] != "briefing":
        return False
    state["phase"] = "flight"
    say(state, "Take the line.", 1.8)
    return True


def fail(state, reason):
    state["phase"] = "missed"
    state["result"] = {"caught": False, "reason": reason,
                       "elapsed": state["elapsed"], "castsUsed": rules(state)["nets"] - state["nets"]}
    state["net"] = None
    state["locked"] = False
    state["title"] = "Comet away"
    casts = "Three" if rules(state)["nets"] == 3 else str(rules(state)["nets"])
    state["message"] = (f"{casts} casts. One slippery comet. Come around."
                        if reason == "nets" else "The window closed. Take another run.")


def fire(state):
    internal = state["_internal"]
    effective = rules(state)
    if (state["phase"] != "flight" or state["nets"] <= 0
            or state["net"] is not None or internal["cooldown"] > 1e-9):
        return False
    pilot, lead = state["pilot"], state["lead"]
    state["nets"] -= 1
    # Lead is an offset at nominal impact time. Freeze it in this projectile;
    # the net operator cannot move an already cast net by changing the dial.
    state["net"] = {
        "x": pilot["x"], "y": pilot["y"], "age": 0.0,
        "vx": pilot["vx"] + lead["x"] / effective["net_flight"],
        "vy": pilot["vy"] + lead["y"] / effective["net_flight"],
        "lock": state["lock"], "startX": pilot["x"], "startY": pilot["y"],
        "lead": deepcopy(lead),
    }
    internal["cooldown"] = effective["cooldown"]
    say(state, "Net away.", 0.8)
    return True


def input_strength(age):
    """A released/disconnected pilot coasts, then steers neutrally by 0.75s."""
    return clamp((INPUT_TIMEOUT - max(0.0, age)) / (INPUT_TIMEOUT - INPUT_HOLD), 0.0, 1.0)


def step(state, controls=None, strength=1.0):
    if state["phase"] != "flight":
        return
    controls = controls or {}
    internal = state["_internal"]
    effective = rules(state)
    internal["tick"] += 1
    state["elapsed"] = min(effective["duration"], internal["tick"] * STEP)
    state["remaining"] = max(0.0, effective["duration"] - state["elapsed"])
    internal["cooldown"] = max(0.0, internal["cooldown"] - STEP)
    internal["message_time"] = max(0.0, internal["message_time"] - STEP)
    state["target"] = target_at(state["seed"], state["elapsed"])
    pilot = state["pilot"]
    if "x" in controls:
        dx = clamp((clamp(controls["x"], 0.05, 0.95) - pilot["x"]) * 8, -0.56, 0.56)
        dy = clamp((clamp(controls["y"], 0.08, 0.88) - pilot["y"]) * 8, -0.78, 0.78)
    else:
        ax, ay = controls.get("axisX", 0.0), controls.get("axisY", 0.0)
        divisor = max(1.0, math.hypot(ax, ay))
        dx, dy = ax / divisor * 0.45, ay / divisor * 0.65
    response = 1 - math.exp(-STEP * 12)
    pilot["vx"] += (dx * strength - pilot["vx"]) * response
    pilot["vy"] += (dy * strength - pilot["vy"]) * response
    pilot["x"] = clamp(pilot["x"] + pilot["vx"] * STEP, 0.05, 0.95)
    pilot["y"] = clamp(pilot["y"] + pilot["vy"] * STEP, 0.08, 0.88)
    if (pilot["x"] == 0.05 and pilot["vx"] < 0) or (pilot["x"] == 0.95 and pilot["vx"] > 0):
        pilot["vx"] = 0.0
    if (pilot["y"] == 0.08 and pilot["vy"] < 0) or (pilot["y"] == 0.88 and pilot["vy"] > 0):
        pilot["vy"] = 0.0
    gap = distance(pilot, state["target"])
    drift = math.hypot((pilot["vx"] - state["target"]["vx"]) * ASPECT,
                       pilot["vy"] - state["target"]["vy"])
    state["range"] = math.floor(gap * 1000 + 0.5)
    state["near"], state["drift"] = gap < effective["tracking_radius"], drift
    tracking = state["near"] and drift < effective["drift_limit"]
    state["lock"] = clamp(state["lock"] + STEP * (effective["lock_gain"] if tracking
                                               else -effective["lock_loss"]), 0.0, 1.0)
    state["locked"] = state["lock"] >= effective["lock_required"]
    if state["lastCast"]:
        state["lastCast"]["age"] += STEP
        if state["lastCast"]["age"] > 1.3:
            state["lastCast"] = None
    net = state["net"]
    if net:
        net["age"] += STEP
        net["x"] = net["startX"] + net["vx"] * net["age"]
        net["y"] = net["startY"] + net["vy"] * net["age"]
        if net["age"] + 1e-9 >= effective["net_flight"]:
            error = distance(net, state["target"])
            caught = net["lock"] >= effective["lock_required"] and error <= effective["capture_radius"]
            state["lastCast"] = {"x": net["x"], "y": net["y"], "age": 0.0, "caught": caught}
            state["net"] = None
            if caught:
                state["phase"], state["title"] = "captured", "Comet caught"
                state["message"] = "Got it. That'll travel."
                state["result"] = {"caught": True,
                    "accuracy": math.floor(clamp(1 - error / effective["capture_radius"], 0, 1) * 100 + 0.5),
                    "elapsed": state["elapsed"], "castsUsed": effective["nets"] - state["nets"]}
                return
            state["lock"], state["locked"] = 0.0, False
            say(state, "Wait for cyan. Then cast." if net["lock"] < effective["lock_required"]
                else "Just wide. Match the drift.", 2.2)
            if state["nets"] == 0:
                fail(state, "nets")
                return
    if state["remaining"] <= 0:
        fail(state, "time")
        return
    if internal["message_time"] <= 1e-9:
        signal = ("Net ready. Your call." if state["locked"] else
                  "Hold her steady." if tracking else
                  "Match its drift." if state["near"] else "Bring the ring alongside.")
        if signal != internal["last_signal"]:
            state["message"], internal["last_signal"] = signal, signal
