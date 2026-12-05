"use strict";

// Exercise the shipped simulation with deterministic inputs, not a second model.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const source = process.env.FS_COMET_SOURCE || path.join(__dirname, "../tools/authoring/w4f17");
const {createGame, constants} = require(path.join(source, "comet-engine.js"));

function advance(game, seconds, control = {}) {
  let left = seconds;
  while (left > 1e-9) {
    const dt = Math.min(0.025, left);
    game.step(dt, typeof control === "function" ? control(game.snapshot()) : control);
    left -= dt;
  }
  return game.snapshot();
}

function started(options = {}) {
  const game = createGame({seed: 70417, ...options});
  game.start();
  assert.equal(game.snapshot().phase, "flight");
  return game;
}

function finiteState(snapshot) {
  for (const field of ["elapsed", "remaining", "lock", "nets"]) {
    assert.equal(Number.isFinite(snapshot[field]), true, field);
  }
  for (const body of ["pilot", "target"]) {
    for (const field of ["x", "y", "vx", "vy"]) {
      assert.equal(Number.isFinite(snapshot[body][field]), true, body + "." + field);
    }
    assert.ok(snapshot[body].x >= 0 && snapshot[body].x <= 1, body + " x bounds");
    assert.ok(snapshot[body].y >= 0 && snapshot[body].y <= 1, body + " y bounds");
  }
  assert.ok(snapshot.lock >= 0 && snapshot.lock <= 1, "lock bounds");
}

const track = state => ({x: state.target.x, y: state.target.y});
function acquire(game, threshold = 1) {
  for (let i = 0; i < 800; i++) {
    const state = game.snapshot();
    if (state.lock >= threshold) return state;
    game.step(0.025, track(state));
  }
  assert.fail("Following the moving target never acquired lock");
}

test("briefing is passive, a round expires without auto-winning, and completion is terminal", () => {
  assert.equal(createGame().snapshot().remaining, 65);
  const game = createGame({seed: 70417, duration: 5});
  const opening = game.snapshot();
  assert.equal(opening.phase, "briefing");
  advance(game, 1, {axisX: 1});
  game.fire();
  assert.deepEqual(game.snapshot(), opening);
  game.start();
  advance(game, 4.9, {x: 0, y: 1});
  assert.equal(game.snapshot().phase, "flight");
  advance(game, 0.2, {x: 0, y: 1});
  const result = game.snapshot();
  assert.equal(result.phase, "missed");
  assert.equal(result.remaining, 0);
  game.fire();
  game.start();
  advance(game, 10, {x: result.target.x, y: result.target.y});
  assert.deepEqual(game.snapshot(), result, "terminal frames and start cannot replay a result");
});

test("elapsed time is bounded per step and invalid deltas do not corrupt the round", () => {
  const game = started();
  const before = game.snapshot();
  game.step(10, {axisX: 1, axisY: 1});
  const advanced = game.snapshot();
  assert.ok(advanced.elapsed > before.elapsed);
  assert.ok(advanced.elapsed - before.elapsed <= 0.050000001);
  for (const dt of [-1, NaN, Infinity, -Infinity]) {
    game.step(dt, {});
    finiteState(game.snapshot());
    assert.deepEqual(game.snapshot(), advanced, "invalid elapsed time must be ignored");
  }
  advance(game, 5, {axisX: -1, axisY: -1});
  finiteState(game.snapshot());
  advance(game, 5, {x: 1, y: 1});
  finiteState(game.snapshot());
});

test("axis and pointer controls move the pilot toward the chosen position and remain bounded", () => {
  const game = started();
  const initial = game.snapshot().pilot;
  advance(game, 0.5, {axisX: 1, axisY: 0});
  const right = game.snapshot().pilot;
  assert.ok(right.x > initial.x);
  assert.equal(right.y, initial.y);
  advance(game, 0.8, {axisX: -1, axisY: -1});
  const upperLeft = game.snapshot().pilot;
  assert.ok(upperLeft.x < right.x);
  assert.ok(upperLeft.y < right.y);
  advance(game, 2, {x: 0.3, y: 0.4});
  const aimed = game.snapshot().pilot;
  assert.ok(Math.abs(aimed.x - 0.3) < 0.01);
  assert.ok(Math.abs(aimed.y - 0.4) < 0.01);
  advance(game, 3, {x: -100, y: 100});
  finiteState(game.snapshot());
  const edge = game.snapshot().pilot;
  assert.ok(edge.x < 0.3 && edge.y > 0.4);
  advance(game, 0.5, {x: NaN, y: Infinity, axisX: NaN, axisY: Infinity});
  finiteState(game.snapshot());
});

test("a cast needs both accumulated lock and a delayed geometric interception", () => {
  for (const mode of ["tracked", "too_early", "wide"]) {
    const game = started();
    let state = acquire(game, mode === "too_early" ? 0.15 : 1);
    if (mode === "wide") {
      // Turn away after acquiring lock: readiness alone must not guarantee a hit.
      advance(game, 0.2, {
        axisX: state.target.x > 0.5 ? -1 : 1,
        axisY: state.target.y > 0.5 ? -1 : 1,
      });
    }
    state = game.snapshot();
    if (mode === "too_early") {
      assert.ok(state.near, "the early throw is aligned but not yet locked");
      assert.ok(state.lock < constants.lockRequired);
    } else {
      assert.ok(state.lock >= constants.lockRequired);
    }
    assert.equal(game.fire(), true);
    assert.equal(game.snapshot().phase, "flight", "firing is not an immediate catch");
    assert.equal(game.snapshot().nets, 2);
    assert.equal(game.fire(), false, "an in-flight net cannot be duplicated");
    advance(game, constants.netFlight - 0.03, track);
    assert.equal(game.snapshot().phase, "flight", "interception must wait for net travel");
    advance(game, 0.06, track);
    const resolved = game.snapshot();
    assert.equal(resolved.net, null);
    assert.equal(resolved.lastCast.caught, mode === "tracked", mode);
    assert.equal(resolved.phase, mode === "tracked" ? "captured" : "flight", mode);
    if (mode === "tracked") {
      assert.equal(resolved.result.caught, true);
      assert.equal(resolved.result.castsUsed, 1);
      assert.ok(resolved.result.accuracy >= 0 && resolved.result.accuracy <= 100);
      const edited = game.snapshot();
      edited.result.caught = false;
      edited.result.castsUsed = 999;
      game.fire();
      advance(game, 1, {axisX: 1});
      assert.deepEqual(game.snapshot(), resolved, "a captured result is detached and terminal");
    } else {
      assert.equal(resolved.result, null);
    }
  }
});

test("three deliberately poor casts exhaust the nets without an automatic catch", () => {
  const game = started();
  advance(game, 1, {x: 0, y: 1});
  for (let cast = 1; cast <= 3; cast++) {
    assert.equal(game.fire(), true);
    assert.equal(game.snapshot().nets, 3 - cast);
    assert.equal(game.fire(), false);
    advance(game, 0.4, {x: 0, y: 1});
    if (cast < 3) {
      assert.equal(game.snapshot().phase, "flight");
      assert.equal(game.fire(), false, "cooldown blocks a second immediate cast");
      advance(game, 0.6, {x: 0, y: 1});
    }
  }
  const missed = game.snapshot();
  assert.equal(missed.phase, "missed");
  assert.equal(missed.result.reason, "nets");
  assert.equal(missed.result.castsUsed, 3);
  assert.equal(missed.result.caught, false);
  assert.ok(missed.remaining > 0, "this was net exhaustion rather than the time limit");
  assert.equal(game.fire(), false);
  advance(game, 1);
  assert.deepEqual(game.snapshot(), missed);
});

test("seeded rounds reproduce a trajectory while separate instances remain independent", () => {
  const first = started({seed: 91});
  const same = started({seed: 91});
  const other = started({seed: 92});
  for (const input of [{axisX: 1}, {x: 0.3, y: 0.7}, {axisY: -1}, {}]) {
    advance(first, 0.5, input);
    advance(same, 0.5, input);
    advance(other, 0.5, input);
  }
  assert.deepEqual(first.snapshot(), same.snapshot());
  assert.notDeepEqual(first.snapshot().target, other.snapshot().target);
  const separate = same.snapshot();
  first.fire();
  advance(first, 1, {axisX: -1});
  assert.deepEqual(same.snapshot(), separate);
});

test("pausing freezes time, motion, lock and an in-flight net until resumed", () => {
  const game = started();
  advance(game, 0.5, {x: 0, y: 1});
  game.fire();
  game.pause();
  const paused = game.snapshot();
  assert.equal(paused.phase, "paused");
  advance(game, 3, {axisX: 1, axisY: 1});
  game.fire();
  game.pause();
  assert.deepEqual(game.snapshot(), paused);
  game.resume();
  assert.equal(game.snapshot().phase, "flight");
  game.step(0.025, {});
  assert.ok(game.snapshot().elapsed > paused.elapsed);
});

test("replay resets only its own round and cannot retain an old net or result", () => {
  const game = started({duration: 5});
  const other = started({seed: 9001});
  const untouched = other.snapshot();
  advance(game, 0.5, {axisX: 1});
  game.fire();
  advance(game, 5, {x: 0, y: 1});
  assert.equal(game.snapshot().phase, "missed");
  game.restart();
  const replay = game.snapshot();
  assert.equal(replay.phase, "briefing");
  assert.equal(replay.elapsed, 0);
  assert.equal(replay.remaining, 5);
  assert.equal(replay.lock, 0);
  assert.equal(replay.nets, 3);
  assert.equal(replay.net, null);
  assert.equal(replay.result, null);
  assert.deepEqual(other.snapshot(), untouched);
});

test("snapshots are detached values and cannot rewrite the simulation", () => {
  const game = started();
  advance(game, 0.5, {axisX: 1});
  game.fire();
  const before = game.snapshot();
  const hostile = game.snapshot();
  hostile.phase = "captured";
  hostile.elapsed = -100;
  hostile.lock = 1;
  hostile.pilot.x = -100;
  hostile.target.y = 100;
  if (hostile.net) hostile.net.age = 100;
  hostile.result = {success: true};
  assert.deepEqual(game.snapshot(), before);
});
