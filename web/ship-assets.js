// Locally authored base-hull assets. No remote model/texture requests at runtime.
import * as THREE from './vendor/three.module.min.js';
import { GLTFLoader } from './vendor/loaders/GLTFLoader.js';

export const BASE_SHIP_ASSETS = Object.freeze({
  federation_corvette: Object.freeze({
    url: new URL('./assets/ships/federal-corvette.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([87.2, 28.3, 167.8]),
  }),
  python: Object.freeze({
    url: new URL('./assets/ships/python.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([58.1, 18, 87.8]),
  }),
  krait_mkii: Object.freeze({
    url: new URL('./assets/ships/krait-mk-ii.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([72, 13.5, 73.3]),
  }),
  anaconda: Object.freeze({
    url: new URL('./assets/ships/anaconda.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([61.8, 31, 152.4]),
  }),
  cutter: Object.freeze({
    url: new URL('./assets/ships/imperial-cutter.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([111.1, 33.4, 192.6]),
  }),
  cobramkiii: Object.freeze({
    url: new URL('./assets/ships/cobra-mk-iii.glb', import.meta.url).href,
    source: 'blender-base-hull', accuracy: 'reference-prototype',
    dimensionsMetres: Object.freeze([44, 8, 27.1]),
  }),
});

export function baseShipAsset(code) {
  return Object.hasOwn(BASE_SHIP_ASSETS, code) ? BASE_SHIP_ASSETS[code] : null;
}

export function describeShipModel(profile, status) {
  if (baseShipAsset(profile.code)) {
    if (status?.loading) return { label: 'LOADING BASE HULL',
      title: `Loading the local Blender-authored ${profile.name}. A stylized placeholder is visible temporarily.` };
    if (status?.source === 'blender-base-hull') return { label: 'BASE HULL · PROTOTYPE',
      title: `Reference-modeled ${profile.name}, authored in Blender. Base hull with neutral materials; not an extracted or certified exact game mesh. No cosmetics or ship kits.` };
    if (status?.error) return { label: 'STYLIZED · ASSET UNAVAILABLE',
      title: `The ${profile.name} base-hull asset could not load. Showing its stylized fallback instead; switch ships or restart the companion to retry.` };
  }
  return profile.matched ? { label: 'STYLIZED · AUTO-MATCHED',
    title: `Stylized ${profile.name} silhouette selected automatically from ship identity. Not an exact game mesh.` }
    : { label: profile.code ? 'GENERIC FALLBACK' : 'AWAITING SHIP TYPE',
      title: 'No ship-specific model is available for this identity; showing a generic vessel.' };
}

export function embeddedGlbDocument(buffer) {
  // Enforce the offline asset contract before the generic loader can follow URIs.
  if (!(buffer instanceof ArrayBuffer) || buffer.byteLength < 20) throw new Error('Invalid base-hull asset');
  const view = new DataView(buffer);
  const jsonLength = view.getUint32(12, true);
  if (view.getUint32(0, true) !== 0x46546c67 || view.getUint32(4, true) !== 2
      || view.getUint32(8, true) !== buffer.byteLength || view.getUint32(16, true) !== 0x4e4f534a
      || jsonLength > buffer.byteLength - 20) throw new Error('Invalid base-hull GLB header');
  const document = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, jsonLength)));
  for (const resource of [...(document.buffers || []), ...(document.images || [])]) {
    if (Object.hasOwn(resource, 'uri')) throw new Error('Base-hull assets must be self-contained');
  }
  return document;
}

export function normalizeBaseShip(content, profile) {
  content.updateMatrixWorld(true);
  let bounds = new THREE.Box3().setFromObject(content);
  const size = bounds.getSize(new THREE.Vector3());
  if (bounds.isEmpty() || ![size.x, size.y, size.z].every(n => Number.isFinite(n) && n > 0)) {
    throw new Error('Base-hull asset has invalid geometry');
  }
  const normalized = new THREE.Group();
  normalized.add(content);
  normalized.scale.setScalar(6 / Math.max(size.x, size.z));
  normalized.updateMatrixWorld(true);
  bounds = new THREE.Box3().setFromObject(normalized);
  normalized.position.sub(bounds.getCenter(new THREE.Vector3()));
  const ship = new THREE.Group();
  ship.add(normalized);
  ship.updateMatrixWorld(true);
  const dimensions = new THREE.Box3().setFromObject(ship).getSize(new THREE.Vector3());
  ship.userData = { code: profile.code, matched: true, name: profile.name, family: profile.family,
    dimensions: [dimensions.x, dimensions.y, dimensions.z], accuracy: 'reference-prototype',
    source: 'blender-base-hull', sourceDimensionsMetres: [size.x, size.y, size.z] };
  return ship;
}

export async function loadBaseShip(profile, { signal, request = fetch } = {}) {
  const asset = baseShipAsset(profile.code);
  if (!asset) return null;
  const response = await request(asset.url, { signal, cache: 'no-store', credentials: 'same-origin' });
  if (!response.ok) throw new Error(`Base hull unavailable (${response.status})`);
  const buffer = await response.arrayBuffer();
  signal?.throwIfAborted();
  embeddedGlbDocument(buffer);
  const gltf = await new GLTFLoader().parseAsync(buffer, '');
  // Once parsed, the caller owns this scene, even if a selection changed during
  // parsing. It must dispose late arrivals rather than leaking GPU resources.
  try { return normalizeBaseShip(gltf.scene, profile); }
  catch (error) {
    const geometries = new Set(), materials = new Set();
    gltf.scene.traverse(object => {
      if (object.geometry) geometries.add(object.geometry);
      for (const material of Array.isArray(object.material) ? object.material : [object.material]) {
        if (material) materials.add(material);
      }
    });
    for (const geometry of geometries) geometry.dispose();
    for (const material of materials) material.dispose();
    throw error;
  }
}
