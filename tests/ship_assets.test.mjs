import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import * as THREE from '../web/vendor/three.module.min.js';
import { BASE_SHIP_ASSETS, baseShipAsset, describeShipModel, embeddedGlbDocument, loadBaseShip } from '../web/ship-assets.js';
import { disposeObject, resolveShipProfile } from '../web/ship-models.js';

const bytes = await readFile(new URL('../web/assets/ships/federal-corvette.glb', import.meta.url));
const buffer = () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
const profile = resolveShipProfile('federation_corvette');
const localRequest = async () => new Response(bytes);
const catalog = JSON.parse(await readFile(new URL('../artwork/base-hulls/catalog.json', import.meta.url)));

function documentGlb(document) {
  const json = new TextEncoder().encode(JSON.stringify(document));
  const length = Math.ceil(json.length / 4) * 4;
  const result = new ArrayBuffer(20 + length);
  const view = new DataView(result);
  for (const [offset, value] of [[0,0x46546c67],[4,2],[8,result.byteLength],[12,length],[16,0x4e4f534a]]) {
    view.setUint32(offset,value,true);
  }
  new Uint8Array(result,20).fill(32);
  new Uint8Array(result,20,json.length).set(json);
  return result;
}

test('base-hull registry advertises only six authored ships, not their other variants', () => {
  assert.ok(baseShipAsset(profile.code).url.endsWith('/assets/ships/federal-corvette.glb'));
  assert.deepEqual(Object.keys(BASE_SHIP_ASSETS).sort(), ['federation_corvette', ...Object.keys(catalog)].sort());
  for (const code of ['sidewinder','python_nx','krait_light','cobramkiv','cobramkv','__proto__','constructor','unlisted_ship']) {
    assert.equal(baseShipAsset(code),null);
  }
});

for (const [code, spec] of Object.entries(catalog)) {
  test(`${spec.name} has its own bounded, self-contained runtime hull and editable source`, async () => {
    const asset = baseShipAsset(code);
    assert.ok(asset.url.endsWith(`/assets/ships/${spec.slug}.glb`));
    assert.deepEqual(asset.dimensionsMetres, spec.dimensions_metres);
    const data = await readFile(new URL(asset.url));
    const document = embeddedGlbDocument(data.buffer.slice(data.byteOffset, data.byteOffset+data.byteLength));
    assert.equal(document.asset.version, '2.0');
    for (const field of ['images','animations','skins','cameras']) assert.equal(document[field]?.length || 0, 0);
    assert.ok(data.length < 3_000_000);
    assert.ok(document.meshes.reduce((n, mesh) => n+mesh.primitives.length, 0) <= 10);
    assert.ok(document.nodes.some(node => node.extras?.ship_code === code));
    for (const material of document.materials) assert.equal(material.alphaMode || 'OPAQUE', 'OPAQUE');
    const stats = JSON.parse(await readFile(new URL(`../artwork/${spec.slug}/build-info.json`, import.meta.url)));
    assert.equal(stats.sha256, createHash('sha256').update(data).digest('hex'));
    assert.equal(stats.code, code);
    assert.equal(stats.public_distribution_cleared, false);
    assert.equal(stats.visual_approval, 'pending user review');
    assert.ok(stats.editable_parts >= 60);
    assert.ok((await readFile(new URL(`../artwork/${spec.slug}/${spec.slug}.blend`, import.meta.url))).length > 50_000);
  });

  test(`${spec.name} parses offline with correct identity, finite normals and reference proportions`, async () => {
    const data = await readFile(new URL(baseShipAsset(code).url));
    const ship = await loadBaseShip(resolveShipProfile(code), {request: async () => new Response(data)});
    try {
      assert.equal(ship.userData.code, code);
      assert.equal(ship.userData.source, 'blender-base-hull');
      assert.equal(ship.userData.name, spec.name);
      const dimensions = ship.userData.dimensions;
      const scale = 6 / Math.max(spec.dimensions_metres[0], spec.dimensions_metres[2]);
      assert.ok(Math.abs(Math.max(dimensions[0],dimensions[2])-6) < .0001);
      dimensions.forEach((value,i) => assert.ok(Math.abs(value-spec.dimensions_metres[i]*scale) < .15,
        `${spec.name} dimension ${i}: ${value}`));
      assert.ok(new THREE.Box3().setFromObject(ship).getCenter(new THREE.Vector3()).length() < .0001);
      let triangles = 0;
      ship.traverse(object => {
        if (!object.isMesh) return;
        for (const name of ['position','normal']) assert.ok(object.geometry.getAttribute(name).array.every(Number.isFinite));
        triangles += (object.geometry.index?.count || object.geometry.attributes.position.count)/3;
        assert.equal(object.material.transparent,false);
        assert.equal(object.material.opacity,1);
      });
      assert.ok(triangles > 5000 && triangles < 60000, `${spec.name}: ${triangles} triangles`);
    } finally { disposeObject(ship); }
  });
}

test('different base hulls have distinct geometry, not a single asset assigned to many identities', async () => {
  const hashes = await Promise.all(Object.values(BASE_SHIP_ASSETS).map(async asset => {
    const data = await readFile(new URL(asset.url));
    const offset = 20+data.readUInt32LE(12)+8;
    return createHash('sha256').update(data.subarray(offset)).digest('hex');
  }));
  assert.equal(new Set(hashes).size, 6);
});

test('runtime GLB is self-contained, base-hull only and bounded for a companion', () => {
  const document = embeddedGlbDocument(buffer());
  assert.equal(document.asset.version,'2.0');
  assert.equal(document.images?.length || 0,0);
  assert.equal(document.animations?.length || 0,0);
  assert.equal(document.skins?.length || 0,0);
  assert.ok(bytes.length < 3_000_000);
  assert.ok(document.meshes.reduce((n,mesh) => n+mesh.primitives.length,0) <= 10);
  for (const material of document.materials) assert.equal(material.alphaMode || 'OPAQUE','OPAQUE');
});

test('external image and buffer URIs are rejected before loader requests', () => {
  for (const document of [{buffers:[{uri:'https://example.test/mesh.bin'}]},
    {images:[{uri:'texture.png'}]}, {images:[{uri:'data:image/png;base64,AAA'}]}]) {
    assert.throws(() => embeddedGlbDocument(documentGlb(document)),/self-contained/);
  }
});

test('malformed, truncated and non-GLB responses are rejected', () => {
  for (const b of [new ArrayBuffer(0),new ArrayBuffer(24),buffer().slice(0,40)]) {
    assert.throws(() => embeddedGlbDocument(b),/Invalid/);
  }
});

test('authored GLB parses offline with finite geometry and correctly centered display bounds', async () => {
  const ship = await loadBaseShip(profile,{request:localRequest});
  try {
    assert.equal(ship.userData.source,'blender-base-hull');
    assert.equal(ship.userData.accuracy,'reference-prototype');
    assert.equal(ship.userData.code,'federation_corvette');
    const [width,height,length] = ship.userData.dimensions;
    assert.ok(Math.abs(length-6)<.0001);
    assert.ok(Math.abs(width/length-87.2/167.8)<.025);
    assert.ok(Math.abs(height/length-28.3/167.8)<.035);
    const center = new THREE.Box3().setFromObject(ship).getCenter(new THREE.Vector3());
    assert.ok(center.length()<.0001);
    let triangles = 0;
    ship.traverse(object => {
      if (!object.isMesh) return;
      for (const name of ['position','normal']) {
        assert.ok(object.geometry.getAttribute(name).array.every(Number.isFinite));
      }
      triangles += (object.geometry.index?.count || object.geometry.attributes.position.count)/3;
      assert.equal(object.material.transparent,false);
      assert.equal(object.material.opacity,1);
    });
    assert.ok(triangles>5000 && triangles<60000,`Unexpected triangle budget: ${triangles}`);
  } finally { disposeObject(ship); }
});

test('unknown ships do not fetch a base asset; transport failures remain explicit', async () => {
  assert.equal(await loadBaseShip(resolveShipProfile('sidewinder'),{
    request:() => assert.fail('Unlisted base hull was fetched'),
  }),null);
  await assert.rejects(loadBaseShip(profile,{request:async () => new Response('',{status:404})}),/404/);
});

test('aborting asset selection stops parsing instead of producing a stale replacement', async () => {
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(loadBaseShip(profile,{signal:controller.signal,request:localRequest}),{name:'AbortError'});
});

test('UI descriptions distinguish prototype, loading, failure and stylized ships', () => {
  assert.equal(describeShipModel(profile,{loading:true}).label,'LOADING BASE HULL');
  assert.equal(describeShipModel(profile,{source:'blender-base-hull'}).label,'BASE HULL · PROTOTYPE');
  assert.equal(describeShipModel(profile,{error:'Missing asset'}).label,'STYLIZED · ASSET UNAVAILABLE');
  assert.equal(describeShipModel(resolveShipProfile('sidewinder'),{}).label,'STYLIZED · AUTO-MATCHED');
  assert.equal(describeShipModel(resolveShipProfile('future_ship'),{}).label,'GENERIC FALLBACK');
  for (const code of Object.keys(catalog)) {
    const selected = resolveShipProfile(code);
    for (const status of [{loading:true},{source:'blender-base-hull'},{error:'Missing asset'}]) {
      const description = describeShipModel(selected,status);
      assert.ok(description.title.includes(selected.name));
      assert.ok(!description.title.includes('Corvette'));
    }
  }
});
