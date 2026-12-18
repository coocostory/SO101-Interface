# Space Live on macOS

Space Live is the manual controller for a physical SO-101 follower. Start with the [MuJoCo interface](../README.md#try-it-without-a-robot) if you want to explore the layout before connecting hardware.

## Before connecting

- Use a Mac with macOS 13 or newer, Xcode Command Line Tools, and Python 3.12. Keep a direct view of the arm and access to its physical power cutoff.
- Use an existing LeRobot follower calibration for this arm. The adapter expects six STS3215 motors in the standard SO-101 ID order, with normal drive direction. Verify the calibration and motor configuration with your usual setup tools first.
- Close any other controller using the serial port or wrist camera. The local port lock only coordinates applications using the same lock.
- The adapter checks for position mode and torque already enabled. It does not perform homing, calibration, or torque switching. Stop and check your hardware setup if the initial checks fail.

## Configure this computer

From the project root, activate the virtual environment created in the [quick start](../README.md#try-it-without-a-robot).

```sh
source .venv/bin/activate
python -m pip install -r requirements-live.txt
python camera.py --list
cp -n .env.example .env
```

Edit the three entries in `.env`. Use one plain value per line without quotes. Existing environment variables take precedence.

| Setting | Value |
| --- | --- |
| `SO101_PORT` | Serial device path for this follower, under `/dev/` |
| `SO101_CALIBRATION` | Absolute path to the follower's LeRobot JSON file. The filename stem supplies its robot ID. |
| `SO101_CAMERA_UID` | Exact wrist camera ID from the [camera list](camera.md) |

Keep the file and calibration local. Space Live reads these settings at startup. It does not choose the first available port or camera.

## Launch

Build the optional macOS launcher with `./build-space-live.command`. Open **RUA Space Live.app** from the project root and keep it next to `run.command`. The launcher uses `.venv/bin/python` unless you supply `SO101_PYTHON` in its environment.

Alternatively, start the controller from Terminal and open the session URL it prints. This command connects to the hardware. Use one launch method at a time.

```sh
./run.command live-space --manual
```

For an additional iPhone view, see the [camera guide](camera.md#add-an-iphone-view). The local server listens on `127.0.0.1:8116` and accepts one control client. Keep the session URL private.

## Operate

Start in preview. Check the wrist view, compare the 3D pose to the physical arm, and clear the motion area. Choose the low preset before trying a short movement with ample clearance. The controls are labeled in Chinese.

| Function | Default binding |
| --- | --- |
| Enable / stop manual control | Shift + Enter |
| Stop control | Esc |
| Forward / back, left / right, up / down | W / S, A / D, E / Q |
| Fine up / down | R / F |
| Wrist pitch up / down | I / K |
| Decrease / increase wrist roll | J / L |
| Open / close jaws | Z / X |
| Low / normal / high preset | 1 / 2 / 3 |
| Rotate / expand wrist view | C / V |
| Rotate / expand second view | N / M |
| Reset model view | H |
| Edit keys | B |

Tap for a step or hold to continue. A tap in the high preset requests a 20 mm translation or a 20 percentage point change in jaw opening. The height and wrist trims use separate increments. Requested travel depends on pose, motor calibration, and available joint travel. Wrist rotation can move the fingertips along an arc.

The live tool reference is fixed to the stationary finger. Its location differs from the practice scene's grasp site. The moving jaw changes the midpoint between the fingers. Neither display measures clearance to an object.

## Stop behavior

Releasing a held direction ends the stream of new targets. A short tap requests one step that can continue after release. **Esc** cancels control and remains available if you rebind the stop button. Loss of focus or stale camera feedback can also interrupt control. Check the arm and camera before re-enabling it.

**Stopping commands leaves motor torque enabled.** A motor may still move toward the last target. The software stop cannot replace a physical power cutoff. Space Live does not plan collision-free paths or detect people and obstacles.

## Local data

Key bindings are stored in `.local/space-live-keys.json`. The session log under `data/verification/` contains joint feedback, command events, and timing. Keep session data, camera identifiers, and calibration files out of commits and issue reports.
