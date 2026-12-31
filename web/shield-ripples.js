// Net shield-loss feedback only. No impact positions or shot directions are known.
import * as THREE from './vendor/three.module.min.js';

const COUNT = 3, LIFETIME = 0.95, MIN_INTERVAL = 0.32, MIN_LOSS = 0.15;
const MAX_GAP = 1.5, LOSS_WINDOW = 0.45;

// Mirrored latitude bands sweep the whole envelope, not an invented hit point.
// Fixed shader slots reuse the existing shield mesh: no particles or extra draws.
export const SHIELD_RIPPLE_GLSL = `
  uniform vec2 uShieldRipples[${COUNT}];
  float shieldRipple(vec3 localPosition) {
    float latitude = abs(normalize(localPosition).y);
    float light = 0.0;
    for (int i = 0; i < ${COUNT}; i++) {
      float age = uShieldRipples[i].x;
      float amplitude = uShieldRipples[i].y;
      float front = age * 1.14 - 0.07;
      float band = 1.0 - smoothstep(0.025, 0.075, abs(latitude - front));
      float echo = 1.0 - smoothstep(0.02, 0.065, abs(latitude - front + 0.16));
      float fade = smoothstep(0.0, 0.12, age) * (1.0 - smoothstep(0.5, 1.0, age));
      light += (band + echo * 0.3) * fade * amplitude;
    }
    return min(0.16, light * 0.15);
  }
`;

export class ShieldRipples {
  constructor({ reducedMotion = false, now = () => performance.now() / 1000 } = {}) {
    this.now = now;
    this.reducedMotion = reducedMotion;
    this.enabled = true;
    this.disposed = false;
    this.events = 0;
    this.slots = Array.from({ length: COUNT }, () => ({ born: -Infinity, strength: 0 }));
    this.uniforms = { uShieldRipples: { value: this.slots.map(() => new THREE.Vector2(0, 0)) } };
    this.reset();
  }

  clearWaves() {
    this.slots.forEach((slot, index) => {
      slot.born = -Infinity; slot.strength = 0;
      this.uniforms.uShieldRipples.value[index].set(0, 0);
    });
    this.loss = 0; this.lossSince = null; this.lastEmission = -Infinity;
  }

  reset() { this.previous = null; this.clearWaves(); }

  setReducedMotion(value) {
    if (this.reducedMotion !== value) { this.reducedMotion = value; this.reset(); }
  }

  observe(state, enabled = true) {
    if (this.disposed) return false;
    if (enabled !== this.enabled) { this.enabled = enabled; this.reset(); }
    const pct = state?.shield_pct;
    if (!['live', 'demo'].includes(state?.mode) || !Number.isFinite(pct)
        || pct <= 0.5 || pct > 100 || state.shields_up === false) {
      this.reset(); return false;
    }
    const now = this.now();
    const sample = {
      pct, at: now,
      stamp: Number.isFinite(state.last_sample_at) ? state.last_sample_at : null,
      maximum: Number.isFinite(state.shield_max_mj) && state.shield_max_mj > 0 ? state.shield_max_mj : null,
      key: JSON.stringify([state.mode, state.ship?.code || '', state.ship?.ident || '', state.shield_epoch ?? null]),
    };
    const before = this.previous;
    const changedCapacity = before && sample.maximum !== before.maximum
      && (sample.maximum === null || before.maximum === null
        || Math.abs(sample.maximum - before.maximum) > before.maximum * 0.002);
    if (!this.enabled || this.reducedMotion || !before || sample.key !== before.key || changedCapacity
        || now < before.at || now - before.at > MAX_GAP
        || (sample.stamp !== null && before.stamp !== null
          && (sample.stamp < before.stamp || sample.stamp - before.stamp > MAX_GAP))) {
      this.clearWaves(); this.previous = sample; return false;
    }
    // Repeated HTTP polls of a single sample must never create extra ripples or
    // extend the lease of old telemetry. Reordered samples start a new baseline.
    if (sample.stamp !== null && sample.stamp === before.stamp) return false;
    this.previous = sample;
    if (this.lossSince === null || now - this.lossSince > LOSS_WINDOW) {
      this.loss = 0; this.lossSince = now;
    }
    this.loss = Math.max(0, this.loss + before.pct - pct);
    if (this.loss === 0) this.lossSince = null;
    if (this.loss + 1e-8 < MIN_LOSS || now - this.lastEmission < MIN_INTERVAL) return false;
    const slot = this.slots.find(slot => now - slot.born >= LIFETIME)
      || this.slots.reduce((oldest, slot) => slot.born < oldest.born ? slot : oldest);
    slot.born = now;
    slot.strength = THREE.MathUtils.clamp(0.22 + Math.sqrt(this.loss / 12) * 0.55, 0.22, 0.85);
    this.loss = 0; this.lossSince = null; this.lastEmission = now; this.events++;
    this.step(now);
    return true;
  }

  step(now = this.now()) {
    if (this.disposed) return;
    if (!this.enabled || this.reducedMotion || !Number.isFinite(now)
        || (this.previous && now - this.previous.at > MAX_GAP)) {
      this.reset(); return;
    }
    this.slots.forEach((slot, index) => {
      const age = (now - slot.born) / LIFETIME;
      if (age < 0 || age >= 1) slot.strength = 0;
      this.uniforms.uShieldRipples.value[index].set(slot.strength ? age : 0, slot.strength);
    });
  }

  diagnostics() {
    const active = this.uniforms.uShieldRipples.value.filter(value => value.y > 0);
    return { shieldRipplesEnabled: this.enabled, shieldRipplesActive: active.length > 0,
      shieldRippleCount: active.length, shieldRippleEvents: this.events,
      shieldRipplePhase: active[0]?.x || 0, shieldRippleStrength: Math.max(0, ...active.map(value => value.y)),
      shieldRippleDirectional: false };
  }

  dispose() {
    if (this.disposed) return;
    this.reset(); this.disposed = true;
  }
}
