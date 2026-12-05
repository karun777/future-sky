"""Efiishent's trained reading of observable conditions in his present room."""
from copy import deepcopy

from fsbot.encounter_memory import EncounterMemory, EncounterUnavailable
from fsbot.recovery import recovering
from fsbot.vela import BRIEFING, KEY, TABLE

SKILL = "vibe"

# An authored first impression before current local forces and events are felt.
ATMOSPHERES = {
    "lounge_main_floor": 68,
    "neptune_lounge": 61,
    "dock_gate": 44,
    "lounge_stardock_overlook": 56,
    "pod_room": 48,
    TABLE: 54,
    BRIEFING: 47,
}


def grant_founder_skill(storage, controller):
    """Backfill the established character once using his verified controller binding."""
    character = storage.characters.get(controller)
    if (not controller or not isinstance(character, dict)
            or character.get("id") != controller
            or str(character.get("name", "")).casefold() != "efiishent"):
        return
    flags = character.get("flags", {})
    if not isinstance(flags, dict):
        raise ValueError("Invalid character flags")
    learned = flags.get("unlocked_commands", [])
    if not isinstance(learned, list):
        raise ValueError("Invalid character skills")
    if SKILL in learned:
        return
    updated = deepcopy(character)
    updated.setdefault("flags", {})["unlocked_commands"] = [*learned, SKILL]
    storage.characters[controller] = updated
    try:
        storage.save_characters()
    except Exception:
        storage.characters[controller] = character
        raise


def _insight(character, room, stage, score):
    if character.get("flags", {}).get("in_combat"):
        return "Your attention keeps snapping back to the fight. The room beyond it is hard to read."
    if room == "lounge_stardock_overlook":
        if stage == "drifting":
            return "The drill is skating sideways with each turn of the rock. More thrust along the bore would widen the groove. A short lateral burn would seat it."
        if stage == "loaded":
            return "The cradle light holds steady through the next docking flare. The core is secure. The part still waiting on you is the manifest at Customs."
        if stage == "signed":
            return "Each docking flare catches the same ridge on the asteroid. You can use that returning flash to time the sampling tug’s approach."
    if room == "dock_gate" and stage == "loaded":
        return "The scanner has already followed the cradle through. The clerk is still looking at your hands. It’s the core manifest they’re waiting for."
    if room in (TABLE, BRIEFING):
        try:
            memory = EncounterMemory.read(character, KEY)
        except EncounterUnavailable:
            memory = None
        if memory and "invited" in memory.seen:
            if room == BRIEFING and set(memory.seen).intersection({"contact", "runup", "gap"}) - set(memory.shared):
                return "They’re reading from the approach card. You’ve seen something at the chart that hasn’t reached that card yet. There’s a pause where you could speak."
            if room == TABLE and "beacon" in memory.seen:
                return "You recognise Vela’s double tap. Watch where her finger rests afterwards. That’s where she wants your eyes on the chart."
    if room == "lounge_main_floor":
        return "At the break in the music, the dancers turn towards the booth. Two people at the edge keep talking through their half-hug. You can feel how much privacy a dance floor gives a quiet deal."
    if room == "dock_gate":
        return "The scanners sweep at an even pace. Listen between passes and you can hear travellers laughing on the far side. The tightness here belongs to the wait."
    if room == "pod_room":
        return "The knocking repeats behind the wall, well past the hatch. You can place the construction outside the pod. The sound feels different once you know where to listen."
    if score < 38:
        return "You can feel the strain. Nothing you can pick out here tells you where it started."
    return "You stay with the first impression for another breath. Nothing more definite comes through."


def reading(world, uid, *, detailed=False):
    character = world.storage.characters.get(uid)
    if not isinstance(character, dict) or character.get("in_cube") or recovering(character):
        return None
    flags = character.get("flags") or {}
    learned = flags.get("unlocked_commands") if isinstance(flags, dict) else None
    if not isinstance(learned, list) or SKILL not in learned:
        return None
    room = character.get("current_room")
    definition = getattr(world.storage, "rooms", {}).get(room)
    if not room or not isinstance(definition, dict):
        return None
    stage = None
    if room in {"dock_gate", "lounge_stardock_overlook"}:
        stage = world.markets.undertaking_stage(uid)
    balance = world.fabric.balance([("room", room)])
    # New or quiet rooms keep their authored footing. Recent participation can
    # colour a reading without a single observation swinging it to an extreme.
    shift = round(24 * (balance.grace - balance.entropy) / (6 + balance.grace + balance.entropy))
    stress = 34 if flags.get("in_combat") else 0
    if room == "lounge_stardock_overlook" and stage == "drifting":
        stress += 22
    score = max(0, min(100, ATMOSPHERES.get(room, 50) + shift - stress))
    label = ("On edge" if score < 35 else "Uneasy" if score < 47 else
             "Mixed" if score < 57 else "At ease" if score < 75 else "In sync")
    value = {"room": room, "score": score, "label": label}
    if detailed:
        value["insight"] = _insight(character, room, stage, score)
    return value
