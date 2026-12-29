"""Author a work-in-progress base Corvette; no imported ship geometry.

Run with Blender 5.3:
  blender --background --python build_corvette.py [-- --render]

All vertices below are authored here. Reference pictures are NOT imported,
traced programmatically, packed into the .blend, or used as textures.
Modeling coordinates are metres: X=starboard, longitudinal=astern, Z=up.
Blender uses +Y forward; glTF exports the bow toward -Z, matching Ship Monitor.
"""
from __future__ import annotations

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
ASSET = ROOT / "web" / "assets" / "ships" / "federal-corvette.glb"
LENGTH, WIDTH, HEIGHT = 167.8, 87.2, 28.3
STATIONS = [
    (-83.9, 4.7, 1.3, -.8), (-80.5, 8.5, 2.6, -2.1),
    (-49, 14.5, 3.8, -3.4), (-34, 16.4, 4.4, -3.8),
    (-10, 20.8, 5.3, -4.7), (14, 25.2, 5.9, -5.6),
    (38, 29, 4.8, -6.8), (65, 24, 3.1, -6.5),
    (79.4, 18.4, 1.1, -4.6), (83.9, 5, .3, -3),
]
COLLECTIONS = {}
MESHES = []


def location(x, longitudinal, height):
    return (x, -longitudinal, height)


def collection(name):
    if name not in COLLECTIONS:
        result = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(result)
        COLLECTIONS[name] = result
    return COLLECTIONS[name]


def material(name, color, *, metallic=.3, roughness=.5, emission=None):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*color, 1)
    result.use_nodes = True
    shader = result.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    if emission:
        shader.inputs["Emission Color"].default_value = (*emission, 1)
        shader.inputs["Emission Strength"].default_value = 1
    return result


def mesh(name, vertices, faces, surface, group="01 Hull", bevel=0):
    data = bpy.data.meshes.new(name)
    data.from_pydata([location(*v) for v in vertices], [], faces)
    data.materials.append(surface)
    data.update()
    # Outward normals matter for an opaque glTF mesh viewed from below, too.
    bm = bmesh.new()
    bm.from_mesh(data)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(data)
    bm.free()
    obj = bpy.data.objects.new(name, data)
    collection(group).objects.link(obj)
    if bevel:
        modifier = obj.modifiers.new("Small manufactured edge", "BEVEL")
        modifier.width = bevel
        modifier.segments = 2
        modifier.affect = "EDGES"
    MESHES.append(obj)
    return obj


def plate(name, outline, height, thickness, surface, group="02 Armor", bevel=.08):
    # Tessellate in plan view, then split at hull slope changes. A single large
    # non-planar n-gon cuts through the foredeck and causes intersecting panels.
    def clip(poly, limit, above):
        result = []
        for a, b in zip(poly, poly[1:]+poly[:1]):
            inside_a = a[1] >= limit if above else a[1] <= limit
            inside_b = b[1] >= limit if above else b[1] <= limit
            if inside_a:
                result.append(a)
            if inside_a != inside_b:
                t = (limit-a[1])/(b[1]-a[1])
                result.append((a[0]+t*(b[0]-a[0]), limit))
        return result

    points, point_index, top_faces = [], {}, []
    triangles = tessellate_polygon([[Vector((x,z,0)) for x,z in outline]])
    low, high = min(z for _,z in outline), max(z for _,z in outline)
    cuts = [low]+sorted({s[0] for s in STATIONS if low<s[0]<high} | ({40} if low<40<high else set()))+[high]
    if not callable(height):
        cuts = [low, high]
    for triangle in triangles:
        poly = [outline[p] if isinstance(p,int) else (p.x,p.y) for p in triangle]
        for start, end in pairwise(cuts):
            fragment = clip(clip(poly,start,True),end,False)
            indices = []
            for x,z in fragment:
                key = (round(x,5),round(z,5))
                if key not in point_index:
                    point_index[key] = len(points)
                    points.append(key)
                if not indices or indices[-1] != point_index[key]:
                    indices.append(point_index[key])
            if len(indices)>1 and indices[0]==indices[-1]:
                indices.pop()
            for i in range(1,len(indices)-1):
                a,b,c = (points[indices[j]] for j in [0,i,i+1])
                area = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
                if abs(area)>1e-7:
                    top_faces.append((indices[0],indices[i],indices[i+1]))
    levels = [height(x,z) if callable(height) else height for x,z in points]
    vertices = [(x,z,h) for (x,z),h in zip(points,levels)]
    vertices += [(x,z,h-thickness) for (x,z),h in zip(points,levels)]
    n = len(points)
    faces = top_faces+[tuple(i+n for i in reversed(face)) for face in top_faces]
    edges = {}
    for face in top_faces:
        for a,b in zip(face,face[1:]+face[:1]):
            key = tuple(sorted((a,b)))
            edges[key] = edges.get(key,0)+1
    faces += [(a,b,b+n,a+n) for (a,b),count in edges.items() if count==1]
    return mesh(name, vertices, faces, surface, group, bevel)


def rect(name, x, z, width, length, height, thickness, surface, group="06 Panel detail", bevel=.06):
    return plate(name, [(x-width/2, z-length/2), (x+width/2, z-length/2),
                        (x+width/2, z+length/2), (x-width/2, z+length/2)],
                 height, thickness, surface, group, bevel)


def pair(name, outline, height, thickness, surface, group="02 Armor", bevel=.08):
    for sign, side in [(-1, "Port"), (1, "Starboard")]:
        plate(f"{side} {name}", [(sign*x, z) for x, z in outline], height,
              thickness, surface, group, bevel)


def loft(name, stations, surface, group="01 Hull", bevel=.08):
    vertices = []
    for z, w, top, bottom in stations:
        vertices += [(x, z, y) for x, y in [
            (-w*.58, top), (w*.58, top), (w*.88, top-.7), (w, top-1.6),
            (w*.85, bottom+.65), (w*.3, bottom), (-w*.3, bottom),
            (-w*.85, bottom+.65), (-w, top-1.6), (-w*.88, top-.7),
        ]]
    n = 10
    faces = [tuple(reversed(range(n))), tuple(range(len(vertices)-n, len(vertices)))]
    for j in range(len(stations)-1):
        for i in range(n):
            a, b = j*n+i, j*n+(i+1) % n
            faces.append((a, b, b+n, a+n))
    return mesh(name, vertices, faces, surface, group, bevel)


def hull_top(_x, longitudinal):
    for a, b in pairwise(STATIONS):
        if a[0] <= longitudinal <= b[0]:
            t = (longitudinal-a[0])/(b[0]-a[0])
            return a[2]*(1-t)+b[2]*t
    return STATIONS[0 if longitudinal < 0 else -1][2]


def raised(offset):
    return lambda x, z: hull_top(x, z)+offset


def wing_top(x, longitudinal):
    return 5.9-(abs(x)-20)*.16-max(0, longitudinal-40)*.018


def seam(name, points, surface, radius=.055, group="06 Panel detail"):
    # Real, shallow geometry rather than a copied texture or screen-space line.
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = "3D"
    data.bevel_depth = radius
    data.bevel_resolution = 0
    spline = data.splines.new("POLY")
    spline.points.add(len(points)-1)
    for p, co in zip(spline.points, points):
        p.co = (*location(*co), 1)
    obj = bpy.data.objects.new(name, data)
    data.materials.append(surface)
    collection(group).objects.link(obj)
    MESHES.append(obj)


def disk(name, x, z, height, radius, surface, group="06 Panel detail"):
    n = 16
    points = [(x+math.cos(i*math.tau/n)*radius, z+math.sin(i*math.tau/n)*radius) for i in range(n)]
    return plate(name, points, height, .10, surface, group, .025)


def engine(name, x, surface, dark, light):
    # Two large octagonal stern nozzles, not the old three circular engines.
    section = [(-.65, 1), (.65, 1), (1, .62), (1, -.62),
               (.65, -1), (-.65, -1), (-1, -.62), (-1, .62)]
    verts = []
    for z, w, h in [(55, 5.6, 3.8), (68, 6.8, 5.0), (82.8, 6.1, 4.5)]:
        verts += [(x+u*w, z, -1.2+v*h) for u, v in section]
    faces = [tuple(reversed(range(8)))]
    for ring in range(2):
        faces += [(ring*8+i, ring*8+(i+1) % 8, (ring+1)*8+(i+1) % 8, (ring+1)*8+i) for i in range(8)]
    mesh(name+" casing", verts, faces, surface, "05 Engines", .12)
    rim = [(x+u*6.1, 82.8, -1.2+v*4.5) for u, v in section]
    rim += [(x+u*5.05, 83.15, -1.2+v*3.55) for u, v in section]
    rim += [(x+u*4.7, 79.6, -1.2+v*3.2) for u, v in section]
    faces = [(i, (i+1) % 8, (i+1) % 8+8, i+8) for i in range(8)]
    faces += [(i+8, (i+1) % 8+8, (i+1) % 8+16, i+16) for i in range(8)]
    mesh(name+" nozzle lip and tunnel", rim, faces, dark, "05 Engines", .055)
    mesh(name+" recessed emitter", [(x+u*4.68, 79.65, -1.2+v*3.18) for u, v in section],
         [tuple(range(8))], light, "05 Engines")
    for i in [-1, 0, 1]:
        rect(name+f" cooling rib {i}", x+i*2.3, 69, .28, 16, 3.8, .4, dark, "05 Engines")


def camera(name, position, target=(0, 0, 0), *, ortho=None):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    collection("90 Review cameras and lights").objects.link(obj)
    obj.location = location(*position)
    obj.rotation_euler = (Vector(location(*target))-obj.location).to_track_quat("-Z", "Y").to_euler()
    data.lens = 54
    if ortho:
        data.type = "ORTHO"
        data.ortho_scale = ortho
    return obj


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1
    scene["status"] = "Public work-in-progress reference prototype, not an extracted or exact game mesh"
    hull = material("Hull | neutral gunmetal", (.105, .126, .15))
    armor = material("Armor | unpainted graphite", (.22, .245, .27), roughness=.46)
    edge = material("Edge | machined alloy", (.33, .355, .38), metallic=.5)
    dark = material("Recess | charcoal", (.018, .025, .033), metallic=.15, roughness=.65)
    glass = material("Bridge | dark glazing", (.012, .037, .052), metallic=.45, roughness=.2,
                     emission=(.012, .04, .055))
    white = material("Fixed navigation lights", (.62, .77, .86), metallic=0, emission=(.45, .65, .8))
    amber = material("Fixed heat vents", (.25, .11, .035), metallic=.1, emission=(.6, .2, .035))
    blue = material("Recessed engine emitter", (.06, .23, .39), metallic=0, emission=(.1, .45, .8))

    loft("Continuous faceted pressure hull", STATIONS, hull)
    # Separate bow armor leaves a recessed longitudinal dorsal channel.
    pair("bow end cap", [(1.0,-83.5),(4.6,-83.5),(8.1,-80.2),(8.9,-74.5),
                          (2.4,-74.5),(2.4,-79.4)], raised(.28), .55, armor)
    pair("long foredeck armor", [(2.8,-74),(9,-74),(14.2,-48.8),(13.1,-45),
                                  (16.8,-39),(15.4,-30.5),(9,-29.5),(7.6,-33.8),
                                  (8.6,-37),(6.4,-40.8),(6.1,-61),(2.8,-64)],
         raised(.45), .65, armor)
    pair("forward cheek", [(12.9,-47),(17.9,-44.5),(16.8,-37.7),
                            (11.6,-36.9),(10.9,-40.6)], raised(.85), .8, edge)
    pair("midship armor", [(9.3,-28.8),(15.9,-29.7),(20,-9.5),(24.6,12.9),
                            (20.4,19.3),(12.5,16.1),(9.1,5.4)], raised(.4), .65, armor)
    # A dark trench, staggered hatches and paired raised rails replace a solid spine.
    plate("Foredeck service channel", [(-2.4,-73),(2.4,-73),(6.6,-39),(7.4,-27),
                                       (6.3,10),(-6.3,10),(-7.4,-27),(-6.6,-39)],
          raised(.12), .22, dark)
    for z in [-63,-50,-20,-9,3]:
        width = 3.2 if z < -35 else 6.2
        rect(f"Dorsal closed service hatch {z}", 0, z, width, 6.4, raised(.23), .22, hull)
        rect(f"Dorsal hatch inset {z}", 0, z+.7, width*.72, 3.8, raised(.27), .12, dark)
    for sign in [-1, 1]:
        for i in range(13):
            z = -58+i*4.25
            x = sign*(6.3+(z+58)*.026)
            rect(f"Foredeck rail rib {sign} {i}", x, z, .19, 1.15, raised(.6), .22, edge, bevel=.025)
        for z, x in [(-72,7.7),(-39,13.4),(-17,17.5)]:
            disk(f"Fixed service recess {sign} {z}", sign*x, z, hull_top(x,z)+.62, 1.15, dark)
            disk(f"Service recess hub {sign} {z}", sign*x, z, hull_top(x,z)+.7, .61, edge)
        for z in [-75,-59,-32,-10]:
            x = sign*(3.7 if z < -40 else 8.8)
            rect(f"Foredeck marker {sign} {z}", x, z, .18, 2.0, raised(.67), .08, white,
                 "07 Fixed lights", .015)
        # Structural midship radiator banks underneath raised shoulder armor.
        for i in range(9):
            z = -7+i*1.55
            x = sign*(19.2+(z+7)*.18)
            rect(f"Side radiator {sign} {i}", x, z, 2.6, .42, raised(-.15), .4,
                 dark if i % 3 else amber, bevel=.025)
        for i in range(6):
            z = -23+i*4.8
            x = sign*(14+(z+23)*.17)
            seam(f"Midship panel joint {sign} {i}",
                 [(x-sign*3,z,hull_top(x,z)+.49),(x,z+1.2,hull_top(x,z+1.2)+.49)], dark)

    wing = [(25.2,17),(39,35),(43.6,36.8),(43.6,45.4),(38.4,47.8),
            (33.1,83.9),(22,80.8),(19.8,61.6),(22,52),(18.6,44),(21.7,31)]
    pair("swept stern plane", wing, wing_top, 2.5, hull, "04 Aft planes", 0)
    pair("stern armor field", [(27.1,23),(38.6,37.5),(37.1,45.8),(34.7,52),
                               (31.9,81.9),(24.2,79.5),(22.4,62),(25.1,52),(22.5,42)],
         lambda x,z: wing_top(x,z)+.27, .4, armor, "04 Aft planes")
    for sign in [-1, 1]:
        for i in range(11):
            z = 44+i*3.15
            outer = 36.6-(z-44)*.13
            inner = 25.4-(z-44)*.045
            seam(f"Stern armor division {sign} {i}",
                 [(sign*inner,z,wing_top(inner,z)+.3),(sign*outer,z,wing_top(outer,z)+.3)], dark, .085)
        for i in range(4):
            z = 58+i*1.5
            x = sign*28.7
            rect(f"Stern heat outlet {sign} {i}", x,z,3.9,.43,
                 lambda x,z: wing_top(x,z)+.38,.18,amber,"07 Fixed lights",.025)
        # The slim transverse stern lip is fixed hull structure, not a ship kit.
        seam(f"Stern plane edge {sign}", [(sign*22,81.2,wing_top(22,81.2)),
             (sign*32.7,83.6,wing_top(32.7,83.6))], edge, .24, "04 Aft planes")
        disk(f"Stern fixed service port {sign}",sign*32.2,46,wing_top(32.2,46)+.35,1.0,dark)
        engine("Port main engine" if sign < 0 else "Starboard main engine", sign*16.8, hull,dark,blue)

    # Tiered aft bridge: its proportions and location distinguish the Corvette.
    loft("Bridge lower terrace", [(6,3.8,6.8,5.4),(18,7.8,10,5),
         (31,14,15.4,4.5),(48,13.2,12.9,4),(59,9.7,7.2,3.5)], armor,"03 Bridge",.16)
    loft("Bridge upper housing", [(25,5.4,18.2,13.9),(30,9.2,21.0,13.6),
         (40,10.5,21.5,13.1),(48,9.1,17.2,11.6)], hull,"03 Bridge",.14)
    plate("Bridge roof armor", [(-5.1,28.3),(5.1,28.3),(9.4,34.5),(9.5,39.2),
                                 (7.6,43),(-7.6,43),(-9.5,39.2),(-9.4,34.5)],
          21.48,.35,armor,"03 Bridge",.06)
    mesh("Forward angular bridge glazing", [(-4.0,24.91,16.3),(4,24.91,16.3),
         (4,24.91,17.75),(-4,24.91,17.75)],[(0,1,2,3)],glass,"03 Bridge")
    for sign in [-1,1]:
        mesh(f"Bridge flank glazing {sign}",[(sign*5.7,25.8,16.4),(sign*9.5,31,17.8),
             (sign*9.5,31,19.6),(sign*5.7,25.8,18)],[(0,1,2,3)],glass,"03 Bridge")
        for z in [27,28.6,30.2]:
            x=sign*(5.7+(z-25.8)*.73)
            seam(f"Bridge mullion {sign} {z}",[(x,z,16.8+(z-26)*.27),
                 (x,z,18.3+(z-26)*.27)],edge,.10,"03 Bridge")
        for i in range(5):
            rect(f"Bridge rear stair {sign} {i}",sign*10.0,44+i*1.5,
                 3.0,.6,16.5-i*1.0,.6,hull,"03 Bridge")
        rect(f"Closed huge hardpoint recess {sign}",sign*6.0,65.5,5.7,19.5,5.0,1.0,dark)
        rect(f"Closed huge hardpoint cover {sign}",sign*6.0,65.5,4.7,17.8,5.12,.32,hull)
        seam(f"Huge bay door seam {sign}",[(sign*6,57,5.16),(sign*6,74,5.16)],dark,.075)
    # Flush belly closures only: no deployed gear, weapons, fighter or cosmetics.
    rect("Closed fighter bay surround",0,14,16,24,-5.6,.4,dark,"08 Underside")
    rect("Closed fighter bay doors",0,14,14.5,22,-5.75,.45,hull,"08 Underside")
    seam("Fighter bay central joint",[(0,3,-6.23),(0,25,-6.23)],dark,.10,"08 Underside")
    for sign in [-1,1]:
        for z in [-48,-12,39]:
            x=sign*(5 if z<0 else 12)
            rect(f"Retracted gear hatch {sign} {z}",x,z,4,7,
                 -3.1 if z<-30 else -5.1,.3,armor,"08 Underside")

    notes = bpy.data.texts.new("ABOUT THIS WORK IN PROGRESS")
    notes.write((HERE/"README.md").read_text(encoding="utf-8"))
    scene.world = bpy.data.worlds.new("Review studio")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value=(.075,.09,.12,1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value=.5
    for name,pos,power,size in [("Key",(70,-90,160),200000,140),
                                ("Fill",(-100,-20,70),140000,110),
                                ("Rim",(0,120,110),230000,100)]:
        data=bpy.data.lights.new(name,"AREA")
        data.energy=power
        data.shape="DISK"
        data.size=size
        obj=bpy.data.objects.new(name,data)
        collection("90 Review cameras and lights").objects.link(obj)
        obj.location=location(*pos)
        obj.rotation_euler=(-obj.location).to_track_quat("-Z","Y").to_euler()
    views = {
        "front-quarter":camera("Front quarter",(145,-210,160),(0,0,1)),
        "rear-quarter":camera("Rear quarter",(-145,210,125),(0,0,1)),
        "top":camera("Top orthographic",(0,0,240),ortho=270),
        "side":camera("Side orthographic",(240,0,0),ortho=190),
    }
    scene.camera=views["front-quarter"]
    scene.render.engine="CYCLES"
    scene.cycles.samples=24
    scene.render.resolution_x=1400
    scene.render.resolution_y=1000
    scene.render.resolution_percentage=100
    scene.view_settings.view_transform="AgX"
    # Useful initial solid/material viewport for opening the editable source.
    for area in bpy.context.screen.areas if bpy.context.screen else []:
        if area.type=="VIEW_3D":
            area.spaces.active.clip_end=2000
            area.spaces.active.region_3d.view_distance=225
    bpy.ops.wm.save_as_mainfile(filepath=str(HERE/"federal-corvette.blend"))

    if "--render" in sys.argv:
        output=ROOT/"runtime"/"corvette-build"
        output.mkdir(parents=True,exist_ok=True)
        for name in ["front-quarter","rear-quarter","top","side"]:
            scene.camera=views[name]
            scene.render.filepath=str(output/f"{name}.png")
            bpy.ops.render.render(write_still=True)

    # The .blend retains editable separate parts. Runtime duplicates are merged
    # into one mesh with material primitives, avoiding hundreds of draw calls.
    bpy.ops.object.select_all(action="DESELECT")
    for obj in MESHES:
        obj.select_set(True)
    bpy.context.view_layer.objects.active=MESHES[0]
    bpy.ops.object.duplicate()
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    export=bpy.context.object
    export.name="Federal Corvette | base hull reference prototype"
    export["model_status"]="reference-prototype"
    export["cosmetics"]="none; neutral materials only"
    export["source"]="Blender-authored from public visual references; no game extraction"
    export["dimension_reference_m"]=[WIDTH,HEIGHT,LENGTH]
    ASSET.parent.mkdir(parents=True,exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=str(ASSET),export_format="GLB",use_selection=True,
        export_yup=True,export_apply=True,export_extras=True,export_animations=False,
        export_cameras=False,export_lights=False,export_materials="EXPORT")
    export.data.calc_loop_triangles()
    result={"asset":str(ASSET.relative_to(ROOT)),"triangles":len(export.data.loop_triangles),
            "editable_parts":len(MESHES),"materials":len(export.data.materials),
            "reference_dimensions_m":[WIDTH,HEIGHT,LENGTH],"status":"reference-prototype"}
    (HERE/"build-info.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
