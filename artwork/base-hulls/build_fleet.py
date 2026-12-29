"""Author five work-in-progress base hulls in Blender; no imports or tracing.

blender --background --python artwork/base-hulls/build_fleet.py -- --render
Optional: --ships python krait_mkii anaconda cutter cobramkiii

Each design below has its own stations, silhouette, superstructure and details.
Coordinates are hand-authored fractions of each ship's reference dimensions:
X=starboard, Y=astern, Z=up. Reference pictures are visual aids only and are
never loaded by this script. Blender +Y is the bow; glTF therefore faces -Z.
The existing Corvette and original Shield Callout are not build targets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from itertools import pairwise
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CATALOG = json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))


class Surface:
    """Exact projected top triangles, so panels never cut through hull chines."""
    def __init__(self, triangles, fallback, offset=0):
        self.triangles, self.fallback, self.offset = triangles, fallback, offset

    @staticmethod
    def weights(x, y, tri):
        a, b, c = tri
        denominator = (b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(denominator) < 1e-12:
            return None
        u = ((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(y-c[1]))/denominator
        v = ((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(y-c[1]))/denominator
        return u, v, 1-u-v

    def __call__(self, x, y):
        heights=[]
        for tri in self.triangles:
            weights=self.weights(x,y,tri)
            if weights and min(weights)>=-1e-7:
                heights.append(sum(w*p[2] for w,p in zip(weights,tri)))
        return (max(heights) if heights else self.fallback(x,y))+self.offset


class Model:
    def __init__(self, code):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.code, self.spec = code, CATALOG[code]
        self.width, self.height, self.length = self.spec["dimensions_metres"]
        self.parts, self.groups, self.cuts = [], {}, set()
        self.edge_size = min(self.width, self.length) * .0007
        self.hull = self.material("Hull | neutral alloy", (.12, .145, .17))
        self.armor = self.material("Armor | lighter alloy", (.25, .28, .31))
        self.edge = self.material("Edges | machined metal", (.075, .10, .13), metallic=.65)
        self.dark = self.material("Recess | graphite", (.014, .020, .028), metallic=.15)
        self.glass = self.material("Canopy | dark glazing", (.012, .036, .052), metallic=.4, roughness=.19)
        self.light = self.material("Fixed navigation lamps", (.55, .7, .8), emission=(.25, .4, .5))
        self.blue = self.material("Recessed engine emitter", (.035, .14, .23), emission=(.04, .24, .45))
        self.vent_mat = self.material("Radiators | dark metal", (.055, .066, .077), roughness=.7)

    def xyz(self, x, y, z):
        return (x * self.width, -y * self.length, z * self.height)

    def group(self, name):
        if name not in self.groups:
            self.groups[name] = bpy.data.collections.new(name)
            bpy.context.scene.collection.children.link(self.groups[name])
        return self.groups[name]

    @staticmethod
    def material(name, color, metallic=.32, roughness=.48, emission=None):
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*color, 1)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        for key, value in [("Base Color", (*color, 1)), ("Metallic", metallic), ("Roughness", roughness)]:
            shader.inputs[key].default_value = value
        if emission:
            shader.inputs["Emission Color"].default_value = (*emission, 1)
            shader.inputs["Emission Strength"].default_value = .6
        return mat

    def mesh(self, name, vertices, faces, material, group="01 Hull", bevel=True, smooth=False):
        data = bpy.data.meshes.new(name)
        data.from_pydata([self.xyz(*p) for p in vertices], [], faces)
        data.materials.append(material)
        data.update()
        bm = bmesh.new()
        bm.from_mesh(data)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(data)
        bm.free()
        for face in data.polygons:
            face.use_smooth = smooth
        obj = bpy.data.objects.new(name, data)
        self.group(group).objects.link(obj)
        if bevel:
            mod = obj.modifiers.new("Small structural edge radius", "BEVEL")
            mod.width, mod.segments = self.edge_size, 2
        self.parts.append(obj)
        return obj

    def loft(self, name, stations, material=None, center=0, smooth=False, group="01 Hull"):
        self.cuts.update(s[0] for s in stations)
        vertices = []
        n = 40 if smooth else 10
        for y, w, top, bottom in stations:
            if smooth:
                section = [(math.cos(i * math.tau / n), math.sin(i * math.tau / n)) for i in range(n)]
                vertices += [(center + x * w, y, (top + bottom) / 2 + z * (top - bottom) / 2)
                             for x, z in section]
            else:
                depth = top - bottom
                vertices += [(center + x * w, y, z) for x, z in [
                    (-.58, top), (.58, top), (.86, top - depth * .12), (1, top - depth * .35),
                    (.95, bottom + depth * .25), (.60, bottom), (-.60, bottom),
                    (-.95, bottom + depth * .25), (-1, top - depth * .35), (-.86, top - depth * .12),
                ]]
        faces = [tuple(reversed(range(n))), tuple(range(len(vertices) - n, len(vertices)))]
        for j in range(len(stations) - 1):
            faces += [(j*n+i, j*n+(i+1) % n, (j+1)*n+(i+1) % n, (j+1)*n+i) for i in range(n)]
        obj = self.mesh(name, vertices, faces, material or self.hull, group, bevel=not smooth, smooth=smooth)

        def surface(x, y):
            a, b = next(((a, b) for a, b in pairwise(stations) if a[0] <= y <= b[0]),
                        (stations[0], stations[0]) if y < stations[0][0] else (stations[-1], stations[-1]))
            t = (y - a[0]) / (b[0] - a[0]) if b[0] != a[0] else 0
            w, top, bottom = (a[i] * (1-t) + b[i] * t for i in (1, 2, 3))
            ratio = min(1, abs(x-center) / max(w, .0001))
            if smooth:
                return (top + bottom) / 2 + (top-bottom) / 2 * math.sqrt(max(0, 1-ratio*ratio))
            drop = max(0, ratio - .58) / .42 * .35
            return top - (top-bottom) * drop
        obj.data.calc_loop_triangles()
        projected=[]
        for triangle in obj.data.loop_triangles:
            if obj.data.polygons[triangle.polygon_index].normal.z <= .01:
                continue
            tri=[vertices[i] for i in triangle.vertices]
            if Surface.weights(tri[0][0],tri[0][1],tri):
                projected.append(tri)
        return Surface(projected,surface)

    def plate(self, name, outline, height, thickness=.012, material=None, group="02 Plating", bevel=True):
        # Intersect panels with the hull's own projected top triangles; generic
        # height functions use longitudinal cuts. Never triangulate a whole
        # non-planar armor ngon across several hull chines.
        def clip(poly, limit, above):
            result = []
            for a, b in zip(poly, poly[1:] + poly[:1]):
                inside_a = a[1] >= limit if above else a[1] <= limit
                inside_b = b[1] >= limit if above else b[1] <= limit
                if inside_a:
                    result.append(a)
                if inside_a != inside_b:
                    t = (limit-a[1]) / (b[1]-a[1])
                    result.append((a[0]+t*(b[0]-a[0]), limit))
            return result

        points, point_index, top_faces = [], {}, []
        triangles = tessellate_polygon([[Vector((x, y, 0)) for x, y in outline]])
        low, high = min(y for _, y in outline), max(y for _, y in outline)
        cuts = [low] + sorted(y for y in self.cuts if low < y < high) + [high] if callable(height) else [low, high]
        def add_fragment(fragment):
            indices = []
            for x, y in fragment:
                key = (round(x, 7), round(y, 7))
                if key not in point_index:
                    point_index[key] = len(points)
                    points.append(key)
                if not indices or indices[-1] != point_index[key]:
                    indices.append(point_index[key])
            if len(indices) > 1 and indices[0] == indices[-1]:
                indices.pop()
            for i in range(1, len(indices)-1):
                a, b, c = (points[indices[j]] for j in [0, i, i+1])
                if abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])) > 1e-12:
                    top_faces.append((indices[0], indices[i], indices[i+1]))

        def intersect(poly, tri):
            a,b,c=tri
            sign=1 if (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])>0 else -1
            for a,b in zip(tri,tri[1:]+tri[:1]):
                output=[]
                def distance(p,a=a,b=b):
                    return sign*((b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]))
                for p,q in zip(poly,poly[1:]+poly[:1]):
                    dp,dq=distance(p),distance(q)
                    if dp>=-1e-10:
                        output.append(p)
                    if (dp>=0)!=(dq>=0) and abs(dp-dq)>1e-12:
                        t=dp/(dp-dq)
                        output.append((p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1])))
                poly=output
                if not poly:
                    break
            return poly

        for triangle in triangles:
            poly = [outline[p] if isinstance(p, int) else (p.x, p.y) for p in triangle]
            if isinstance(height,Surface):
                for tri in height.triangles:
                    if any(max(p[i] for p in poly)<min(p[i] for p in tri)-1e-8 or
                           min(p[i] for p in poly)>max(p[i] for p in tri)+1e-8 for i in (0,1)):
                        continue
                    add_fragment(intersect(poly,tri))
            else:
                for start, end in pairwise(cuts):
                    add_fragment(clip(clip(poly, start, True), end, False))
        levels = [height(x, y) if callable(height) else height for x, y in points]
        vertices = [(x, y, z) for (x, y), z in zip(points, levels)]
        vertices += [(x, y, z-thickness) for (x, y), z in zip(points, levels)]
        n = len(points)
        faces = top_faces + [tuple(i+n for i in reversed(face)) for face in top_faces]
        edges = {}
        for face in top_faces:
            for a, b in zip(face, face[1:] + face[:1]):
                key = tuple(sorted((a, b)))
                edges[key] = edges.get(key, 0)+1
        faces += [(a, b, b+n, a+n) for (a, b), count in edges.items() if count == 1]
        return self.mesh(name, vertices, faces, material or self.armor, group, bevel)

    def rect(self, name, x, y, width, length, height, material=None, thickness=.012, group="05 Details"):
        return self.plate(name, [(x-width/2, y-length/2), (x+width/2, y-length/2),
                                 (x+width/2, y+length/2), (x-width/2, y+length/2)],
                          height, thickness, material, group)

    @staticmethod
    def raised(surface, offset=.008):
        if isinstance(surface,Surface):
            return Surface(surface.triangles,surface.fallback,surface.offset+offset)
        return lambda x, y: surface(x, y) + offset

    def paired(self, name, outline, height, material=None, group="02 Plating", thickness=.012):
        for sign, side in [(-1, "Port"), (1, "Starboard")]:
            self.plate(f"{side} {name}", [(sign*x, y) for x, y in outline], height, thickness, material, group)

    def seam(self, name, points, surface=None, radius=.00065, material=None, group="05 Details"):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        data.bevel_depth, data.bevel_resolution = min(self.width, self.length) * radius, 0
        spline = data.splines.new("POLY")
        if surface is not None:
            samples=[]
            for a,b in pairwise(points):
                for i in range(12):
                    t=i/12
                    samples.append((a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))
            points=samples+[points[-1]]
        spline.points.add(len(points)-1)
        for p, co in zip(spline.points, points):
            x, y, z = co if len(co) == 3 else (*co, surface(*co))
            p.co = (*self.xyz(x, y, z), 1)
        obj = bpy.data.objects.new(name, data)
        data.materials.append(material or self.dark)
        self.group(group).objects.link(obj)
        self.parts.append(obj)

    def vent(self, name, x, y, width, length, surface, count=8):
        self.rect(name + " well", x, y, width, length, self.raised(surface, .008), self.dark)
        for i in range(count):
            yy = y - length*.44 + i*length*.88/max(1, count-1)
            self.rect(f"{name} fin {i:02}", x, yy, width*.87, length/(count*3),
                      self.raised(surface, .018), self.vent_mat, .015)

    def service_port(self, name, x, y, radius, surface):
        ry = radius * self.width / self.length
        for label, scale, material, offset in [("rim", 1, self.edge, .018), ("center", .68, self.dark, .022)]:
            self.plate(f"{name} {label}", [(x+math.cos(i*math.tau/16)*radius*scale,
                       y+math.sin(i*math.tau/16)*ry*scale) for i in range(16)],
                       self.raised(surface, offset), .012, material, bevel=False)

    def nozzle(self, name, x, y, z, rx, rz, depth=.065, segments=16):
        section = [(math.cos(i*math.tau/segments), math.sin(i*math.tau/segments)) for i in range(segments)]
        vertices = []
        for yy, scale in [(y-depth, .86), (y-.008, 1.08), (y, 1), (y+.0005, .81), (y-.023, .72)]:
            vertices += [(x+u*rx*scale, yy, z+v*rz*scale) for u, v in section]
        for ring, mat, label in [(0, self.hull, "casing"), (1, self.edge, "collar"),
                                  (2, self.edge, "lip"), (3, self.dark, "inner tunnel")]:
            self.mesh(name + " " + label, vertices[ring*segments:(ring+2)*segments],
                      [(i, (i+1) % segments, (i+1) % segments+segments, i+segments) for i in range(segments)],
                      mat, "04 Engines", bevel=False)
        self.mesh(name + " recessed emitter", [(x+u*rx*.715, y-.024, z+v*rz*.715) for u, v in section],
                  [tuple(range(segments))], self.blue, "04 Engines", bevel=False)

    def canopy(self, name, x, y, width, length, base, roof):
        self.loft(name + " housing", [(y-length*.5, width*.38, base+.03, base-.035),
                  (y-length*.28, width*.5, roof, base-.045), (y+length*.42, width*.44, roof*.95, base-.03),
                  (y+length*.5, width*.35, base+.06, base-.015)], self.edge, center=x, group="03 Cockpit")
        # A distinct slanted front windscreen, with shallow frame bars.
        yy0, yy1 = y-length*.505, y-length*.285
        self.mesh(name + " front glazing", [(x-width*.36, yy0, base+.035), (x+width*.36, yy0, base+.035),
                  (x+width*.45, yy1, roof+.004), (x-width*.45, yy1, roof+.004)],
                  [(0, 1, 2, 3)], self.glass, "03 Cockpit", bevel=False)
        for ratio in [-.35, 0, .35]:
            self.seam(name + f" mullion {ratio}", [(x+width*ratio, yy0-.001, base+.037),
                      (x+width*ratio, yy1-.001, roof+.009)], radius=.0012, material=self.edge, group="03 Cockpit")
        for sign in [-1, 1]:
            self.mesh(name + f" side glazing {sign}", [(x+sign*width*.501, yy1, base+.07),
                      (x+sign*width*.501, yy1, roof-.02), (x+sign*width*.443, y+length*.32, roof*.95-.02),
                      (x+sign*width*.443, y+length*.32, base+.07)], [(0, 1, 2, 3)],
                      self.glass, "03 Cockpit", bevel=False)

    def belly(self, stations, *, fighter=False):
        # Solid closed doors only. These are not gear animations or fitted weapons.
        for sign in [-1, 1]:
            for index, (y, x, z) in enumerate(stations):
                self.rect(f"Retracted landing-gear closure {sign} {index}", sign*x, y, .06, .075, z,
                          self.edge, .014, "06 Underside")
        if fighter:
            self.rect("Closed fighter-bay frame", 0, .16, .18, .20, -.31, self.dark, .015, "06 Underside")
            for sign in [-1, 1]:
                self.rect(f"Closed fighter-bay door {sign}", sign*.043, .16, .081, .187, -.325,
                          self.hull, .012, "06 Underside")


def python(m):
    s = [(-.5,.025,-.12,-.24),(-.46,.07,-.07,-.30),(-.36,.15,.02,-.35),
         (-.25,.24,.13,-.38),(-.14,.30,.23,-.41),(.06,.365,.32,-.48),
         (.16,.50,.28,-.49),(.25,.48,.20,-.43),(.45,.39,.12,-.36),(.465,.38,.10,-.34)]
    top = m.loft("Python | long clipped-wedge pressure hull", s)
    m.paired("forward cheek armor",[(.035,-.475),(.14,-.35),(.205,-.26),(.18,-.17),(.08,-.22)],m.raised(top,.012))
    m.paired("stepped shoulder armor",[(.20,-.28),(.29,-.15),(.285,-.105),(.21,-.06),(.15,-.14)],m.raised(top,.017))
    m.paired("midship armor",[(.10,-.13),(.23,-.08),(.34,.07),(.31,.11),(.15,.17),(.09,.08)],m.raised(top,.011))
    m.paired("clipped stern plane",[(.35,.08),(.485,.16),(.465,.25),(.38,.435),(.27,.425),(.29,.24)],m.raised(top,.016))
    spine=m.loft("Python | raised dorsal spine",[(-.28,.06,.18,.08),(-.18,.075,.34,.12),
           (.02,.065,.46,.25),(.20,.055,.48,.12),(.39,.065,.21,.10),(.46,.05,.18,.09)],m.hull,group="02 Plating")
    for i,y in enumerate([-.14,-.03,.08,.19,.32]):
        m.rect(f"Python dorsal flush service hatch {i}",0,y,.063,.052,m.raised(spine,.008),m.edge)
        m.rect(f"Python dorsal service hatch inset {i}",0,y,.043,.032,m.raised(spine,.014),m.hull)
    m.canopy("Python forward cockpit",0,-.305,.125,.105,.075,.26)
    for sign in [-1,1]:
        m.vent(f"Python aft radiator {sign}",sign*.21,.285,.105,.23,top,12)
        m.vent(f"Python mid radiator {sign}",sign*.26,-.02,.052,.11,top,8)
        m.service_port(f"Python forward maneuvering port {sign}",sign*.19,-.215,.022,top)
        m.service_port(f"Python stern maneuvering port {sign}",sign*.37,.29,.02,top)
        for i,y in enumerate([-.36,-.24,-.10,.08,.22,.35]):
            w = next((a[1] for a,b in pairwise(s) if a[0]<=y<=b[0]),.3)
            m.seam(f"Python armor division {sign} {i}",[(sign*w*.60,y),(sign*w*.84,y+.025)],m.raised(top,.022))
        for y,x in [(-.32,.11),(-.15,.27),(.18,.46)]:
            m.rect(f"Python fixed lamp {sign} {y}",sign*x,y,.008,.022,m.raised(top,.024),m.light,.006)
        m.rect(f"Python closed large dorsal cover {sign}",sign*.16,-.05,.065,.09,m.raised(top,.024),m.edge)
        m.nozzle(f"Python main engine {sign}",sign*.18,.50,-.08,.064,.155)
    m.nozzle("Python central auxiliary",0,.499,-.15,.038,.09,depth=.045)
    m.belly([(-.32,.07,-.30),(.27,.23,-.40)])


def krait(m):
    s = [(-.43,.10,.03,-.18),(-.30,.19,.09,-.25),(-.05,.34,.16,-.28),
         (.16,.50,.16,-.25),(.24,.46,.13,-.25),(.40,.18,.20,-.28)]
    top = m.loft("Krait Mk II | broad triangular lifting body",s)
    m.paired("triangular wing armor",[(.10,-.40),(.18,-.29),(.32,-.06),(.465,.15),
             (.42,.20),(.20,.30),(.18,.16),(.08,-.14)],m.raised(top,.012))
    m.paired("wing trailing edge",[(.22,.22),(.45,.18),(.43,.25),(.235,.38),(.19,.37)],m.raised(top,.016),m.edge)
    m.rect("Krait central dorsal machinery recess",0,.015,.115,.43,m.raised(top,.01),m.dark)
    for sign in [-1,1]:
        m.loft(f"Krait forward spar {sign}",[(-.5,.023,.07,-.12),(-.46,.028,.10,-.15),
               (-.28,.024,.11,-.17),(-.17,.025,.14,-.18)],m.edge,center=sign*.10,group="02 Plating")
        m.loft(f"Krait dorsal engine pod {sign}",[(.01,.055,.38,.08),(.05,.075,.50,-.02),
               (.26,.077,.48,-.22),(.43,.063,.30,-.28),(.469,.046,.18,-.25)],m.hull,center=sign*.12,group="04 Engines")
        m.mesh(f"Krait forward engine intake {sign}",[(sign*.12-.060,.009,.12),(sign*.12+.060,.009,.12),
               (sign*.12+.054,.009,.36),(sign*.12-.054,.009,.36)],[(0,1,2,3)],m.dark,"04 Engines",False)
        for i in range(11):
            x=sign*.12-.05+i*.01
            m.seam(f"Krait intake vane {sign} {i}",[(x,.007,.14),(x,.007,.34)],radius=.0009,material=m.vent_mat)
        m.vent(f"Krait engine pod top cooler {sign}",sign*.12,.20,.10,.16,lambda x,y:.486,10)
        m.nozzle(f"Krait main engine {sign}",sign*.12,.5,-.025,.052,.19)
        m.service_port(f"Krait wing port {sign}",sign*.40,.14,.023,top)
        m.rect(f"Krait closed outer equipment cover {sign}",sign*.33,.03,.057,.067,m.raised(top,.024),m.edge)
        m.seam(f"Krait forward wing brace {sign}",[(sign*.12,-.45,.06),(sign*.265,-.13,.08),
               (sign*.44,.17,.07)],radius=.0028,material=m.edge,group="02 Plating")
        for i in range(5):
            y=-.28+i*.08
            x=.18+i*.045
            m.seam(f"Krait wing panel division {sign} {i}",[(sign*x,y),(sign*(x-.04),y+.09),
                   (sign*(x+.04),y+.13)],m.raised(top,.025))
    m.canopy("Krait underslung forward cockpit",0,-.415,.14,.145,-.45,.10)
    m.nozzle("Krait small central auxiliary",0,.43,-.18,.031,.095,depth=.045)
    m.vent("Krait center spine vents",0,.02,.065,.22,lambda x,y:.20,10)
    m.belly([(-.24,.09,-.25),(.30,.19,-.28)],fighter=True)


def anaconda(m):
    s=[(-.5,.018,-.02,-.17),(-.47,.05,.035,-.24),(-.38,.10,.10,-.30),
       (-.23,.19,.14,-.38),(-.02,.31,.20,-.47),(.13,.48,.20,-.50),
       (.22,.43,.19,-.50),(.32,.32,.24,-.46),(.36,.49,.20,-.44),
       (.43,.50,.16,-.40),(.46,.33,.14,-.34),(.465,.25,.08,-.30)]
    top=m.loft("Anaconda | long deep multi-chine hull",s)
    m.paired("long bow armor",[(.022,-.48),(.08,-.38),(.17,-.23),(.25,-.06),
             (.21,.01),(.12,-.08),(.075,-.25)],m.raised(top,.014))
    m.paired("upper shoulder armor",[(.24,-.08),(.31,-.03),(.46,.13),(.41,.20),
             (.30,.18),(.23,.04)],m.raised(top,.014))
    m.paired("aft side sponson",[(.29,.30),(.48,.365),(.49,.425),(.34,.448),(.28,.40)],m.raised(top,.017))
    m.loft("Anaconda | stepped dorsal superstructure",[(.025,.13,.22,.16),(.10,.19,.33,.15),
           (.20,.18,.40,.19),(.34,.16,.39,.15),(.42,.12,.24,.12)],m.armor,group="02 Plating")
    m.loft("Anaconda | aft command deck",[(.15,.075,.45,.32),(.20,.11,.50,.29),
           (.29,.12,.49,.26),(.36,.085,.39,.22)],m.hull,group="03 Cockpit")
    m.canopy("Anaconda raised aft bridge",0,.18,.17,.085,.34,.50)
    m.plate("Anaconda recessed foredeck channel",[(-.025,-.43),(.025,-.43),(.09,-.13),
            (.10,.04),(-.10,.04),(-.09,-.13)],m.raised(top,.009),.01,m.dark)
    for sign in [-1,1]:
        m.vent(f"Anaconda long side radiator {sign}",sign*.255,.26,.065,.20,top,14)
        m.vent(f"Anaconda aft machinery bank {sign}",sign*.24,.40,.085,.08,top,7)
        m.nozzle(f"Anaconda main engine {sign}",sign*.17,.50,-.09,.073,.165)
        m.nozzle(f"Anaconda auxiliary engine {sign}",sign*.30,.495,-.14,.033,.085,depth=.045)
        m.service_port(f"Anaconda nose service fitting {sign}",sign*.05,-.42,.015,top)
        m.service_port(f"Anaconda aft service fitting {sign}",sign*.40,.39,.025,top)
        for i,y in enumerate([-.34,-.25,-.16,-.07,.04,.12]):
            x=.10+i*.045
            m.seam(f"Anaconda foredeck plating {sign} {i}",[(sign*x,y),(sign*(x-.05),y+.035),
                   (sign*(x+.015),y+.068)],m.raised(top,.022))
        for i in range(6):
            m.rect(f"Anaconda fixed bow lamp {sign} {i}",sign*(.18+i*.011),-.13+i*.024,
                   .007,.012,m.raised(top,.025),m.light,.006)
        m.rect(f"Anaconda closed dorsal large cover {sign}",sign*.15,-.025,.055,.065,m.raised(top,.025),m.edge)
    for y in [-.33,-.22,-.11]:
        m.rect(f"Anaconda flush foredeck service hatch {y}",0,y,.055,.045,m.raised(top,.022),m.hull)
    m.belly([(-.30,.07,-.33),(.12,.22,-.50),(.37,.24,-.39)],fighter=True)


def cutter(m):
    s=[(-.5,.008,-.02,-.12),(-.47,.045,.045,-.18),(-.40,.077,.12,-.23),
       (-.30,.115,.21,-.30),(-.16,.145,.34,-.38),(0,.155,.45,-.50),
       (.13,.13,.40,-.43),(.25,.09,.23,-.30),(.38,.046,.10,-.22),(.472,.006,-.015,-.13)]
    top=m.loft("Imperial Cutter | smooth elongated fuselage",s,smooth=True)
    m.paired("forward curved shell",[(.020,-.455),(.057,-.41),(.082,-.31),(.068,-.24),
             (.023,-.26)],m.raised(top,.008),m.hull)
    m.paired("upper equipment shell",[(.022,-.23),(.09,-.23),(.12,-.12),(.10,.015),
             (.065,.07),(.022,.035)],m.raised(top,.01),m.armor)

    def ribbon(name, control, width, height, sign):
        points=[]
        for i in range(25):
            t=i/24
            points.append(tuple((1-t)**3*control[0][j]+3*(1-t)**2*t*control[1][j]
                                +3*(1-t)*t*t*control[2][j]+t**3*control[3][j] for j in (0,1)))
        left,right=[],[]
        for i,(x,y) in enumerate(points):
            a,b=points[max(0,i-1)],points[min(len(points)-1,i+1)]
            dx,dy=b[0]-a[0],b[1]-a[1]
            norm=math.hypot(dx,dy)
            taper=.65+.35*math.sin(math.pi*i/24)
            nx,ny=-dy/norm*width*taper,dx/norm*width*taper
            left.append((sign*(x+nx),y+ny))
            right.append((sign*(x-nx),y-ny))
        m.plate(name,left+list(reversed(right)),height,.06,m.armor,"02 Curved spars")

    for sign in [-1,1]:
        ribbon(f"Cutter curved forward outrigger {sign}",[(.12,-.07),(.23,.10),(.31,.09),(.46,.135)],
               .020,lambda x,y:.09-abs(x)*.15,sign)
        ribbon(f"Cutter swept aft outrigger {sign}",[(.07,.42),(.23,.20),(.31,.15),(.46,.20)],
               .026,lambda x,y:.04-abs(x)*.14,sign)
        m.loft(f"Cutter outboard nacelle {sign}",[(.025,.012,.06,-.12),(.05,.026,.14,-.15),
               (.12,.04,.15,-.19),(.25,.039,.11,-.17),(.276,.033,.08,-.15)],m.hull,center=sign*.46,
               smooth=True,group="04 Engines")
        m.loft(f"Cutter inboard aft engine fairing {sign}",[(.02,.035,.28,-.22),(.12,.05,.35,-.26),
               (.27,.044,.17,-.25),(.361,.032,.06,-.19)],m.hull,center=sign*.13,smooth=True,group="04 Engines")
        m.nozzle(f"Cutter outboard engine {sign}",sign*.46,.303,-.035,.030,.105,depth=.04,segments=24)
        m.nozzle(f"Cutter inboard main engine {sign}",sign*.13,.389,-.055,.033,.112,segments=24)
        # Curved longitudinal panel divisions follow the fuselage, not a paint stripe.
        for ratio in [.48,.78]:
            pts=[]
            for y,w,*_rest in s[2:-2]:
                x=sign*w*ratio
                pts.append((x,y,top(x,y)+.007))
            m.seam(f"Cutter longitudinal body joint {sign} {ratio}",pts,radius=.00055)
        m.vent(f"Cutter side thermal grille {sign}",sign*.105,-.04,.025,.11,top,12)
        m.service_port(f"Cutter fixed upper port {sign}",sign*.07,-.23,.009,top)
        m.rect(f"Cutter forward marker {sign}",sign*.028,-.44,.006,.014,m.raised(top,.012),m.light,.004)
    m.canopy("Cutter forward canopy",0,-.379,.095,.065,.08,.205)
    m.loft("Cutter dorsal central saddle",[(-.14,.055,.365,.25),(-.06,.075,.48,.31),
           (.035,.06,.50,.30),(.13,.045,.38,.24)],m.hull,smooth=True,group="02 Plating")
    m.nozzle("Cutter tail auxiliary",0,.50,-.07,.015,.045,depth=.035,segments=24)
    m.belly([(-.29,.065,-.29),(.15,.075,-.39)],fighter=True)


def cobra(m):
    s=[(-.50,.15,-.04,-.22),(-.43,.22,.04,-.28),(-.16,.36,.29,-.43),
       (.15,.48,.23,-.49),(.28,.50,.13,-.42),(.44,.50,.02,-.34),(.46,.36,-.02,-.30)]
    top=m.loft("Cobra Mk III | broad shallow clipped-hexagon hull",s)
    m.paired("front cheek armor",[(.045,-.47),(.15,-.47),(.23,-.35),(.29,-.20),
             (.21,-.12),(.08,-.22)],m.raised(top,.012))
    m.paired("outer wing armor",[(.25,-.25),(.35,-.12),(.46,.14),(.48,.25),
             (.44,.32),(.31,.23),(.18,.05)],m.raised(top,.015))
    m.paired("clipped shoulder armor",[(.40,.20),(.485,.23),(.485,.42),(.43,.42),(.36,.30)],m.raised(top,.018),m.hull)
    m.loft("Cobra dorsal spine",[(-.24,.065,.27,.15),(-.12,.08,.39,.21),
           (.07,.07,.37,.18),(.32,.055,.13,.02)],m.hull,group="02 Plating")
    m.canopy("Cobra forward cockpit",0,-.245,.15,.12,.20,.50)
    for sign in [-1,1]:
        m.nozzle(f"Cobra main engine {sign}",sign*.125,.50,-.075,.071,.22,depth=.09)
        m.vent(f"Cobra aft diagonal radiator {sign}",sign*.205,.235,.10,.14,top,9)
        m.vent(f"Cobra shoulder vent {sign}",sign*.33,.025,.047,.08,top,7)
        m.service_port(f"Cobra front service fitting {sign}",sign*.16,-.36,.016,top)
        m.service_port(f"Cobra wingtip fitting {sign}",sign*.46,.22,.014,top)
        m.rect(f"Cobra fixed shoulder lamp {sign}",sign*.35,-.09,.008,.025,m.raised(top,.027),m.light,.007)
        m.rect(f"Cobra closed medium cover {sign}",sign*.25,-.10,.05,.075,m.raised(top,.025),m.edge)
        for i,y in enumerate([-.31,-.13,.04,.20,.34]):
            x=.20+i*.052
            m.seam(f"Cobra angular panel boundary {sign} {i}",[(sign*x,y),(sign*(x-.045),y+.045),
                   (sign*(x+.015),y+.08)],m.raised(top,.026))
    m.rect("Cobra flush central equipment hatch",0,.10,.07,.08,m.raised(top,.02),m.edge)
    m.belly([(-.28,.075,-.34),(.26,.27,-.40)])


BUILDERS={"python":python,"krait_mkii":krait,"anaconda":anaconda,"cutter":cutter,"cobramkiii":cobra}


def finish(m, render):
    spec=m.spec
    folder=HERE.parent/spec["slug"]
    folder.mkdir(parents=True,exist_ok=True)
    scene=bpy.context.scene
    bpy.context.preferences.filepaths.save_version=0
    scene.unit_settings.system="METRIC"
    scene.unit_settings.scale_length=1
    scene["ship_code"],scene["model_status"]=m.code,"reference-prototype"
    scene["release_status"]="Public work in progress; no rights in Frontier's ship designs are granted"
    notes=bpy.data.texts.new("README | BASE-HULL WORK IN PROGRESS")
    notes.write((HERE/"README.md").read_text(encoding="utf-8")+"\n\n"+json.dumps(spec,indent=2))
    scene.world=bpy.data.worlds.new("Neutral review studio")
    scene.world.use_nodes=True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value=(.055,.075,.105,1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value=.5
    size=max(m.width,m.length)
    for name,pos,power in [("Key",(.7,-.9,1.4),28),("Fill",(-1,-.2,.6),16),("Rim",(0,1.1,.9),30)]:
        data=bpy.data.lights.new(name,"AREA")
        data.energy=power*size*size
        data.shape,data.size="DISK",size*.9
        obj=bpy.data.objects.new(name,data)
        m.group("90 Review studio").objects.link(obj)
        obj.location=(pos[0]*size,-pos[1]*size,pos[2]*size)
        obj.rotation_euler=(-obj.location).to_track_quat("-Z","Y").to_euler()
    views={}
    for name,pos in [("front-quarter",(.95,-1.4,1.03)),("rear-quarter",(-.95,1.4,.82)),
                     ("top",(0,0,2)),("side",(2,0,.02))]:
        data=bpy.data.cameras.new(name)
        obj=bpy.data.objects.new(name,data)
        m.group("90 Review studio").objects.link(obj)
        obj.location=(pos[0]*size,-pos[1]*size,pos[2]*size)
        obj.rotation_euler=(-obj.location).to_track_quat("-Z","Y").to_euler()
        data.type,data.ortho_scale="ORTHO",size*(1.55 if name in {"top","side"} else 1.27)
        views[name]=obj
    scene.camera=views["front-quarter"]
    scene.render.engine="CYCLES"
    scene.cycles.samples=16
    scene.render.resolution_x,scene.render.resolution_y=1100,850
    scene.render.resolution_percentage=100
    scene.view_settings.view_transform="AgX"
    for area in bpy.context.screen.areas if bpy.context.screen else []:
        if area.type=="VIEW_3D":
            area.spaces.active.clip_end=2000
            area.spaces.active.region_3d.view_distance=size*1.6
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/(spec["slug"]+".blend")))
    if render:
        output=ROOT/"runtime/fleet-build"/m.code
        output.mkdir(parents=True,exist_ok=True)
        for name,camera in views.items():
            scene.camera=camera
            scene.render.filepath=str(output/(name+".png"))
            bpy.ops.render.render(write_still=True)

    bpy.ops.object.select_all(action="DESELECT")
    for part in m.parts:
        part.select_set(True)
    bpy.context.view_layer.objects.active=m.parts[0]
    bpy.ops.object.duplicate()
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    obj=bpy.context.object
    obj.name=spec["name"]+" | base hull reference prototype"
    obj["ship_code"],obj["model_status"]=m.code,"reference-prototype"
    obj["cosmetics"]="none; neutral base materials only"
    obj["provenance"]="New Blender-authored geometry; visual references only, no imported mesh or automatic tracing"
    obj["dimension_reference_m"]=spec["dimensions_metres"]
    asset=ROOT/"web/assets/ships"/(spec["slug"]+".glb")
    bpy.ops.export_scene.gltf(filepath=str(asset),export_format="GLB",use_selection=True,export_yup=True,
        export_apply=True,export_extras=True,export_animations=False,export_cameras=False,
        export_lights=False,export_materials="EXPORT")
    obj.data.calc_loop_triangles()
    bounds=[obj.matrix_world@Vector(p) for p in obj.bound_box]
    measured=[max(p[i] for p in bounds)-min(p[i] for p in bounds) for i in [0,2,1]]
    result={"code":m.code,"name":spec["name"],"asset":asset.relative_to(ROOT).as_posix(),
            "triangles":len(obj.data.loop_triangles),"editable_parts":len(m.parts),
            "materials":len(obj.data.materials),"reference_dimensions_m":spec["dimensions_metres"],
            "measured_dimensions_m":measured,"asset_bytes":asset.stat().st_size,
            "sha256":hashlib.sha256(asset.read_bytes()).hexdigest(),"status":"reference-prototype",
            "visual_approval":"pending user review","public_distribution_cleared":False}
    (folder/"build-info.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("SHIP_BUILD_RESULT "+json.dumps(result),flush=True)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ships",nargs="+",choices=list(BUILDERS),default=list(BUILDERS))
    parser.add_argument("--render",action="store_true")
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    results=[]
    for code in args.ships:
        model=Model(code)
        BUILDERS[code](model)
        results.append(finish(model,args.render))
    output=ROOT/"runtime/fleet-build"
    output.mkdir(parents=True,exist_ok=True)
    (output/"build-results.json").write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
