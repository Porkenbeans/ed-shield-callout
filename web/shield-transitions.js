// Reuse the fitted shield surface. The hex cells are fixed in sphere UV space
// so the fractures stay on the envelope while the commander orbits the ship.
export const SHIELD_TRANSITION_GLSL = `
  uniform vec2 uShieldCycle; // direction (-1 collapse, +1 restore), progress
  vec4 shieldTransition(vec4 base, vec2 uv, float rim) {
    if (uShieldCycle.x == 0.0) return base;
    float t = uShieldCycle.y;
    vec2 tile = uv * vec2(28.0, 14.0);
    vec2 pitch = vec2(1.0, 1.73205);
    vec2 a = mod(tile, pitch) - pitch * 0.5;
    vec2 b = mod(tile + pitch * 0.5, pitch) - pitch * 0.5;
    vec2 offset = dot(a,a) < dot(b,b) ? a : b;
    vec2 cell = tile - offset;
    float radius = max(abs(offset.x), dot(abs(offset), vec2(0.5, 0.866025)));
    float seam = smoothstep(0.445, 0.495, radius);
    float glow = smoothstep(0.0, 0.13, t) * (1.0 - smoothstep(0.70, 1.0, t));

    if (uShieldCycle.x < 0.0) {
      // Plates lose coherence at staggered times, from the poles inward.
      vec2 id = vec2(mod(floor(cell.x * 2.0 + 0.5), 56.0), floor(cell.y * 1.1547 + 0.5));
      float scatter = fract(sin(dot(id, vec2(41.31, 17.77))) * 1493.57);
      float failure = 0.16 + 0.32 * (1.0 - abs(cell.y / 7.0 - 1.0)) + 0.40 * scatter;
      float plate = 1.0 - smoothstep(failure - 0.04, failure + 0.13, t);
      float hot = 1.0 - smoothstep(0.0, 0.14, abs(t - failure));
      vec3 ember = mix(vec3(1.0, 0.12, 0.06), vec3(1.0, 0.68, 0.28), seam * hot);
      return vec4(ember, glow * plate * (0.055 + 0.32 * rim + seam * 0.23 + hot * 0.16));
    }

    // A pair of blue fronts seals the cells from the equator to each pole.
    float latitude = abs(uv.y * 2.0 - 1.0);
    float sweep = 1.32 * t - 0.13 - latitude;
    float sealed = smoothstep(-0.05, 0.04, sweep);
    float crest = 1.0 - smoothstep(0.015, 0.105, abs(sweep));
    float echo = 1.0 - smoothstep(0.005, 0.04, abs(sweep - 0.15));
    float energy = glow * (crest * 0.46 + echo * 0.13 + sealed * (0.03 + seam * 0.12 + rim * 0.23));
    vec3 ice = mix(vec3(0.10, 0.58, 1.0), vec3(0.58, 1.0, 1.0), crest);
    return vec4(mix(base.rgb, ice, glow), base.a * sealed + energy);
  }
`;

const DURATION = { collapse: 1.15, restore: 1.45 };

export class ShieldTransitions {
  constructor(now = () => performance.now() / 1000) {
    this.now = now;
    this.reset();
  }

  reset() {
    this.previous = null;
    this.kind = null;
    this.progress = 0;
  }

  observe(state, enabled) {
    const { shield_online: online, shield_epoch: epoch, last_sample_at: stamp, mode } = state;
    if (!enabled || !['live', 'demo'].includes(mode) || typeof online !== 'boolean'
        || !Number.isFinite(epoch) || !Number.isFinite(stamp) || !Number.isFinite(state.shield_pct)
        || state.sample_age_ms >= 1500) {
      this.reset();
      return;
    }
    const now = this.now(), prev = this.previous;
    // The telemetry epoch covers vessel, reader reconnect and capacity changes.
    // Independently guard against a suspended or disconnected UI missing a change.
    if (!prev || prev.epoch !== epoch || prev.mode !== mode || stamp < prev.stamp
        || stamp - prev.stamp >= 1.5 || now < prev.at || now - prev.at >= 1.5) {
      this.reset();
    } else if (stamp === prev.stamp) {
      return;
    } else if (online !== prev.online) {
      this.kind = online ? 'restore' : 'collapse';
      this.started = now;
      this.progress = 0;
    }
    this.previous = { online, epoch, stamp, mode, at: now };
  }

  step() {
    if (!this.kind) return;
    const age = this.now() - this.started;
    if (age < 0 || age >= DURATION[this.kind]) {
      this.kind = null;
      this.progress = 0;
    } else {
      this.progress = age / DURATION[this.kind];
    }
  }
}
