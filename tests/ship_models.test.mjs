import assert from 'node:assert/strict';
import test from 'node:test';
import { createShipModel, disposeObject, resolveShipProfile, SHIP_PROFILES } from '../web/ship-models.js';

test('ship lookup is canonical and unknown identities are explicitly generic', () => {
  assert.equal(resolveShipProfile(' FEDERATION_CORVETTE ').name, 'Federal Corvette');
  for (const value of ['', null, undefined, 123, '__proto__', 'constructor', 'new_unlisted_ship']) {
    assert.equal(resolveShipProfile(value).matched, false);
  }
});

for (const [code, profile] of Object.entries(SHIP_PROFILES)) {
  test(`${profile.name} builds finite, centered geometry with a unique identity`, () => {
    const group = createShipModel(code);
    try {
      assert.equal(group.userData.code, code);
      assert.equal(group.userData.family, profile.family);
      assert.equal(group.userData.matched, true);
      assert.equal(group.userData.accuracy, 'stylized');
      const [width, height, length] = group.userData.dimensions;
      assert.ok([width,height,length].every(value => Number.isFinite(value) && value > 0));
      assert.ok(Math.abs(Math.max(width,length)-6) < .0001);
      group.traverse(object => {
        if (!object.geometry) return;
        for (const name of ['position', 'normal']) {
          const attribute = object.geometry.getAttribute(name);
          if (attribute) assert.ok(attribute.array.every(Number.isFinite), `${code}: invalid ${name}`);
        }
      });
    } finally { disposeObject(group); }
  });
}

test('visually different ship families do not share the old single silhouette', () => {
  const codes=['federation_corvette','anaconda','cutter','python','krait_mkii','type9','sidewinder','orca'];
  const shapes=codes.map(code => {
    const group=createShipModel(code);
    const result=Array.from(group.children[0].geometry.attributes.position.array).join(',');
    disposeObject(group); return result;
  });
  assert.equal(new Set(shapes).size,codes.length);
});

test('shared GPU resources are disposed exactly once per model', () => {
  const group=createShipModel('federation_corvette');
  const geometries=new Set(),materials=new Set();
  group.traverse(object=>{if(object.geometry)geometries.add(object.geometry);if(object.material)materials.add(object.material);});
  let geometryDisposals=0,materialDisposals=0;
  for(const geometry of geometries)geometry.addEventListener('dispose',()=>geometryDisposals++);
  for(const material of materials)material.addEventListener('dispose',()=>materialDisposals++);
  disposeObject(group);
  assert.equal(geometryDisposals,geometries.size);
  assert.equal(materialDisposals,materials.size);
});
