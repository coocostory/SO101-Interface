"""RUA Space practice bench. All dimensions in metres, all joints in radians."""
from itertools import product
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

WIDTH, HEIGHT = 960, 540
MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "so101"

OPEN, CLOSE = .65, 0.
HALF = .017
CUBE = np.array([.220, -.085, HALF])
GOAL = np.array([.220, .085, HALF])
GOAL_RADIUS = .048
# gripperframe is 50 mm above the pickup pose. Its X points down, Z to -Y.
HOME = np.array([.38171932, .02023250, .06537570, 1.48518812, -1.14039700, OPEN])


def _vector(values):
    return " ".join(map(str, values))


def _pads(root):
    """Fit two rubber pads to the real finger links, retaining the original hinge."""
    world = root.find("worldbody")
    fixed = world.find(".//body[@name='gripper']")
    moving = fixed.find("body[@name='moving_jaw_so101_v1']")
    # The original small ridges at the fingertips would otherwise contact the
    # same surface twice. Keep the collision meshes for the rest of each finger.
    for link, ridges in ((fixed, {"fixed_jaw_box3", "fixed_jaw_box4", "fixed_jaw_box5"}),
                         (moving, {"moving_jaw_box2", "moving_jaw_box3"})):
        for geom in link.findall("geom"):
            name = geom.get("name", "")
            if "_sph_tip" in name or name in ridges:
                link.remove(geom)
    pad = dict(type="box", size=".0035 .007 .010", rgba=".08 .11 .14 1",
               priority="2", condim="4", friction="1.35 .004 .0002",
               solref=".005 1", solimp=".96 .995 .0005", mass="0")
    ET.SubElement(fixed, "geom", name="fixed_pad", pos="-.0104 -.000218 -.0935", **pad)
    # Express the opposing pad in the moving finger's local frame. Its flat
    # face is parallel to the fixed face at the nominal 34 mm opening.
    angle = .325
    cs, sn = math.cos(angle), math.sin(angle)
    x, z = .0306 - .0202, -.0935 + .0234
    local = [cs*x + sn*z, -sn*x + cs*z, .019018]
    ET.SubElement(moving, "geom", name="moving_pad", pos=_vector(local),
                  quat=_vector([math.cos(angle/2), 0, 0, -math.sin(angle/2)]),
                  **(pad | {"size": ".0035 .010 .007"}))
    # Limit the jaw servo independently so a closed command on a block cannot
    # apply the full arm motor torque. The jaw still moves solely via mj_step.
    motor = root.find("actuator/position[@name='gripper']")
    motor.attrib.update(kp="7", kv=".25", forcerange="-.30 .30")
    moving.find("joint").attrib.update(armature=".003", frictionloss=".012", damping=".04")


def _mat(model):
    tex = model.texture("mat")
    pixels = tex.data.reshape(2048, 2048, 3)
    pixels[:] = (37, 48, 61)
    # Two pixels per mm. The centre of the worktop is (0.2, 0, 0).
    mat = pixels[544:1504, 384:1664]
    mat[:] = (18, 27, 37)
    mat[6:-6, 6:-6] = (111, 130, 146)
    mat[8:-8, 8:-8] = (48, 64, 81)
    grid = mat[40:-40, 40:-40]
    grid[::40] = (63, 82, 100)
    grid[:, ::40] = (63, 82, 100)
    grid[40::200, :] = (77, 96, 113)
    grid[:, ::200] = (77, 96, 113)
    for side in (mat, mat[::-1], mat.transpose(1, 0, 2), mat.transpose(1, 0, 2)[::-1]):
        side[31:40, 40:-39:20] = (146, 167, 181)
        side[22:40, 40:-39:100] = (209, 219, 225)
    u, v = np.rint([1024 + 2000*(GOAL[0]-.2), 1024 - 2000*GOAL[1]]).astype(int)
    area = pixels[v-120:v+120, u-120:u+120]
    y, x = np.ogrid[-120:120, -120:120]
    r = np.hypot(x+.5, y+.5)
    radius = GOAL_RADIUS*2000
    area[r < radius] = (18, 103, 104)
    area[abs(r-radius) < 4] = (70, 234, 204)
    area[abs(r-radius+12) < 1.5] = (56, 173, 164)
    area[(np.minimum(abs(x+.5), abs(y+.5)) < 3) &
         ((r < 16) | (abs(r-radius) < 15))] = (175, 255, 226)


def _block(world, asset):
    # A narrow chamfer and a printed circular fiducial make the cube's top
    # readable in the wrist view. A single box supplies the mass and contact.
    color = "1 .39 .06 1"
    cube = ET.SubElement(world, "body", name="cube", pos=_vector(CUBE))
    ET.SubElement(cube, "freejoint", name="cube_free")
    ET.SubElement(cube, "geom", type="box", name="cube", size=_vector([HALF]*3),
                  group="3", mass=".025", solref=".006 1", friction=".7 .003 .0001")
    vertices = []
    for corner in product([-1, 1], repeat=3):
        for axis in range(3):
            vertices.extend(s * (HALF if i == axis else HALF-.0016) for i, s in enumerate(corner))
    ET.SubElement(asset, "mesh", name="chamfer", vertex=_vector(vertices))
    visual = dict(contype="0", conaffinity="0", mass="0")
    ET.SubElement(cube, "geom", name="orange", type="mesh", mesh="chamfer", rgba=color, **visual)
    for i, (radius, ink) in enumerate(((.0065, "1 .92 .72 1"), (.0045, color), (.0012, "1 .92 .72 1"))):
        ET.SubElement(cube, "geom", type="cylinder", pos=f"0 0 {HALF+i*.00008}",
                      size=f"{radius} .00005", rgba=ink, **visual)


def make_model():
    root = ET.parse(MODEL_DIR / "so101.xml").getroot()
    root.find("compiler").set("meshdir", str(MODEL_DIR / "assets"))
    root.find("option").attrib.update(timestep=".002", iterations="40", impratio="30")
    ET.SubElement(root, "statistic", center=".15 0 .13", extent=".8")
    visual = root.find("visual")
    ET.SubElement(visual, "global", offwidth=str(WIDTH), offheight=str(HEIGHT))
    ET.SubElement(visual, "map", znear=".004", zfar="4")
    ET.SubElement(visual, "headlight", ambient=".40 .42 .45", diffuse=".15 .15 .15",
                  specular=".12 .12 .12")
    world = root.find("worldbody")
    # Aim the existing wrist sensor between the finger pads, with room to
    # see both faces of the block at contact as well as the approach.
    world.find(".//camera[@name='wrist_cam']").attrib.update(
        quat=".91901794 -.38295707 -.08585013 .03714387", fovy="76")
    eye = np.array([-.255, -.69, .54])
    direction = np.array([.129, 0, .085]) - eye
    right = np.cross(direction, [0, 0, 1])
    up = np.cross(right, direction)
    ET.SubElement(world, "camera", name="third", pos=_vector(eye),
                  xyaxes=_vector([*right, *up]), fovy="26")
    ET.SubElement(world, "light", pos="-.55 .55 1.2", dir=".68 -.55 -1",
                  directional="true", diffuse=".37 .35 .31", specular=".16 .16 .16")
    ET.SubElement(world, "light", pos=".38 -.55 1.4", dir="-.4 .5 -1",
                  directional="true", diffuse=".28 .29 .34", castshadow="false")
    asset = root.find("asset")
    ET.SubElement(asset, "texture", name="mat", type="2d", builtin="flat",
                  width="2048", height="2048")
    ET.SubElement(asset, "material", name="mat", texture="mat", texuniform="true",
                  texrepeat="1.953125 1.953125", specular=".02")
    ET.SubElement(world, "geom", type="plane", name="desk", size=".475 .475 .05",
                  pos=".2 0 0", material="mat", friction=".65 .002 .0001", solref=".006 1")
    ET.SubElement(world, "geom", type="plane", size="0 0 .05", pos=".2 0 -.001",
                  rgba=".14 .18 .23 1", contype="0", conaffinity="0")
    _pads(root)
    _block(world, asset)
    model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    _mat(model)
    return model


def initial(model):
    data = mujoco.MjData(model)
    data.ctrl[:] = data.qpos[:6] = HOME
    mujoco.mj_forward(model, data)
    return data


def success(data):
    """The free block is resting on the mat inside the goal and no longer held."""
    p = data.body("cube").xpos
    if (data.qpos[5] < .45 or abs(p[2] - GOAL[2]) > .001 or
            np.linalg.norm(p[:2] - GOAL[:2]) > GOAL_RADIUS or
            np.linalg.norm(data.qvel[6:9]) > .005 or np.linalg.norm(data.qvel[9:12]) > .1):
        return False
    cube = data.model.geom("cube").id
    desk = data.model.geom("desk").id
    # The stationary finger may still lightly brush the side after release.
    return any(cube in c.geom and desk in c.geom for c in data.contact)
