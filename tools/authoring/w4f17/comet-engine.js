/* FS-W4-F17 — Catch the Comet. Pure, tab-local practice simulation. */
(function (root) {
  "use strict";
  const ASPECT = 16 / 9;
  const MAX_STEP = 0.05;
  const NET_FLIGHT = 0.38;
  const LOCK_REQUIRED = 0.72;
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  const finite = n => typeof n === "number" && Number.isFinite(n);
  const distance = (a, b) => Math.hypot((a.x - b.x) * ASPECT, a.y - b.y, (a.z ?? 0) - (b.z ?? 0));
  const copy = value => JSON.parse(JSON.stringify(value));

  function createGame(options) {
    options = options || {};
    const seed = (Number(options.seed) || 1701) >>> 0;
    const depth = options.depth === true;
    const duration = finite(options.duration) ? clamp(options.duration, 5, 180) : 65;
    const offset = ((seed % 997) / 997) * Math.PI * 2;
    let state;
    let cooldown = 0;
    let messageTime = 0;
    let lastSignal = "";

    function targetAt(time) {
      const a = time * 0.37 + offset;
      const b = time * 0.53 + offset * 0.7;
      const rangePhase = time * (options.harmonic ? .22 : .30) + .2;
      return {
        ...(depth ? {z: (options.harmonic ? .15 : .19) * Math.sin(rangePhase), vz: (options.harmonic ? .033 : .057) * Math.cos(rangePhase)} : {}),
        x: 0.5 + Math.sin(a) * 0.29,
        y: 0.44 + Math.sin(b) * 0.19 + Math.sin(a * 1.7) * 0.025,
        vx: Math.cos(a) * 0.29 * 0.37,
        vy: Math.cos(b) * 0.19 * 0.53 + Math.cos(a * 1.7) * 0.025 * 0.37 * 1.7
      };
    }

    function reset() {
      cooldown = 0;
      messageTime = 0;
      lastSignal = "";
      state = {
        phase: "briefing", elapsed: 0, remaining: duration,
        target: targetAt(0), pilot: {x: 0.5, y: 0.5, vx: 0, vy: 0, ...(depth ? {z: -.07, vz: 0} : {})},
        lock: 0, locked: false, nets: 3, net: null, lastCast: null,
        result: null, message: "Follow the comet. Match its drift. Cast on cyan.",
        title: "Catch the comet", range: 0, near: false, drift: 0, seed: seed
      };
      return snapshot();
    }

    function say(message, seconds) {
      state.message = message;
      messageTime = seconds || 1.6;
    }

    function start() {
      if (state.phase !== "briefing") return false;
      state.phase = "flight";
      say("Take the line.", 1.8);
      return true;
    }

    function fail(reason) {
      state.phase = "missed";
      state.result = {caught: false, reason: reason, elapsed: state.elapsed, castsUsed: 3 - state.nets};
      state.net = null;
      state.locked = false;
      state.title = "Comet away";
      state.message = reason === "nets" ? "Three casts. One slippery comet. Come around." : "The window closed. Take another run.";
    }

    function fire(tension) {
      if (state.phase !== "flight" || state.nets <= 0 || state.net || cooldown > 0) return false;
      state.nets -= 1;
      state.net = {x: state.pilot.x, y: state.pilot.y, vx: state.pilot.vx, vy: state.pilot.vy,
        ...(depth ? {z: state.pilot.z, vz: state.pilot.vz, startZ: state.pilot.z} : {}),
        age: 0, lock: state.lock, radius: 0.083 + (finite(tension) ? clamp(tension, 0, 1) * 0.055 : 0), startX: state.pilot.x, startY: state.pilot.y};
      cooldown = 0.95;
      say("Net away.", 0.8);
      return true;
    }

    function step(delta, input) {
      if (state.phase !== "flight" || !finite(delta) || delta <= 0) return snapshot();
      const dt = Math.min(delta, MAX_STEP);
      input = input || {};
      state.elapsed = Math.min(duration, state.elapsed + dt);
      state.remaining = Math.max(0, duration - state.elapsed);
      cooldown = Math.max(0, cooldown - dt);
      messageTime = Math.max(0, messageTime - dt);
      state.target = targetAt(state.elapsed);
      const p = state.pilot;
      let dx = 0, dy = 0;
      if (finite(input.x) && finite(input.y)) {
        dx = clamp((clamp(input.x, 0.05, 0.95) - p.x) * 8, -0.56, 0.56);
        dy = clamp((clamp(input.y, 0.08, 0.88) - p.y) * 8, -0.78, 0.78);
      } else {
        const ax = finite(input.axisX) ? clamp(input.axisX, -1, 1) : 0;
        const ay = finite(input.axisY) ? clamp(input.axisY, -1, 1) : 0;
        const divisor = Math.max(1, Math.hypot(ax, ay));
        dx = ax / divisor * 0.45;
        dy = ay / divisor * 0.65;
      }
      if (depth && input.holdSpeed) {
        const lateralSpeed = Math.hypot(state.target.vx * ASPECT, state.target.vy);
        if (Math.hypot(dx * ASPECT, dy) < .005) {
          dx = state.target.vx;
          dy = state.target.vy;
        } else {
          const scale = lateralSpeed / Math.hypot(dx * ASPECT, dy);
          dx *= scale;
          dy *= scale;
        }
      }
      const response = 1 - Math.exp(-dt * 12);
      p.vx += (dx - p.vx) * response;
      p.vy += (dy - p.vy) * response;
      p.x = clamp(p.x + p.vx * dt, 0.05, 0.95);
      p.y = clamp(p.y + p.vy * dt, 0.08, 0.88);
      if ((p.x === 0.05 && p.vx < 0) || (p.x === 0.95 && p.vx > 0)) p.vx = 0;
      if ((p.y === 0.08 && p.vy < 0) || (p.y === 0.88 && p.vy > 0)) p.vy = 0;
      if (depth) {
        const thrust = finite(input.axisZ) ? clamp(input.axisZ, -1, 1) : 0;
        const depthSpeed = input.holdRange && !thrust
          ? state.target.vz + (state.target.z - p.z) * 4
          : thrust * .32;
        p.vz += (depthSpeed - p.vz) * response;
        p.z = clamp(p.z + p.vz * dt, -.40, .40);
        if (Math.abs(p.z) === .40 && Math.sign(p.z) === Math.sign(p.vz)) p.vz = 0;
      }
      const gap = distance(p, state.target);
      const drift = Math.hypot((p.vx - state.target.vx) * ASPECT, p.vy - state.target.vy, depth ? p.vz - state.target.vz : 0);
      state.range = Math.round(gap * 1000);
      state.near = gap < 0.11 && (!depth || Math.abs(p.z - state.target.z) < .065);
      state.drift = drift;
      const tracking = state.near && drift < 0.27;
      state.lock = clamp(state.lock + dt * (tracking ? 1.65 : -0.9), 0, 1);
      state.locked = state.lock >= LOCK_REQUIRED;
      if (state.lastCast) {
        state.lastCast.age += dt;
        if (state.lastCast.age > 1.3) state.lastCast = null;
      }
      if (state.net) {
        const n = state.net;
        n.age += dt;
        n.x = n.startX + n.vx * n.age;
        n.y = n.startY + n.vy * n.age;
        if (depth) n.z = n.startZ + n.vz * n.age;
        if (n.age >= NET_FLIGHT) {
          const error = distance(n, state.target);
          const caught = n.lock >= LOCK_REQUIRED && error <= n.radius;
          state.lastCast = {x: n.x, y: n.y, age: 0, caught: caught};
          state.net = null;
          if (caught) {
            state.phase = "captured";
            state.title = "Comet caught";
            state.message = "Got it. That'll travel.";
            state.result = {caught: true, accuracy: Math.round(clamp(1 - error / n.radius, 0, 1) * 100),
              elapsed: state.elapsed, castsUsed: 3 - state.nets};
            return snapshot();
          }
          state.lock = 0;
          state.locked = false;
          say(n.lock < LOCK_REQUIRED ? "Wait for cyan. Then cast." : "Just wide. Match the drift.", 2.2);
          if (state.nets === 0) { fail("nets"); return snapshot(); }
        }
      }
      if (state.remaining <= 0) { fail("time"); return snapshot(); }
      if (!messageTime) {
        const signal = state.locked ? "Net ready. Your call." : tracking ? "Hold her steady." :
          state.near ? "Match its drift." : "Bring the ring alongside.";
        if (signal !== lastSignal) { state.message = signal; lastSignal = signal; }
      }
      return snapshot();
    }

    function pause() {
      if (state.phase !== "flight") return false;
      state.phase = "paused";
      return true;
    }
    function resume() {
      if (state.phase !== "paused") return false;
      state.phase = "flight";
      return true;
    }
    function snapshot() { return copy(state); }
    reset();
    return Object.freeze({start: start, step: step, fire: fire, pause: pause,
      resume: resume, restart: reset, snapshot: snapshot});
  }
  const api = Object.freeze({createGame: createGame,
    constants: Object.freeze({aspect: ASPECT, maxStep: MAX_STEP, netFlight: NET_FLIGHT, lockRequired: LOCK_REQUIRED})});
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.CometEngine = api;
})(typeof window !== "undefined" ? window : null);
