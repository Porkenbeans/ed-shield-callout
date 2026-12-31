import assert from 'node:assert/strict';
import test from 'node:test';
import { ShieldTransitions } from '../web/shield-transitions.js';

function fixture() {
  let clock = 0;
  const effect = new ShieldTransitions(() => clock);
  function sample(time, online, changes = {}, enabled = true) {
    clock = time;
    effect.observe({ mode: 'live', shield_online: online, shield_pct: online ? 63 : 0,
      shield_epoch: 1, last_sample_at: 20 + clock, ...changes }, enabled);
    effect.step();
    return effect.kind;
  }
  return { effect, sample };
}

test('one collapse and one restoration per outage, including a partially rebuilt offline shield', () => {
  const { effect, sample } = fixture();
  assert.equal(sample(0, true), null);
  assert.equal(sample(0.1, false), 'collapse');
  assert.equal(sample(0.6, false, { last_sample_at: 20.1 }), 'collapse');
  assert.ok(effect.progress > 0.4 && effect.progress < 0.5);
  assert.equal(sample(1.4, false, { shield_pct: 22 }), null);
  assert.equal(sample(2, true), 'restore');
  assert.equal(sample(3, true, { shield_pct: 88 }), 'restore');
  assert.equal(sample(3.6, true, { shield_pct: 100 }), null);
});

test('new source, stale data and suspended UI rebaseline without a spurious transition', () => {
  for (const changed of [{ mode: 'demo' }, { mode: 'stale' }, { shield_epoch: 2 }, { shield_online: null },
    { shield_pct: null }, { last_sample_at: 10 }, { last_sample_at: 25 }, { sample_age_ms: 1500 }]) {
    const { sample } = fixture();
    assert.equal(sample(0, false), null);
    assert.equal(sample(0.2, true), 'restore');
    assert.equal(sample(0.4, false, changed), null);
  }
  const { sample } = fixture();
  sample(0, true);
  assert.equal(sample(2, false, { last_sample_at: 20.1 }), null);
});

test('interrupting a transition or disabling motion cancels the previous effect without replay', () => {
  const { sample } = fixture();
  sample(0, false);
  assert.equal(sample(0.2, true), 'restore');
  assert.equal(sample(0.5, false), 'collapse');
  assert.equal(sample(0.7, false, {}, false), null);
  assert.equal(sample(0.8, true), null);
});
