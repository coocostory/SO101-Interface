"""SO-101 follower I/O. Importing this module does not open any device."""
from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading

import mujoco
import numpy as np

NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll")
JOINTS = (*NAMES, "gripper")
MODEL = Path(__file__).resolve().parent / "models" / "so101" / "so101.xml"
# Tool reference used by the live controller, relative to the fixed jaw.
# The practice scene uses a different site near the center of its grasp.
TOOL = np.array([[-1., 0.,  0., -.0079],
                 [ 0., 1.,  0., -.000218121],
                 [ 0., 0., -1., -.0981274],
                 [ 0., 0.,  0., 1.]])


def validate_calibration(cal):
    if not isinstance(cal, dict) or set(cal) != set(JOINTS):
        raise ValueError("Expected a LeRobot calibration for all six SO-101 motors")
    for index, name in enumerate(JOINTS, start=1):
        motor = cal[name]
        fields = ("id", "drive_mode", "homing_offset", "range_min", "range_max")
        if (not isinstance(motor, dict) or any(type(motor.get(k)) is not int for k in fields)
                or motor["id"] != index or motor["drive_mode"] != 0
                or not 0 <= motor["range_min"] < motor["range_max"] <= 4095):
            raise ValueError(f"Unsupported motor ID, direction or calibration for {name}")


@lru_cache(maxsize=1)
def reference_model():
    model = mujoco.MjModel.from_xml_path(str(MODEL))
    if model.nq != 6 or tuple(model.joint(i).name for i in range(6)) != JOINTS:
        raise ValueError("Unexpected SO-101 model joint order")
    return model


class Kinematics:
    """Forward kinematics in metres from LeRobot normalized motor positions."""

    def __init__(self, calibration):
        validate_calibration(calibration)
        self.cal = deepcopy(calibration)
        self.scale = np.array([(self.cal[j]["range_max"] - self.cal[j]["range_min"])
                               * math.tau / (4095 * 200) for j in NAMES])
        self.model = reference_model()
        self._thread = threading.local()

    def fk(self, normalized):
        # The render loop and motion worker must not share mutable MuJoCo data.
        if not hasattr(self._thread, "data"):
            self._thread.data = mujoco.MjData(self.model)
        data = self._thread.data
        data.qpos[:5] = np.asarray(normalized) * self.scale
        mujoco.mj_kinematics(self.model, data)
        jaw = data.body("gripper")
        pose = np.eye(4)
        pose[:3, :3] = jaw.xmat.reshape(3, 3)
        pose[:3, 3] = jaw.xpos
        return pose @ TOOL


@contextmanager
def port_lock(port):
    """Cooperative lock for other local controller instances."""
    import fcntl
    identifier = hashlib.sha256(os.fsencode(os.path.realpath(port))).hexdigest()[:24]
    lockfile = Path(tempfile.gettempdir()) / f"robot-visual-control-{identifier}.lock"
    with lockfile.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("The follower port is busy") from exc
        yield


def follower(port, calibration):
    from lerobot.robots.so_follower.config_so_follower import SOFollowerRobotConfig
    from lerobot.robots.so_follower.so_follower import SOFollower
    return SOFollower(SOFollowerRobotConfig(
        port=port, id=calibration.stem, calibration_dir=calibration.parent,
        use_degrees=False, disable_torque_on_disconnect=False,
    ))


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


class Arm:
    names = NAMES

    def __init__(self, calibration, *, port=None, path=None):
        self.port, self.path = port, path
        self.ik = Kinematics(calibration)
        self.profile = {"limits": {j: (0. if j == "gripper" else -100., 100.) for j in JOINTS}}
        self.control = {"hz": 25, "max_speed": 8.}
        self._bus = None

    @classmethod
    def from_environment(cls):
        port = os.environ.get("SO101_PORT", "").strip()
        raw = os.environ.get("SO101_CALIBRATION", "").strip()
        if not port.startswith("/dev/") or not raw:
            raise ValueError("Set SO101_PORT and SO101_CALIBRATION before using hardware")
        path = Path(raw).expanduser().resolve(strict=True)
        if path.suffix != ".json" or not path.is_file():
            raise ValueError("Select an existing LeRobot calibration JSON file")
        return cls(json.loads(path.read_text()), port=port, path=path)

    @contextmanager
    def connect(self):
        if not self.port or not self.path or self._bus is not None:
            raise RuntimeError("Missing hardware configuration or already connected")
        with port_lock(self.port):
            robot = follower(self.port, self.path)
            if json.loads(self.path.read_text()) != self.ik.cal:
                raise ValueError("Calibration changed during startup")
            # Connect to the bus directly. Never run interactive calibration,
            # configure the motors, or change torque when opening or closing.
            robot.bus.connect()
            try:
                if not robot.is_calibrated:
                    raise ValueError("The motor calibration differs from the selected file")
                self._bus = robot.bus
                yield self
            finally:
                self._bus = None
                robot.bus.disconnect(disable_torque=False)

    def read(self):
        if self._bus is None:
            raise RuntimeError("Follower not connected")
        return {name: self._bus.sync_read(reg) for name, reg in (
            ("position", "Present_Position"), ("goal", "Goal_Position"),
            ("torque", "Torque_Enable"), ("mode", "Operating_Mode"))}

    def xyz(self, position):
        return (self.ik.fk([position[j] for j in NAMES])[:3, 3] * 1000).tolist()

    def ready(self, state):
        for field in ("position", "goal", "torque", "mode"):
            values = state.get(field)
            if not isinstance(values, dict) or values.keys() != set(JOINTS):
                raise ValueError("Incomplete motor feedback")
            for joint, value in values.items():
                if not number(value):
                    raise ValueError("Invalid motor feedback")
                if field in ("position", "goal"):
                    lo, hi = self.profile["limits"][joint]
                    if not lo <= value <= hi:
                        raise ValueError(f"{joint} outside calibrated range")
        if any(value != 0 for value in state["mode"].values()):
            raise ValueError("The follower must be in position mode")
        if any(value != 1 for value in state["torque"].values()):
            raise ValueError("Motor torque is off. This interface will not enable it.")

    def _feedback(self):
        state = self.read()
        self.ready(state)
        # LeRobot clips values to the calibrated endpoints when normalizing.
        # Distinguish a genuine endpoint from an out-of-range encoder value.
        for field, register in (("position", "Present_Position"), ("goal", "Goal_Position")):
            if any(value in self.profile["limits"][j] for j, value in state[field].items()):
                raw = self._bus.sync_read(register, normalize=False)
                for j in JOINTS:
                    cal = self.ik.cal[j]
                    if not cal["range_min"] <= raw[j] <= cal["range_max"]:
                        raise ValueError(f"{j} 编码器读数超出校准范围")
        return state

    def _check_health(self):
        readings = {}
        for register, valid in (
            ("Status", lambda v: v == 0),
            ("Present_Load", lambda v: abs(v) < 700),
            ("Present_Temperature", lambda v: 0 <= v < 60),
        ):
            values = self._bus.sync_read(register, normalize=False)
            if values.keys() != set(JOINTS):
                raise ValueError(f"{register} 电机反馈不完整")
            for joint, value in values.items():
                if not number(value) or not valid(value):
                    raise ValueError(f"{joint} 电机异常，{register} = {value}，已停止发送")
            readings[register] = values
        return readings
