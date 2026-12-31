// Journal-selected local base hulls with honest procedural fallbacks.
import * as THREE from './vendor/three.module.min.js';
import { createShipModel, disposeObject, resolveShipProfile } from './ship-models.js';
import { baseShipAsset, loadBaseShip } from './ship-assets.js';
import { TravelEffects, travelMode } from './travel-effects.js';
import { ShieldRipples, SHIELD_RIPPLE_GLSL } from './shield-ripples.js';
import { ShieldTransitions, SHIELD_TRANSITION_GLSL } from './shield-transitions.js';

const CYAN = new THREE.Color('#74e4d3');
const RED = new THREE.Color('#ff7d70');
const GREY = new THREE.Color('#526e7e');

function line(points, color = 0x6db9b5, opacity = 0.6, dashed = false) {
  const geometry = new THREE.BufferGeometry().setFromPoints(points.map(p => new THREE.Vector3(...p)));
  const material = dashed
    ? new THREE.LineDashedMaterial({ color, transparent: true, opacity, dashSize: 0.1, gapSize: 0.13, depthWrite: false })
    : new THREE.LineBasicMaterial({ color, transparent: true, opacity, depthWrite: false });
  const result = new THREE.Line(geometry, material);
  if (dashed) result.computeLineDistances();
  return result;
}

function ellipse(rx, rz, y, start = 0, end = Math.PI * 2, color = 0x497a7d, opacity = 0.3, dashed = false) {
  const points = Array.from({ length: 161 }, (_, i) => {
    const angle = start + (end - start) * i / 160;
    return [Math.cos(angle) * rx, y, Math.sin(angle) * rz];
  });
  return line(points, color, opacity, dashed);
}

function createShield(ripples) {
  const group = new THREE.Group();
  const material = new THREE.ShaderMaterial({
    uniforms: { uColor: { value: CYAN.clone() }, uStrength: { value: 0 },
      uShieldCycle: { value: new THREE.Vector2() }, ...ripples.uniforms },
    vertexShader: `varying vec3 vNormal; varying vec3 vView; varying vec3 vShieldPosition; varying vec2 vShieldUV;
      void main(){ vec4 pos=modelViewMatrix*vec4(position,1.0); vShieldPosition=position;
      vShieldUV=uv; vNormal=normalize(normalMatrix*normal); vView=-pos.xyz; gl_Position=projectionMatrix*pos; }`,
    fragmentShader: `uniform vec3 uColor; uniform float uStrength;
      varying vec3 vNormal; varying vec3 vView; varying vec3 vShieldPosition; varying vec2 vShieldUV;
      ${SHIELD_RIPPLE_GLSL}
      ${SHIELD_TRANSITION_GLSL}
      void main(){float edge=pow(1.0-abs(dot(normalize(vNormal),normalize(vView))),3.1);
      float ripple=shieldRipple(vShieldPosition)*(0.5+uStrength*0.5);
      gl_FragColor=shieldTransition(vec4(uColor,(0.006+edge*0.115)*uStrength+ripple),vShieldUV,edge);}`,
    transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending,
  });
  const bubble = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 24), material);
  bubble.scale.set(3.5, 1.55, 3.95); bubble.position.z = -0.25; group.add(bubble);
  const arcs = new THREE.Group();
  for (const y of [-0.65, 0, 0.65]) {
    const scale = Math.sqrt(1 - (y / 1.55) ** 2);
    const ring = ellipse(3.5 * scale, 3.95 * scale, y, 0, Math.PI * 2, 0x74d2c9, y === 0 ? 0.4 : 0.17, y !== 0);
    ring.position.z = -0.25; arcs.add(ring);
  }
  for (const angle of [0.35, Math.PI / 2, 2.8]) {
    const points = Array.from({ length: 81 }, (_, i) => {
      const a = i / 80 * Math.PI;
      return [Math.cos(a) * 3.5 * Math.cos(angle), Math.sin(a) * 1.55,
        Math.cos(a) * 3.95 * Math.sin(angle) - 0.25];
    });
    arcs.add(line(points, 0x75c4bb, 0.19, true));
  }
  group.add(arcs);
  return { group, bubble, baseScale: bubble.scale.clone(), arcs, material };
}

export class ShipScene {
  constructor(element, { assetLoader = loadBaseShip } = {}) {
    this.element = element;
    this.motionQuery = matchMedia('(prefers-reduced-motion: reduce)');
    this.reducedMotion = this.motionQuery.matches;
    this.autoRotate = !this.reducedMotion;
    this.wireframe = false;
    this.yaw = 0.62; this.elevation = 0.57; this.distance = 12.7;
    this.health = 0; this.valid = false; this.lastFrame = 0; this.elapsed = 0;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(38, 1, 0.1, 70);
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.75));
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.2;
    element.prepend(this.renderer.domElement);
    // Neutral studio lighting preserves authored base-hull materials; cyan
    // belongs to the shield and the stylized fallback, not every ship surface.
    this.scene.add(new THREE.HemisphereLight(0xd6e5f1, 0x465365, 2.0));
    const key = new THREE.DirectionalLight(0xf3f5ff, 3.4); key.position.set(-3, 7, -6); this.scene.add(key);
    const fill = new THREE.DirectionalLight(0x9fb9d3, 1.8); fill.position.set(5, 2, -2); this.scene.add(fill);
    const rim = new THREE.PointLight(0xb0e4e6, 34, 17); rim.position.set(4, 2.8, 4); this.scene.add(rim);
    this.ship = createShipModel('');
    this.requestedShipCode = '';
    this.selectionGeneration = 0;
    this.assetRequest = null;
    this.loadAsset = assetLoader;
    this.disposed = false;
    this.modelStatus = { source: 'procedural', loading: false, error: '' };
    this.modelSwitches = 0;
    this.telemetryUpdates = 0;
    this.scene.add(this.ship);
    this.ripples = new ShieldRipples({ reducedMotion: this.reducedMotion });
    this.transitions = new ShieldTransitions();
    this.shieldOnline = false;
    this.shield = createShield(this.ripples); this.scene.add(this.shield.group);
    this.travel = new TravelEffects({ reducedMotion: this.reducedMotion });
    this.scene.add(this.travel.group);
    this.motionChanged = event => {
      this.reducedMotion = event.matches;
      this.travel.reducedMotion = event.matches;
      this.ripples.setReducedMotion(event.matches);
      this.transitions.reset(); this.applyEnvelope();
      if (event.matches) this.setAutoRotate(false);
    };
    this.motionQuery.addEventListener('change', this.motionChanged);
    this.visibilityChanged = () => {
      this.ripples.reset(); this.transitions.reset(); this.applyEnvelope(); this.lastFrame = 0;
    };
    document.addEventListener('visibilitychange', this.visibilityChanged);
    this.floor = new THREE.Group();
    for (let i = 1; i <= 6; i++) this.floor.add(ellipse(i * 0.76, i * 0.76, -1.52, 0, Math.PI * 2, 0x466c76, i === 5 ? 0.32 : 0.12, i === 6));
    for (let i = 0; i < 48; i++) {
      const angle = i * Math.PI * 2 / 48;
      this.floor.add(line([[Math.cos(angle) * 4.35, -1.52, Math.sin(angle) * 4.35],
        [Math.cos(angle) * (i % 4 === 0 ? 4.12 : 4.24), -1.52, Math.sin(angle) * (i % 4 === 0 ? 4.12 : 4.24)]], 0x74adb0, 0.32));
    }
    this.scene.add(this.floor);
    this.shipMaterials = [];
    this.ship.traverse(object => {
      if (object.isMesh && object.material.isMeshStandardMaterial) this.shipMaterials.push(object.material);
    });
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(element);
    this.bindControls(); this.resize();
    this.frame = this.frame.bind(this);
    this.renderer.setAnimationLoop(this.frame);
  }

  resize() {
    const width = this.element.clientWidth, height = this.element.clientHeight;
    if (width < 1 || height < 1) return;
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height; this.camera.updateProjectionMatrix();
    this.renderer.render(this.scene, this.camera);
    this.renderedShipCode = this.ship.userData.code;
    this.renderedModelSwitches = this.modelSwitches;
    this.renderedModelSource = this.ship.userData.source || 'procedural';
  }

  bindControls() {
    const canvas = this.renderer.domElement;
    let drag = null;
    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      drag = { x: event.clientX, y: event.clientY, id: event.pointerId };
      canvas.setPointerCapture(event.pointerId);
      this.setAutoRotate(false);
    });
    canvas.addEventListener('pointermove', event => {
      if (!drag || drag.id !== event.pointerId) return;
      this.yaw -= (event.clientX - drag.x) * 0.008;
      this.elevation = THREE.MathUtils.clamp(this.elevation + (event.clientY - drag.y) * 0.005, 0.08, 1.28);
      drag.x = event.clientX; drag.y = event.clientY;
    });
    const end = () => { drag = null; };
    canvas.addEventListener('pointerup', end); canvas.addEventListener('pointercancel', end);
    canvas.addEventListener('lostpointercapture', end);
    canvas.addEventListener('wheel', event => {
      event.preventDefault(); this.distance = THREE.MathUtils.clamp(this.distance + event.deltaY * 0.007, 8.0, 19);
    }, { passive: false });
  }

  setAutoRotate(value) {
    this.autoRotate = value;
    this.element.dispatchEvent(new CustomEvent('rotationchange', { detail: value }));
  }

  setWireframe(value) {
    this.wireframe = value;
    for (const material of this.shipMaterials) material.wireframe = value;
  }

  reset() { this.yaw = 0.62; this.elevation = 0.57; this.distance = 12.7; }

  replaceShip(replacement) {
    this.scene.remove(this.ship);
    disposeObject(this.ship);
    this.ship = replacement;
    this.scene.add(replacement);
    this.shipMaterials = [];
    replacement.traverse(object => {
      if (!object.isMesh) return;
      for (const material of Array.isArray(object.material) ? object.material : [object.material]) {
        if (material?.isMeshStandardMaterial && !this.shipMaterials.includes(material)) this.shipMaterials.push(material);
      }
    });
    this.setWireframe(this.wireframe);
    const [width, height, length] = replacement.userData.dimensions;
    const scale = new THREE.Vector3((width / 2 + .6) / 3.5, (height / 2 + .7) / 1.55, (length / 2 + .65) / 3.95);
    this.shield.group.scale.copy(scale);
    this.shield.group.position.z = .25 * scale.z;
    this.travel.fit(replacement.userData.dimensions);
    this.modelSwitches++;
  }

  setShip(code) {
    const profile = resolveShipProfile(code);
    if (this.disposed || this.requestedShipCode === profile.code) return;
    this.requestedShipCode = profile.code;
    this.ripples.reset();
    this.transitions.reset();
    const generation = ++this.selectionGeneration;
    this.assetRequest?.abort();
    this.assetRequest = null;
    this.modelStatus = { source: 'procedural', loading: Boolean(baseShipAsset(profile.code)), error: '' };
    this.replaceShip(createShipModel(profile.code));
    if (!baseShipAsset(profile.code)) return;
    const request = new AbortController();
    this.assetRequest = request;
    this.loadAsset(profile, { signal: request.signal }).then(replacement => {
      if (this.disposed || generation !== this.selectionGeneration) {
        disposeObject(replacement);
        return;
      }
      this.assetRequest = null;
      this.replaceShip(replacement);
      this.modelStatus = { source: 'blender-base-hull', loading: false, error: '' };
      this.element.dispatchEvent(new CustomEvent('modelchange'));
    }).catch(error => {
      if (this.disposed || generation !== this.selectionGeneration || error.name === 'AbortError') return;
      this.assetRequest = null;
      this.modelStatus = { source: 'procedural', loading: false, error: error.message || 'Base hull unavailable' };
      this.element.dispatchEvent(new CustomEvent('modelchange'));
    });
  }

  applyEnvelope() {
    const { kind, progress: t } = this.transitions;
    const { bubble, baseScale, arcs, material } = this.shield;
    const collapsing = kind === 'collapse', restoring = kind === 'restore';
    const color = !this.valid ? GREY : !this.shieldOnline || this.health <= 0.25 ? RED : CYAN;
    material.uniforms.uShieldCycle.value.set(collapsing ? -1 : restoring ? 1 : 0, t);
    material.uniforms.uColor.value.copy(color);
    material.uniforms.uStrength.value = this.shieldOnline ? this.health : 0;
    bubble.visible = this.shieldOnline || collapsing;
    // Leave the per-ship group fit intact. Only the energy surface contracts.
    const scale = collapsing ? 1 - 0.26 * t * t : restoring ? 1 - 0.24 * (1 - t) ** 3 : 1;
    bubble.scale.copy(baseScale).multiplyScalar(scale);
    const opacity = !this.valid ? 0.045 : this.shieldOnline ? 0.1 + this.health * 0.3 : 0;
    arcs.children.forEach((arc, index) => {
      const fade = restoring ? THREE.MathUtils.smoothstep(t, index === 1 ? 0.15 : 0.35, 0.9) : 1;
      arc.material.color.copy(color);
      arc.material.opacity = (collapsing ? 0.17 * (1 - t) ** 3 : opacity * fade) * (index === 1 ? 1 : 0.48);
    });
  }

  update(state) {
    if (this.disposed) return;
    this.telemetryUpdates++;
    this.setShip(state.ship?.code);
    this.travel.setState(travelMode(state), state.travel_effects !== false);
    this.valid = ['live', 'demo'].includes(state.mode) && Number.isFinite(state.shield_pct);
    this.health = this.valid ? state.shield_pct / 100 : 0;
    this.shieldOnline = this.valid && (state.shield_online ?? (state.shields_up !== false && state.shield_pct > 0.05));
    this.ripples.observe(state, this.shieldOnline && state.shield_ripples !== false && !document.hidden);
    this.transitions.observe(state, state.shield_transitions !== false && !this.reducedMotion && !document.hidden);
    this.applyEnvelope();
    const hullDamage = this.valid && Number.isFinite(state.hull_pct) ? 1 - state.hull_pct / 100 : 0;
    // The base-hull path remains opaque and keeps its authored materials.
    // Telemetry changes the shield, not an invented paint/wear/damage state.
    if (this.ship.userData.source === 'blender-base-hull') return;
    for (const material of this.shipMaterials) {
      material.emissive.copy(this.valid ? CYAN : GREY).multiplyScalar(0.11);
      if (hullDamage > 0.5) material.emissive.lerp(RED.clone().multiplyScalar(0.25), hullDamage);
      material.opacity = this.valid ? 0.88 : 0.45;
    }
  }

  frame(timestamp) {
    if (document.hidden || timestamp - this.lastFrame < 1000 / 30) return;
    const dt = this.lastFrame ? Math.min(0.08, (timestamp - this.lastFrame) / 1000) : 0;
    this.lastFrame = timestamp; this.elapsed += dt;
    if (this.autoRotate) this.yaw += dt * 0.055;
    this.ship.position.y = this.reducedMotion ? 0 : Math.sin(this.elapsed * 0.8) * 0.055;
    this.travel.group.position.y = this.ship.position.y;
    this.travel.step(dt);
    this.ripples.step();
    if (this.transitions.kind) {
      this.transitions.step();
      this.applyEnvelope();
    }
    const distance = this.distance * Math.max(1, 1.4 / this.camera.aspect);
    this.camera.position.set(Math.sin(this.yaw) * Math.cos(this.elevation) * distance,
      Math.sin(this.elevation) * distance, -Math.cos(this.yaw) * Math.cos(this.elevation) * distance);
    this.camera.lookAt(0, -0.15, -0.1);
    this.renderer.render(this.scene, this.camera);
    this.renderedShipCode = this.ship.userData.code;
    this.renderedModelSwitches = this.modelSwitches;
    this.renderedModelSource = this.ship.userData.source || 'procedural';
  }

  diagnostics() {
    return { renderer: 'three-webgl', triangles: this.renderer.info.render.triangles,
      calls: this.renderer.info.render.calls, autoRotate: this.autoRotate, wireframe: this.wireframe,
      validTelemetry: this.valid, shipCode: this.ship.userData.code, modelName: this.ship.userData.name,
      renderedShipCode: this.renderedShipCode,
      renderedModelSwitches: this.renderedModelSwitches, renderedModelSource: this.renderedModelSource,
      family: this.ship.userData.family, matchedModel: this.ship.userData.matched,
      modelSource: this.modelStatus.source, modelLoading: this.modelStatus.loading,
      modelError: this.modelStatus.error, accuracy: this.ship.userData.accuracy,
      requestedShipCode: this.requestedShipCode,
      modelSwitches: this.modelSwitches, dimensions: this.ship.userData.dimensions,
      geometries: this.renderer.info.memory.geometries, textures: this.renderer.info.memory.textures,
      telemetryUpdates: this.telemetryUpdates, camera: [this.yaw, this.elevation, this.distance],
      shieldOnline: this.shieldOnline, shieldTransition: this.transitions.kind,
      shieldTransitionProgress: this.transitions.progress, shieldVisible: this.shield.bubble.visible,
      ...this.travel.diagnostics(), ...this.ripples.diagnostics() };
  }

  dispose() {
    this.disposed = true; this.selectionGeneration++;
    this.assetRequest?.abort(); this.assetRequest = null;
    this.renderer.setAnimationLoop(null); this.resizeObserver.disconnect();
    this.motionQuery.removeEventListener('change', this.motionChanged);
    document.removeEventListener('visibilitychange', this.visibilityChanged);
    this.travel.dispose();
    this.ripples.dispose();
    this.transitions.reset();
    disposeObject(this.scene);
    this.renderer.dispose();
  }
}
