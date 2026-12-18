# RUA Space simulator

Practice picking up a 34 mm cube and placing it in a teal ring. MuJoCo simulates the SO-101, object contacts and both camera views. This service runs on the local computer and has no serial or webcam connections.

## Start

Run these commands from the repository root in a Python 3.12 virtual environment.

```sh
python -m pip install -r requirements.txt
python -m ruasim.space_service
```

The app opens at [http://127.0.0.1:8103/space](http://127.0.0.1:8103/space). Use `--no-browser` to suppress the browser or `--port 0` to select a free loopback port. Use the printed URL exactly. Press Ctrl+C in the terminal to shut down the service.

MuJoCo needs an OpenGL context for camera rendering, even with `--no-browser`. The interactive model uses WebGL in the browser. The app starts in English. Select **中 / EN** to switch languages. The browser remembers language and speed for that origin.

## Move the arm

Watch the wrist view to align the fingers and the third-person view to estimate clearance. Drag the 3D model to orbit and scroll to zoom. Rotating a view leaves the control axes fixed to the robot base.

| Input | Action |
| --- | --- |
| W / S | Forward (+X) / back (−X) |
| A / D | Left (+Y) / right (−Y) |
| E / Q | Up (+Z) / down (−Z) |
| Pitch / Roll | Change the tool orientation |
| Open / Close | Move the gripper to its open or closed target |
| Esc / Stop | Cancel a move or demo |
| Reset | Return the arm and cube to the starting pose |

A tap finishes one step. Hold a direction to continue moving and release to stop. A new direction replaces the previous one. The controller stops held motion if the input or video feed goes stale. One browser window controls the scene at a time.

| Speed | Translation per tap | Held translation | Rotation per tap | Held rotation |
| --- | ---: | ---: | ---: | ---: |
| Normal | 5 mm | 75 mm/s | 5° | 55°/s |
| Fast | 10 mm | 150 mm/s | 10° | 110°/s |

These are requested speeds. Joint rates, reach, contacts and rendering performance can limit the observed motion. Near a joint limit the solver may relax pitch or roll to keep the requested translation.

## Try a pick and place

Choose **Reset** and **Fast**. Wait for each movement to finish before tapping again.

1. Tap **Down** five times, then **Close**. Wait for the fingers to settle.
2. Tap **Up** five times and **Left** seventeen times.
3. Tap **Down** five times, **Open**, then **Up** five times.

The success indicator requires an open gripper and a settled cube in contact with the mat, with its center inside the 48 mm target radius for 0.25 seconds. **Run demo** resets the scene and performs a scripted transfer with the same motion solver. The cube moves through simulated contact and friction. The demo uses known positions and does no visual object detection.

## Model and frames

[The SO-101 model](../models/so101/README.md) provides the kinematic chain. The displayed tool position comes from the world position of MuJoCo's `gripperframe` site. The site's local position in the gripper body is (0.012, −0.000218, −0.098127) m. Its +X axis points down at the starting pose. The site stays fixed to the gripper body as the moving jaw closes.

Both rendered views are RGB, 960 × 540. MuJoCo cameras look down local −Z with +Y up. The wrist camera retains its mount position and uses a (w, x, y, z) quaternion of (0.91901794, −0.38295707, −0.08585013, 0.03714387) with a 76° vertical field of view. The external camera looks from (−0.255, −0.69, 0.54) m toward (0.129, 0, 0.085) m with a 26° vertical field of view.

The simulated pads, jaw force, camera settings and tool frame are specific to this scene. A successful transfer here does not establish the calibration, reach or grip of a physical arm.

## Test

The Python checks exercise physics, input handling and the demo without starting a web service or rendering camera frames.

```sh
python -m unittest discover -s ruasim -t . -v
```

The optional browser test launches a separate simulator on a free loopback port and closes it when the test ends. It uses the project's `.venv` if present, or `python` on the current path. Set `PYTHON` to select a different interpreter.

```sh
npm install
npx playwright install chromium
SPACE_DEMO=1 node --test tests/space-ui.cjs
```

Omit `SPACE_DEMO=1` to skip the scripted transfer. To test an existing simulator, set `SPACE_URL` to its full loopback URL ending in `/space`. The test checks the simulator identity before it resets and moves the scene. Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to select an existing Chromium executable.
