// Original procedural flight cues. No game textures, sound or remote assets.
import * as THREE from './vendor/three.module.min.js';

const ACTIVE = new Set(['charging', 'supercruise', 'hyperspace']);
const SOURCES = new Set(['status', 'journal', 'demo']);
const STREAMS = 160, RINGS = 7, SEGMENTS = 48;
const CYAN = new THREE.Color('#64dbf3'), VIOLET = new THREE.Color('#a19bff');
const fraction = n => n - Math.floor(n);

export function travelMode(state) {
  const travel = state?.travel;
  if (!SOURCES.has(travel?.source) || !ACTIVE.has(travel.mode)) return 'normal';
  if (travel.source === 'demo' && state.mode !== 'demo') return 'normal';
  return travel.mode;
}

export function describeTravel(mode) {
  return ({ charging: 'FSD CHARGING', supercruise: 'SUPERCRUISE', hyperspace: 'HYPERSPACE TRANSIT' })[mode] || '';
}

function segments(count, colored = false) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(new Float32Array(count * 6), 3)
    .setUsage(THREE.DynamicDrawUsage));
  if (colored) geometry.setAttribute('color', new THREE.BufferAttribute(new Float32Array(count * 6), 3));
  const material = new THREE.LineBasicMaterial({ color: 0xffffff, vertexColors: colored,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0 });
  const object = new THREE.LineSegments(geometry, material);
  object.frustumCulled = false; // Small dynamic buffers, always bounded around the vessel.
  return object;
}

export class TravelEffects {
  constructor({ reducedMotion = false } = {}) {
    this.group = new THREE.Group();
    this.group.name = 'procedural-travel-effects';
    this.group.visible = false;
    this.mode = 'normal'; this.enabled = true; this.reducedMotion = reducedMotion;
    this.elapsed = 0; this.strength = 0;
    this.radiusX = 2.5; this.radiusY = 1.6;
    this.streams = segments(STREAMS, true);
    this.rings = segments(RINGS * SEGMENTS);
    const material = new THREE.ShaderMaterial({
      uniforms: { uTime: { value: 0 }, uOpacity: { value: 0 }, uColor: { value: VIOLET.clone() } },
      vertexShader: `varying vec2 vUv;
        void main(){vUv=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);}`,
      fragmentShader: `varying vec2 vUv;uniform float uTime;uniform float uOpacity;uniform vec3 uColor;
        void main(){
          float flow=vUv.x*31.4159+vUv.y*8.0-uTime*0.7;
          float ribbons=pow(0.5+0.5*sin(flow),12.0);
          float fine=pow(0.5+0.5*sin(vUv.x*125.6637-vUv.y*6.0-uTime),28.0);
          float fade=smoothstep(0.0,0.2,vUv.y)*smoothstep(0.0,0.2,1.0-vUv.y);
          gl_FragColor=vec4(uColor,(ribbons*0.7+fine*0.3)*fade*uOpacity);
        }`,
      transparent: true, side: THREE.DoubleSide, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const geometry = new THREE.CylinderGeometry(1, 1, 1, 64, 1, true);
    geometry.rotateX(Math.PI / 2);
    this.tunnel = new THREE.Mesh(geometry, material);
    this.group.add(this.tunnel, this.streams, this.rings);
    this.disposed = false;
    this.fit([3.2, 1.0, 6]);
  }

  fit(dimensions) {
    const [width, height] = dimensions;
    this.radiusX = Math.max(2.1, width / 2 + 0.8);
    this.radiusY = Math.max(1.45, height / 2 + 0.85);
    this.tunnel.scale.set(this.radiusX * 1.36, this.radiusY * 1.36, 17);
  }

  setState(mode, enabled = true) {
    if (this.disposed) return;
    const next = ACTIVE.has(mode) ? mode : 'normal';
    if (next !== this.mode) { this.elapsed = 0; this.strength = 0; }
    this.mode = next; this.enabled = enabled;
    this.group.visible = enabled && ACTIVE.has(next);
    if (!this.group.visible) this.strength = 0;
  }

  step(dt) {
    if (this.disposed || !this.group.visible) return;
    const jump = this.mode === 'hyperspace', charging = this.mode === 'charging';
    const delta = Number.isFinite(dt) ? THREE.MathUtils.clamp(dt, 0, 0.08) : 0;
    if (!this.reducedMotion) this.elapsed += delta;
    this.strength = this.reducedMotion ? 0.35 : Math.min(1, this.strength + delta * 2.8);
    const time = this.elapsed;
    const color = jump || charging ? VIOLET : CYAN;
    this.streams.visible = !charging;
    this.tunnel.visible = jump;
    this.streams.material.opacity = (jump ? 0.8 : 0.63) * this.strength;
    this.rings.material.color.copy(color);
    this.rings.material.opacity = (charging ? 0.27 : jump ? 0.32 : 0.22) * this.strength;
    this.tunnel.material.uniforms.uTime.value = time;
    this.tunnel.material.uniforms.uOpacity.value = 0.18 * this.strength;
    const positions = this.streams.geometry.attributes.position.array;
    const colors = this.streams.geometry.attributes.color.array;
    const count = jump ? STREAMS : 96;
    this.streams.geometry.setDrawRange(0, count * 2);
    for (let i = 0; i < count; i++) {
      const angle = i * 2.39996323;
      const radius = 1 + fraction(i * 0.61803399) * 0.65;
      const z = fraction(i * 0.75487767 + time * (jump ? 1.05 : 0.31)) * 18 - 9;
      const curl = jump ? Math.sin(z * 0.18 + time * 0.18) * 0.1 : 0;
      const x = Math.cos(angle + curl) * this.radiusX * radius;
      const y = Math.sin(angle + curl) * this.radiusY * radius;
      const length = (jump ? 1.2 : 0.36) + fraction(i * 0.41421356) * (jump ? 1.8 : 0.65);
      const offset = i * 6;
      positions[offset] = x; positions[offset + 1] = y; positions[offset + 2] = z - length;
      positions[offset + 3] = x; positions[offset + 4] = y; positions[offset + 5] = z;
      const tint = jump && i % 3 ? VIOLET : CYAN;
      colors[offset] = tint.r * 0.05; colors[offset + 1] = tint.g * 0.05; colors[offset + 2] = tint.b * 0.05;
      colors[offset + 3] = tint.r; colors[offset + 4] = tint.g; colors[offset + 5] = tint.b;
    }
    this.streams.geometry.attributes.position.needsUpdate = true;
    this.streams.geometry.attributes.color.needsUpdate = true;
    const ringPositions = this.rings.geometry.attributes.position.array;
    const ringCount = charging ? 2 : jump ? RINGS : 3;
    this.rings.geometry.setDrawRange(0, ringCount * SEGMENTS * 2);
    for (let ring = 0; ring < ringCount; ring++) {
      const phase = fraction(ring / ringCount + time * (charging ? 0.12 : jump ? 0.46 : 0.12));
      const z = charging ? (ring ? 3.8 : -3.8) : phase * 18 - 9;
      const radius = charging ? 1.06 : 1.16 + Math.abs(z) * 0.025;
      for (let segment = 0; segment < SEGMENTS; segment++) {
        for (let endpoint = 0; endpoint < 2; endpoint++) {
          const angle = (segment + endpoint) / SEGMENTS * Math.PI * 1.76 + ring * 0.67 + time * 0.09;
          const offset = (ring * SEGMENTS + segment) * 6 + endpoint * 3;
          ringPositions[offset] = Math.cos(angle) * this.radiusX * radius;
          ringPositions[offset + 1] = Math.sin(angle) * this.radiusY * radius;
          ringPositions[offset + 2] = z;
        }
      }
    }
    this.rings.geometry.attributes.position.needsUpdate = true;
  }

  diagnostics() {
    return { travelMode: this.mode, travelEffectsActive: this.group.visible,
      travelPhase: this.elapsed, reducedMotion: this.reducedMotion };
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.group.visible = false;
    for (const object of this.group.children) {
      object.geometry.dispose(); object.material.dispose();
    }
    this.group.clear();
  }
}
