import assert from 'node:assert/strict';
import test from 'node:test';
import { TravelEffects, describeTravel, travelMode } from '../web/travel-effects.js';

test('travel effects require an explicit supported official or demo state', () => {
  for (const state of [null, {}, {mode:'live', flags:{supercruise:true}},
    {mode:'live', travel:{mode:'hyperspace',source:'demo'}},
    {mode:'demo', travel:{mode:'hyperspace',source:'unavailable'}}]) {
    assert.equal(travelMode(state),'normal');
  }
  assert.equal(travelMode({mode:'demo',travel:{mode:'hyperspace',source:'demo'}}),'hyperspace');
  assert.equal(travelMode({mode:'stale',travel:{mode:'supercruise',source:'status'}}),'supercruise');
  assert.equal(describeTravel('hyperspace'),'HYPERSPACE TRANSIT');
  assert.equal(describeTravel('unknown'),'');
});

test('travel modes reuse bounded geometry with finite positions around different ships', () => {
  const effects = new TravelEffects();
  try {
    const geometries = effects.group.children.map(o=>o.geometry);
    const buffers = geometries.map(g=>g.attributes.position.array);
    for (const size of [[3.2,1,6],[6,2.6,5],[1.8,0.8,3]]) {
      effects.fit(size);
      for (let repeat=0;repeat<5;repeat++) {
        for (const mode of ['charging','supercruise','hyperspace','normal']) {
          effects.setState(mode);
          for(let i=0;i<10;i++) effects.step(1/30);
          assert.equal(effects.group.visible,mode!=='normal');
          for(const buffer of buffers) assert.ok(buffer.every(Number.isFinite));
          assert.deepEqual(effects.group.children.map(o=>o.geometry),geometries);
        }
      }
    }
    assert.ok(buffers.reduce((n,b)=>n+b.byteLength,0)<25_000);
  } finally { effects.dispose(); }
});

test('supercruise flows, hyperspace adds a tunnel, charging never pretends to be transit', () => {
  const effects=new TravelEffects();
  try {
    effects.setState('supercruise');effects.step(.04);
    const before=effects.streams.geometry.attributes.position.array.slice();
    effects.step(.04);
    assert.notDeepEqual(effects.streams.geometry.attributes.position.array,before);
    assert.equal(effects.tunnel.visible,false);
    effects.setState('hyperspace');effects.step(.04);
    assert.equal(effects.tunnel.visible,true);
    assert.equal(effects.streams.geometry.drawRange.count,320);
    effects.setState('charging');effects.step(.04);
    assert.equal(effects.streams.visible,false);
    assert.equal(effects.tunnel.visible,false);
    effects.setState('hyperspace',false);
    assert.equal(effects.group.visible,false);
  } finally { effects.dispose(); }
});

test('reduced motion uses a static low-intensity cue instead of traveling particles', () => {
  const effects=new TravelEffects({reducedMotion:true});
  try {
    effects.setState('hyperspace');effects.step(.04);
    const before=effects.streams.geometry.attributes.position.array.slice();
    for(let i=0;i<50;i++) effects.step(.04);
    assert.deepEqual(effects.streams.geometry.attributes.position.array,before);
    assert.equal(effects.elapsed,0);
    assert.equal(effects.strength,.35);
  } finally { effects.dispose(); }
});

test('all effect resources dispose exactly once and late steps do nothing', () => {
  const effects=new TravelEffects();
  let disposed=0;
  for(const object of effects.group.children) {
    object.geometry.addEventListener('dispose',()=>disposed++);
    object.material.addEventListener('dispose',()=>disposed++);
  }
  effects.dispose();effects.dispose();effects.setState('hyperspace');effects.step(.04);
  assert.equal(disposed,6);
  assert.equal(effects.group.visible,false);
  assert.equal(effects.group.children.length,0);
});
