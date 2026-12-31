import assert from 'node:assert/strict';
import test from 'node:test';
import { ShieldRipples, SHIELD_RIPPLE_GLSL } from '../web/shield-ripples.js';

function fixture(options = {}) {
  let clock = 0;
  const effect = new ShieldRipples({ now: () => clock, ...options });
  const state = (pct, extra = {}) => ({ mode: 'live', shield_pct: pct, shield_max_mj: 7000,
    shields_up: true, ship: { code: 'federation_corvette', ident: 'T-01' },
    shield_epoch: 1, last_sample_at: 100 + clock, ...extra });
  return { effect, state, at: time => { clock = time; } };
}

test('first samples, steady shields, recharge and tiny oscillations do not claim impacts', () => {
  const { effect, state, at } = fixture();
  assert.equal(effect.observe(state(70)), false);
  for (let i = 1; i <= 20; i++) {
    at(i * 0.15);
    assert.equal(effect.observe(state(i % 2 ? 70.02 : 70)), false);
  }
  at(3.1); effect.observe(state(71));
  assert.equal(effect.diagnostics().shieldRippleEvents, 0);
  assert.equal(effect.diagnostics().shieldRippleDirectional, false);
});

test('net loss starts a bounded ripple, progresses, then expires without new telemetry', () => {
  const { effect, state, at } = fixture();
  effect.observe(state(90));
  at(.15); assert.equal(effect.observe(state(87)), true);
  const uniforms = effect.uniforms.uShieldRipples.value;
  assert.equal(effect.diagnostics().shieldRippleCount, 1);
  assert.ok(effect.diagnostics().shieldRippleStrength > 0);
  at(.5); effect.step();
  assert.ok(effect.diagnostics().shieldRipplePhase > .3);
  at(1.2); effect.step();
  assert.equal(effect.diagnostics().shieldRipplesActive, false);
  assert.equal(effect.uniforms.uShieldRipples.value, uniforms);
  assert.ok(uniforms.every(value => Number.isFinite(value.x) && value.y === 0));
});

test('larger drops are stronger but never grow unbounded', () => {
  const strength = drop => {
    const { effect, state, at } = fixture();
    effect.observe(state(99)); at(.15); effect.observe(state(99 - drop));
    return effect.diagnostics().shieldRippleStrength;
  };
  assert.ok(strength(20) > strength(.2));
  assert.ok(strength(90) <= .85);
});

test('small net losses aggregate briefly but recovery cancels the accumulated amount', () => {
  const { effect, state, at } = fixture();
  effect.observe(state(90));
  at(.1); assert.equal(effect.observe(state(89.94)), false);
  at(.2); assert.equal(effect.observe(state(89.88)), false);
  at(.3); assert.equal(effect.observe(state(89.82)), true);
  effect.reset();
  at(1); effect.observe(state(90));
  at(1.1); effect.observe(state(89.9));
  at(1.2); effect.observe(state(90));
  at(1.3); assert.equal(effect.observe(state(89.9)), false);
  at(1.9); assert.equal(effect.observe(state(89.8)), false);
  assert.equal(effect.diagnostics().shieldRippleEvents, 1);
});

test('continuous fire is rate-limited to three reusable uniform slots, not per-bullet flashes', () => {
  const { effect, state, at } = fixture();
  const slots = [...effect.slots], values = [...effect.uniforms.uShieldRipples.value];
  effect.observe(state(99));
  for (let i = 1; i <= 200; i++) {
    at(i * .02); effect.observe(state(99 - i * .3)); effect.step();
    assert.ok(effect.diagnostics().shieldRippleCount <= 3);
  }
  assert.ok(effect.diagnostics().shieldRippleEvents <= 13);
  assert.deepEqual(effect.slots, slots);
  assert.deepEqual(effect.uniforms.uShieldRipples.value, values);
  assert.match(SHIELD_RIPPLE_GLSL, /min\(0\.16/);
  assert.match(SHIELD_RIPPLE_GLSL, /abs\(normalize\(localPosition\)\.y\)/);
});

test('duplicate polls do not retrigger or keep a stale sample alive', () => {
  const { effect, state, at } = fixture();
  effect.observe(state(90));
  at(.1); const damaged = state(87); effect.observe(damaged);
  for (let i = 2; i <= 18; i++) { at(i * .1); effect.observe(damaged); effect.step(); }
  assert.equal(effect.diagnostics().shieldRippleEvents, 1);
  assert.equal(effect.diagnostics().shieldRipplesActive, false);
  at(2); assert.equal(effect.observe(state(40)), false);
});

test('stale, disconnected, invalid, offline and depleted shields clear waves before reconnect', () => {
  for (const invalid of [null, {}, { mode: 'stale', shield_pct: 50 },
    { mode: 'waiting', shield_pct: 50 }, { mode: 'live', shield_pct: NaN },
    { mode: 'live', shield_pct: Infinity }, { mode: 'live', shield_pct: -1 },
    { mode: 'live', shield_pct: 101 }, { mode: 'live', shield_pct: 0 },
    { mode: 'live', shield_pct: 20, shields_up: false }]) {
    const { effect, state, at } = fixture();
    effect.observe(state(90)); at(.1); effect.observe(state(80));
    assert.equal(effect.diagnostics().shieldRipplesActive, true);
    effect.observe(invalid);
    assert.equal(effect.diagnostics().shieldRipplesActive, false);
    at(.2); assert.equal(effect.observe(state(30)), false);
  }
});

test('source, ship instance, capacity, long gaps and reordered samples establish a new baseline', () => {
  for (const change of [{ mode: 'demo' }, { shield_epoch: 2 },
    { ship: { code: 'python', ident: 'T-01' } },
    { ship: { code: 'federation_corvette', ident: 'T-02' } },
    { shield_max_mj: 9000 }, { last_sample_at: 99 }, { last_sample_at: 105 }]) {
    const { effect, state, at } = fixture();
    effect.observe(state(90)); at(.1); effect.observe(state(80));
    at(.2); assert.equal(effect.observe(state(20, change)), false);
    assert.equal(effect.diagnostics().shieldRipplesActive, false);
  }
  const { effect, state, at } = fixture();
  effect.observe(state(90)); at(3); assert.equal(effect.observe(state(20)), false);
});

test('turning off ripples or using reduced motion suppresses damage motion without replay on reenable', () => {
  const { effect, state, at } = fixture();
  effect.observe(state(90)); at(.1); effect.observe(state(80));
  at(.2); effect.observe(state(70), false);
  assert.equal(effect.diagnostics().shieldRipplesActive, false);
  at(.3); assert.equal(effect.observe(state(60), true), false);
  at(.4); assert.equal(effect.observe(state(50)), true);
  effect.setReducedMotion(true);
  assert.equal(effect.diagnostics().shieldRipplesActive, false);
  at(.5); assert.equal(effect.observe(state(40)), false);
  effect.setReducedMotion(false);
  at(.6); assert.equal(effect.observe(state(30)), false);
  at(.7); assert.equal(effect.observe(state(20)), true);
  effect.dispose(); effect.dispose();
  at(.8); assert.equal(effect.observe(state(10)), false);
  effect.step(); assert.equal(effect.diagnostics().shieldRipplesActive, false);
});
