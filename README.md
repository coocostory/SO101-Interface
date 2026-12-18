# SO-101 Operator Interface

RUA Space is a keyboard and mouse interface for the SO-101 robot arm. It brings the wrist camera, a second view, and a 3D model into one window. Use the direction pad to move the gripper relative to the base, then adjust wrist pitch, roll, and jaw opening as you approach an object.

![SO-101 interface in MuJoCo with a wrist camera, a third-person view, a 3D pose viewer and movement controls](docs/images/simulator.png)

*The MuJoCo practice scene. Both camera views are simulated.*

## Try it without a robot

Start with Python 3.12, a browser with WebGL, and a desktop session that supports OpenGL. The commands below are for macOS or Linux.

```sh
git clone https://github.com/coocostory/SO101-Interface.git
cd SO101-Interface
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m ruasim.space_service
```

Open [the local simulator](http://127.0.0.1:8103/space) if the browser does not open automatically. The simulator uses a virtual arm and cameras. It runs independently of the physical controller.

Try lowering the gripper toward the orange cube. Use the wrist view to line up the fingers and the side view to judge height. Drag the 3D model to inspect the pose from another angle. **Reset** returns the simulated scene to its starting position.

## Controls

Tap a direction for a single step or hold it for continuous movement. Release to stop sending new targets. The direction keys follow the base coordinate frame even when you rotate a camera view.

| Action | Default keys |
| --- | --- |
| Forward / back | W / S |
| Left / right | A / D |
| Raise / lower | E / Q |
| Stop | Esc |

The simulator also has on-screen controls for the wrist and gripper. **Run demo** plays a scripted sequence in MuJoCo. See the [simulator guide](docs/simulator.md) for scene details and testing.

## Connect a physical SO-101

**RUA Space Live** is the macOS interface for a calibrated SO-101 follower and a USB wrist camera. It opens in preview mode. The live panel adds fine height adjustments, three speed presets, and editable shortcuts. An iPhone can provide a second view through Continuity Camera.

| | MuJoCo practice | Space Live |
| --- | --- | --- |
| Views | Virtual wrist and third-person cameras | Wrist camera and optional second camera |
| Controls | Direction pad, wrist, gripper, reset and demo | Direction pad, height trim, wrist, gripper and key bindings |
| Interface language | English or Chinese | Chinese |
| Setup | [Simulation](docs/simulator.md) | [Physical arm](docs/hardware.md) · [Camera](docs/camera.md) |

Read the [hardware setup and stop behavior](docs/hardware.md) before enabling control. The live controller checks calibrated joint travel. It does not detect collisions with the table, objects, or the arm itself. The displayed tool position is a model estimate.

<details>
<summary>Space Live controls and key bindings</summary>

These previews use synthetic joint data. Press **B** to edit a binding. Opening the editor stops live control. After closing it, check the camera view before enabling control again.

![Space Live pose and movement controls with synthetic joint readings](docs/images/live-controls.png)

![Key binding editor for motion, wrist, gripper, speed, cameras and session controls](docs/images/key-bindings.png)

</details>

## Development

The browser interface lives in [space/](space/), the 3D viewer in [axis/](axis/), and the MuJoCo scene in [ruasim/](ruasim/). The live entry point is [space_live.py](space_live.py). See [development notes](docs/development.md) for offline tests and model conversion.

The SO-101 model comes from [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/370c43965323c0944b433b202aac5058b5f907a9/robotstudio_so101). The viewer uses Three.js and icons from Tabler. See [third-party notices](THIRD_PARTY.md) for source and license details.
