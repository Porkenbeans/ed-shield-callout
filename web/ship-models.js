// Original, procedural ship-specific silhouettes. These are stylized
// approximations, not Frontier meshes, paint jobs, or scale-accurate replicas.
import * as THREE from './vendor/three.module.min.js';

const OUTLINES = {
  generic: [[0,-3.2],[.5,-1.2],[2.65,1.4],[2.2,2],[.7,1.45],[0,1.8]],
  corvette: [[0,-3.2],[.3,-2.9],[.64,-1.7],[.78,-.2],[1.05,1.2],[1.62,2.15],[1.23,2.85],[0,2.7]],
  anaconda: [[0,-3.2],[.37,-2.8],[.64,-1.6],[.88,-.7],[1.12,1.8],[.94,2.85],[0,3]],
  imperial: [[0,-3.25],[.24,-2.2],[.44,-.5],[1.2,-.05],[1.85,1.25],[1.9,2.1],[1.55,2.25],[.6,1.35],[.37,2.8],[0,3]],
  python: [[0,-3],[.65,-2.4],[1.4,-.7],[2.05,1.35],[1.7,2.55],[0,2.7]],
  krait: [[0,-1.65],[.35,-1.65],[.82,-2.9],[1.75,-1.65],[2.65,1.3],[1.55,2.5],[0,2.5]],
  cobra: [[0,-2.12],[1.03,-2.02],[3.25,-.2],[2.95,1.7],[1.25,1.98],[0,1.8]],
  sidewinder: [[0,-2.4],[.9,-2.14],[2.3,1.28],[1.85,2.12],[0,2.12]],
  asp: [[0,-2.8],[1.4,-2.15],[2.65,-.4],[2.7,1.5],[1.25,2.6],[0,2.6]],
  diamondback: [[0,-2.9],[.68,-2.1],[.88,-.25],[1.72,.35],[1.8,2.3],[.88,2.1],[.72,2.8],[0,2.8]],
  eagle: [[0,-3.15],[.33,-1.05],[2.8,1.65],[2.95,2.7],[1.05,1.55],[.6,2.5],[0,2.7]],
  cargo: [[0,-2.9],[1.7,-2.9],[2.45,-1.75],[2.55,1.9],[1.8,2.7],[.8,2.4],[0,2.65]],
  lightCargo: [[0,-2.5],[.9,-2.3],[1.35,-.7],[1.25,1.8],[.85,2.4],[0,2.4]],
  liner: [[0,-3.3],[.38,-3.05],[.68,-2.15],[.73,.8],[1.05,2.15],[.6,2.9],[0,3.15]],
  vulture: [[0,-2.35],[.8,-2.35],[1.2,-1.3],[2.2,-.65],[2.4,2.1],[1.25,2.45],[0,2.15]],
  viper: [[0,-3],[.42,-2.6],[1,-.6],[1.4,1.9],[.9,2.65],[0,2.65]],
  fdl: [[0,-3.25],[.58,-2.2],[1.1,-.7],[2.1,2.15],[1.65,2.65],[0,2.65]],
  mamba: [[0,-2.9],[.42,-2.3],[.65,-.8],[1.45,-1.7],[2.35,-1.05],[2.05,2.5],[1.2,2.7],[.65,1.75],[0,2.35]],
  federal: [[0,-2.85],[.87,-2.7],[1.18,-.9],[1.8,.7],[1.83,2.25],[.8,2.85],[0,2.85]],
  mandalay: [[0,-3.2],[.35,-2.2],[.65,-.5],[2.75,.65],[2.3,2.2],[1.4,1.35],[.65,2.6],[0,2.8]],
  type8: [[0,-2.3],[.5,-2.3],[.9,-1.2],[1.4,-2.7],[2.1,-2.5],[2.2,2.1],[1.1,2.5],[.6,1.7],[0,2.7]],
};

function profile(name, family, options = {}) { return Object.freeze({ name, family, width: 1, length: 1, thickness: .34, ...options }); }

export const SHIP_PROFILES = Object.freeze({
  adder: profile('Adder', 'lightCargo', { width: 1.12, thickness: .6, canopy: -.95 }),
  anaconda: profile('Anaconda', 'anaconda', { thickness: .55, canopy: 1.45, turrets: true }),
  asp: profile('Asp Explorer', 'asp', { thickness: .5, canopy: -1.7 }),
  asp_scout: profile('Asp Scout', 'asp', { width: .91, length: .96, thickness: .39, canopy: -1.75, fins: true }),
  belugaliner: profile('Beluga Liner', 'liner', { width: 1.7, thickness: .85, fins: true, canopy: -2.2 }),
  cobramkiii: profile('Cobra Mk III', 'cobra', { canopy: -.9 }),
  cobramkiv: profile('Cobra Mk IV', 'cobra', { width: 1.04, length: 1.05, thickness: .5, canopy: -.7, fins: true }),
  cobramkv: profile('Cobra Mk V', 'cobra', { width: .94, length: 1.2, thickness: .3, canopy: -1.05, pods: true }),
  corsair: profile('Corsair', 'mamba', { width: 1.1, length: 1.16, canopy: -.45, pods: true, fins: true }),
  cutter: profile('Imperial Cutter', 'imperial', { canopy: -.6, pods: true, thickness: .35, smooth: true }),
  diamondback: profile('Diamondback Scout', 'diamondback', { width: .91, length: .92, thickness: .48, canopy: -1.55 }),
  diamondbackxl: profile('Diamondback Explorer', 'diamondback', { thickness: .65, canopy: -1.65, fins: true }),
  dolphin: profile('Dolphin', 'liner', { width: 1.2, length: .87, thickness: .6, canopy: -1.8 }),
  eagle: profile('Eagle', 'eagle', { canopy: -.45, fins: true }),
  empire_courier: profile('Imperial Courier', 'imperial', { width: .88, length: .92, canopy: -1.3, pods: true, smooth: true }),
  empire_eagle: profile('Imperial Eagle', 'eagle', { width: 1.1, thickness: .27, canopy: -.7, pods: true }),
  empire_trader: profile('Imperial Clipper', 'imperial', { width: 1.27, length: .9, canopy: -.85, pods: true, smooth: true }),
  federation_corvette: profile('Federal Corvette', 'corvette', { thickness: .5, canopy: .85, turrets: true, fins: true }),
  federation_dropship: profile('Federal Dropship', 'federal', { thickness: .75, canopy: -1.55 }),
  federation_dropship_mkii: profile('Federal Assault Ship', 'federal', { width: .91, thickness: .65, canopy: -1.65, fins: true }),
  federation_gunship: profile('Federal Gunship', 'federal', { width: 1.17, thickness: .7, canopy: -1.45, turrets: true }),
  ferdelance: profile('Fer-de-Lance', 'fdl', { canopy: -.65, thickness: .45 }),
  hauler: profile('Hauler', 'lightCargo', { width: .91, thickness: .65, canopy: -1.4 }),
  independant_trader: profile('Keelback', 'cargo', { width: .62, length: .87, thickness: .8, canopy: -2.1, pods: true }),
  krait_mkii: profile('Krait Mk II', 'krait', { canopy: -1.05, thickness: .36, pods: true }),
  krait_light: profile('Krait Phantom', 'krait', { width: 1.04, length: .96, canopy: -1.15, thickness: .25 }),
  mamba: profile('Mamba', 'mamba', { canopy: -.5, pods: true, thickness: .32 }),
  mandalay: profile('Mandalay', 'mandalay', { canopy: -1.15, thickness: .38, pods: true }),
  orca: profile('Orca', 'liner', { canopy: -2.15, thickness: .7 }),
  panthermkii: profile('Panther Clipper Mk II', 'cargo', { width: 1.15, length: 1.15, thickness: 1.0, pods: true, canopy: -2 }),
  python: profile('Python', 'python', { thickness: .45, canopy: -.75 }),
  python_nx: profile('Python Mk II', 'python', { width: 1.18, length: .96, thickness: .32, canopy: -.95, pods: true }),
  sidewinder: profile('Sidewinder', 'sidewinder', { thickness: .42, canopy: -.8 }),
  type6: profile('Type-6 Transporter', 'cargo', { width: .63, length: .92, thickness: .9, canopy: -2.2 }),
  type7: profile('Type-7 Transporter', 'cargo', { width: .66, length: 1.05, thickness: 1.4, canopy: -2.25, fins: true }),
  type8: profile('Type-8 Transporter', 'type8', { thickness: .8, canopy: -1.45, pods: true }),
  type9: profile('Type-9 Heavy', 'cargo', { width: 1.15, thickness: 1.05, canopy: -2.15 }),
  type9_military: profile('Type-10 Defender', 'cargo', { width: 1.2, length: 1.03, thickness: .95, canopy: -2.15, fins: true, turrets: true }),
  viper: profile('Viper Mk III', 'viper', { thickness: .4, canopy: -.95 }),
  viper_mkiv: profile('Viper Mk IV', 'viper', { width: 1.12, length: 1.04, thickness: .57, canopy: -.85, fins: true }),
  vulture: profile('Vulture', 'vulture', { thickness: .6, canopy: -1.55, pods: true }),
});
const FALLBACK = profile('Generic vessel', 'generic', { canopy: -.85, pods: true });

export function resolveShipProfile(code) {
  const key = typeof code === 'string' ? code.trim().toLowerCase() : '';
  return Object.hasOwn(SHIP_PROFILES, key) ? { ...SHIP_PROFILES[key], code: key, matched: true }
    : { ...FALLBACK, code: key, matched: false };
}

function material(darker = false) {
  return new THREE.MeshStandardMaterial({ color: darker ? 0x173844 : 0x295662,
    emissive: 0x12484b, emissiveIntensity: .45, metalness: .55, roughness: .48,
    transparent: true, opacity: .88, side: THREE.DoubleSide, flatShading: true });
}

function edges(geometry, surface, opacity = .68) {
  const mesh = new THREE.Mesh(geometry, surface);
  mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 25),
    new THREE.LineBasicMaterial({ color: 0x9ce8db, transparent: true, opacity, depthWrite: false })));
  return mesh;
}

function wire(points, opacity = .6, color = 0x83d3c6) {
  return new THREE.Line(new THREE.BufferGeometry().setFromPoints(points.map(p => new THREE.Vector3(...p))),
    new THREE.LineBasicMaterial({ color, transparent: true, opacity, depthWrite: false }));
}

function polygonGeometry(points, thickness) {
  const vertices = [], indices = [];
  for (const [scale, y] of [[.88,-thickness/2],[1,-thickness*.12],[.91,thickness/2]]) {
    for (const [x,z] of points) vertices.push(x*scale,y,z*scale);
  }
  const n = points.length;
  for (let ring=0; ring<2; ring++) for (let i=0; i<n; i++) {
    const a=ring*n+i,b=ring*n+(i+1)%n;
    indices.push(a,b,b+n,a,b+n,a+n);
  }
  const triangles = THREE.ShapeUtils.triangulateShape(points.map(p => new THREE.Vector2(...p)), []);
  for (const [a,b,c] of triangles) indices.push(a,c,b,a+2*n,b+2*n,c+2*n);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position',new THREE.Float32BufferAttribute(vertices,3));
  geometry.setIndex(indices); geometry.computeVertexNormals();
  return geometry;
}

function loft(stations) {
  const vertices=[], indices=[];
  for (const [z,w,h,b=-.22] of stations) vertices.push(-w,0,z,-w*.8,h*.75,z,0,h,z,w*.8,h*.75,z,w,0,z,0,b,z);
  for(let i=0;i<stations.length-1;i++) for(let j=0;j<6;j++) {
    const a=i*6+j,b=i*6+(j+1)%6;
    indices.push(a,b,b+6,a,b+6,a+6);
  }
  for(let i=1;i<5;i++) { const n=(stations.length-1)*6; indices.push(0,i+1,i,n,n+i,n+i+1); }
  const geometry=new THREE.BufferGeometry();
  geometry.setAttribute('position',new THREE.Float32BufferAttribute(vertices,3));
  geometry.setIndex(indices); geometry.computeVertexNormals(); return geometry;
}

function box(group, position, size, surface, rotation=0) {
  const mesh=edges(new THREE.BoxGeometry(...size),surface,.5);
  mesh.position.set(...position); mesh.rotation.y=rotation; group.add(mesh); return mesh;
}

function canopy(group,p,surface) {
  const z=p.canopy??-.8;
  const raised=['corvette','anaconda'].includes(p.family);
  const y=p.thickness/2+(raised ? .65 : .25);
  if(raised) box(group,[0,y-.16,z+.25],[.75,.3,1.1],surface);
  const mesh=edges(new THREE.OctahedronGeometry(.42),new THREE.MeshStandardMaterial({
    color:0x163a45,emissive:0x397d78,emissiveIntensity:.5,roughness:.15,metalness:.7,
    transparent:true,opacity:.9,side:THREE.DoubleSide }),.72);
  mesh.position.set(0,y,z); mesh.scale.set(1,.52,1.55); group.add(mesh);
  group.add(wire([[-.27,y+.08,z-.26],[0,y+.22,z-.47],[.27,y+.08,z-.26]],.85,0xf0d8a8));
}

function engine(group,x,y,z,radius,surface) {
  const tube=new THREE.Mesh(new THREE.CylinderGeometry(radius,radius*.93,.12,12),surface);
  tube.rotation.x=Math.PI/2; tube.position.set(x,y,z); group.add(tube);
  const core=new THREE.Mesh(new THREE.CircleGeometry(radius*.77,12),
    new THREE.MeshBasicMaterial({color:0xa7ffeb,transparent:true,opacity:.85,side:THREE.DoubleSide}));
  core.position.set(x,y,z+.065); group.add(core);
}

function detail(group,p,surface,half) {
  const industrial=['cargo','lightCargo','type8','federal'].includes(p.family);
  const longship=['corvette','anaconda'].includes(p.family);
  const y=p.thickness/2;
  if(longship) {
    group.add(edges(loft([[-2.6,.1,.07],[-1.5,.32,.18],[.2,.57,.36],[1.6,.65,.65],[2.55,.54,.35]]),surface));
    for(const side of [-1,1]) {
      for(let i=0;i<7;i++) group.add(wire([[side*.68,y+.12,-.3+i*.28],[side*.95,y-.02,-.18+i*.28]],.65));
      box(group,[side*.7,y+.08,2.1],[.43,.35,1.15],surface);
    }
  } else if(industrial) {
    const w=Math.max(...half.map(([x])=>x));
    box(group,[0,y*.1,.35],[w*1.25,p.thickness*.9,3.1],surface);
    for(const side of [-1,1]) for(let i=0;i<4;i++) {
      box(group,[side*w*.66,y*.05,-1.1+i*.75],[w*.43,p.thickness*.85,.62],surface);
      group.add(wire([[side*w*.7,y+.07,-1.35+i*.75],[side*w*.7,y+.07,-.85+i*.75]],.8));
    }
  } else if(p.family==='liner') {
    group.add(edges(loft([[-3,.15,.1],[-2.5,.5,.42],[-1.4,.65,.6],[.9,.63,.65],[2.4,.43,.36],[3,.08,.02]]),surface,.48));
    for(const side of [-1,1]) group.add(wire([[side*.3,y+.34,-2.3],[side*.56,y+.5,-1.2],[side*.55,y+.5,1.3],[side*.3,y+.22,2.5]],.7));
  } else {
    const nose=p.family==='krait'?-1.4:-2.3;
    group.add(edges(loft([[nose,.08,.05],[-1.1,.3,.22],[.2,.52,.4],[1.35,.5,.28],[2,.26,.12]]),surface,.55));
    for(const side of [-1,1]) group.add(wire([[side*.4,y+.12,-1.1],[side*.95,y+.02,.6],[side*1.6,y-.03,1.6]],.65));
  }
  const width=Math.max(...half.map(([x])=>x));
  for(const side of [-1,1]) {
    if(p.pods) {
      const x=side*width*.76,z=p.family==='mamba' ? .45 : 1.45;
      box(group,[x,0,z],[.42,.32,p.family==='mamba' ? 3.8 : 1.6],surface,-side*.05);
      engine(group,x,0,z+(p.family==='mamba' ? 1.92 : .82),.15,surface);
    }
    if(p.fins) {
      const fin=edges(polygonGeometry([[0,-.6],[.5,.1],[.4,.65],[0,.45]],.055),surface,.6);
      fin.rotation.z=side*Math.PI/2.4; fin.position.set(side*width*.67,y,1.7); group.add(fin);
    }
    if(p.turrets) {
      box(group,[side*.42,y+.52,1.6],[.25,.18,.45],surface);
      box(group,[side*.42,y+.55,1.2],[.065,.065,.7],surface);
    }
    const edge=half.reduce((best,point)=>point[0]>best[0]?point:best,half[0]);
    const lamp=new THREE.Mesh(new THREE.SphereGeometry(.025,6,6),
      new THREE.MeshBasicMaterial({color:side<0?0xffb398:0x9fffe2}));
    lamp.position.set(side*edge[0],0,edge[1]);group.add(lamp);
  }
  const rear=Math.max(...half.map(([,z])=>z));
  const engines=longship||p.family==='krait'?[-.52,0,.52]:[-.42,.42];
  for(const x of engines) engine(group,x,-.02,rear-.1,longship ? .18 : .14,surface);
}

export function createShipModel(code) {
  const p=resolveShipProfile(code);
  const group=new THREE.Group();
  const half=OUTLINES[p.family];
  const points=[...half,...half.slice(1,-1).reverse().map(([x,z])=>[-x,z])];
  const surface=material();
  group.add(edges(polygonGeometry(points,p.thickness),surface));
  detail(group,p,material(true),half);
  canopy(group,p,material(true));
  group.scale.set(p.width,1,p.length);
  group.updateMatrixWorld(true);
  let bounds=new THREE.Box3().setFromObject(group);
  const scale=6/Math.max(bounds.getSize(new THREE.Vector3()).x,bounds.getSize(new THREE.Vector3()).z);
  group.scale.multiplyScalar(scale);group.updateMatrixWorld(true);
  bounds=new THREE.Box3().setFromObject(group);
  group.position.sub(bounds.getCenter(new THREE.Vector3()));group.updateMatrixWorld(true);
  bounds=new THREE.Box3().setFromObject(group);
  const dimensions=bounds.getSize(new THREE.Vector3());
  group.userData={code:p.code,matched:p.matched,name:p.name,family:p.family,
    dimensions:[dimensions.x,dimensions.y,dimensions.z],accuracy:'stylized'};
  return group;
}

export function disposeObject(root) {
  const geometries=new Set(),materials=new Set(),textures=new Set();
  root.traverse(object=>{
    if(object.geometry)geometries.add(object.geometry);
    const list=Array.isArray(object.material)?object.material:[object.material];
    for(const surface of list)if(surface){
      materials.add(surface);
      for(const value of Object.values(surface))if(value?.isTexture)textures.add(value);
    }
  });
  for(const geometry of geometries)geometry.dispose();
  for(const surface of materials)surface.dispose();
  for(const texture of textures)texture.dispose();
}
