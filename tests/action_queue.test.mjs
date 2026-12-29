import assert from 'node:assert/strict';
import test from 'node:test';
import { createActionQueue } from '../web/action-queue.js';

test('rapid ship and travel previews are performed in order without overlap or dropped changes', async () => {
  const started = [], finished = [], gates = [];
  const action = createActionQueue(async (name, value) => {
    started.push([name,value]);
    await new Promise(resolve => gates.push(resolve));
    finished.push(value);
    return value;
  });
  const first = action('demo_ship','python');
  const second = action('demo_travel','supercruise');
  const third = action('demo_ship','cutter');
  await Promise.resolve();
  assert.deepEqual(started,[['demo_ship','python']]);
  gates.shift()();
  assert.equal(await first,'python');
  await Promise.resolve();
  assert.deepEqual(started,[['demo_ship','python'],['demo_travel','supercruise']]);
  gates.shift()();
  assert.equal(await second,'supercruise');
  await Promise.resolve();
  assert.equal(started.length,3);
  gates.shift()();
  assert.equal(await third,'cutter');
  assert.deepEqual(finished,['python','supercruise','cutter']);
});

test('a failed action does not block later ship selections or reuse their arguments', async () => {
  const seen = [];
  const action = createActionQueue(async value => {
    seen.push(value);
    if (value === 'bad') throw new Error('Fixture rejected');
    return value;
  });
  const bad = action('bad');
  const good = action('anaconda');
  await assert.rejects(bad,/Fixture rejected/);
  assert.equal(await good,'anaconda');
  assert.deepEqual(seen,['bad','anaconda']);
});
