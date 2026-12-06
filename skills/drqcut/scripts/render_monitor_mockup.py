"""Render a neutral studio monitor and its four screen corners using Blender.

Run in a fresh background process:
blender --background --factory-startup --python-exit-code 1 --python render_monitor_mockup.py -- OUTPUT_DIR

The PNG uses straight RGBA. Paint moving content into the JSON quad (TL, TR, BR,
BL in full-resolution image coordinates). Scale and animate the two together.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def surface(name, color, metal, roughness):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Metallic"].default_value = metal
    shader.inputs["Roughness"].default_value = roughness
    return material


def solid(name, location, size, bevel, material, lean=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.rotation_euler.x = math.radians(lean)
    obj.data.materials.append(material)
    edge = obj.modifiers.new("Machined edges", "BEVEL")
    edge.width = bevel
    edge.segments = 7
    normals = obj.modifiers.new("Panel normals", "WEIGHTED_NORMAL")
    normals.keep_sharp = True
    return obj


def softbox(location, target, power, width, height):
    bpy.ops.object.light_add(type="AREA", location=location)
    obj = bpy.context.object
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
    obj.data.energy = power
    obj.data.shape = "RECTANGLE"
    obj.data.size = width
    obj.data.size_y = height


def render(out):
    out.mkdir(parents=True, exist_ok=True)
    # The command runs in an empty, independent scene. Other scenes are untouched.
    scene = bpy.data.scenes.new("Monitor product plate")
    bpy.context.window.scene = scene
    alloy = surface("Satin aluminium", (0.42, 0.46, 0.50), 0.83, 0.26)
    back = surface("Graphite shell", (0.055, 0.062, 0.075), 0.60, 0.30)
    glass = surface("Black glass", (0.010, 0.013, 0.015), 0.30, 0.18)
    rubber = surface("Foot pad", (0.018, 0.020, 0.022), 0.05, 0.67)
    led = surface("Status indicator", (0.63, 0.70, 0.66), 0.12, 0.36)
    solid("Base pad", (0, 0.08, 0.054), (2.26, 1.12, 0.075), .030, rubber)
    solid("Weighted foot", (0, .06, .118), (2.36, 1.20, .120), .053, alloy)
    solid("Foot inset", (0, .12, .201), (.85, .66, .072), .033, back)
    solid("Tilt column", (0, .15, .83), (.72, .32, 1.45), .077, alloy, -9)
    solid("Tilt hinge", (0, .09, 1.48), (1.08, .53, .45), .12, back)
    solid("Rear casing", (0, .055, 2.78), (6.44, .24, 3.77), .102, back)
    solid("Aluminium lip", (0, -.067, 2.78), (6.43, .11, 3.76), .048, alloy)
    solid("Front glass surround", (0, -.124, 2.79), (6.376, .036, 3.69), .016, glass)
    solid("Chin inlay", (0, -.147, .985), (6.31, .015, .071), .006, back)
    solid("Indicator", (2.90, -.158, .987), (.067, .008, .010), .002, led)
    # A real 16:9 aperture. The inset is the compositing surface.
    width, height, center_z, plane_y = 6.24, 3.51, 2.838, -.147
    corners = [(x, plane_y, center_z + z) for x, z in [
        (-width/2, height/2), (width/2, height/2),
        (width/2, -height/2), (-width/2, -height/2)]]
    softbox((-3.9, -4.5, 7.5), (0, 0, 2.4), 680, 4.5, 4.0)
    softbox((4.3, -2.5, 5.8), (0, 0, 2.4), 440, 2.5, 5.0)
    softbox((-.8, 2.8, 5.9), (0, 0, 2.0), 720, 4.0, 2.0)
    softbox((0, -3.0, 1.1), (0, 0, .4), 65, 3.0, .6)
    bpy.ops.object.camera_add(location=(.71, -14.0, 5.15))
    camera = bpy.context.object
    camera.rotation_euler = (Vector((0, 0, 2.35)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 6.82
    scene.camera = camera
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (.24, .24, .24)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    scene.render.film_transparent = True
    scene.render.resolution_x, scene.render.resolution_y = 1640, 1260
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.filepath = str(out / "monitor.png")
    bpy.context.view_layer.update()
    w, h = scene.render.resolution_x, scene.render.resolution_y
    quad = []
    for point in corners:
        uv = world_to_camera_view(scene, camera, Vector(point))
        quad.append([round(uv.x*w, 3), round((1-uv.y)*h, 3)])
    bpy.ops.render.render(write_still=True, scene=scene.name)
    (out / "screen.json").write_text(json.dumps(
        {"size": [w, h], "screen_aspect": [16, 9], "corners_tl_tr_br_bl": quad},
        indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    render(parser.parse_args(sys.argv[sys.argv.index("--") + 1:]).output.resolve())
