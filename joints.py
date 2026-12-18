"""Display units and calibrated joint travel for SO-101 feedback."""
import math

LABELS = {"shoulder_pan": "J1 底座", "shoulder_lift": "J2 肩部",
          "elbow_flex": "J3 肘部", "wrist_flex": "J4 腕部俯仰",
          "wrist_roll": "J5 腕部旋转", "gripper": "J6 夹爪"}


def bounds(arm, joint):
    """Normalized servo limits, public-unit scale and display unit."""
    lo, hi = arm.profile["limits"][joint]
    if joint == "gripper":
        return max(0., lo), min(100., hi), 1., "%"
    idx = arm.names.index(joint)
    return max(-100., lo), min(100., hi), math.degrees(arm.ik.scale[idx]), "°"


def telemetry(arm, state):
    if not arm or not state or not state.get("goal") or not hasattr(arm, "ik"):
        return None
    result = {}
    for name in (*arm.names, "gripper"):
        lo, hi, scale, unit = bounds(arm, name)
        result[name] = dict(min=lo*scale, max=hi*scale, unit=unit,
                            value=state["position"][name]*scale,
                            goal=state["goal"][name]*scale)
    return result
