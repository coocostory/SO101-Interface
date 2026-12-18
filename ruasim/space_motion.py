"""Cartesian jogs for RUA Space. All geometry is in the MuJoCo base frame."""
import math

import mujoco
import numpy as np

# Maximum simulated arm joint rates in radians per second.
SPEED = np.array([2.0, 1.8, 2.0, 2.2, 2.5])

# X away from the base, Y to its left and Z upwards. Pitch zero points down.
# Roll cancels pan, so the fingers keep their alignment on a horizontal transfer.
ROLL_ZERO = math.pi/2 - .04868
DIRECTIONS = {
    "forward": (0, 1), "back": (0, -1), "left": (1, 1), "right": (1, -1),
    "up": (2, 1), "down": (2, -1), "pitchUp": (3, 1), "pitchDown": (3, -1),
    "rollLeft": (4, 1), "rollRight": (4, -1), "open": (5, 1), "close": (5, -1),
}
STEPS = (5, 10)
HOLD_DELAY = .19
TIMEOUT = .33


def pose(data):
    q = data.qpos
    return np.array([*data.site("gripperframe").xpos, math.pi/2-sum(q[1:4]), q[4]-q[0]+ROLL_ZERO])


class JogIK:
    """A 5 DoF differential IK. At a stop, re-solve for the free joints.

    Only translations may give up pitch/roll to preserve the requested line.
    Never reinterpret an unreachable axis as a different direction of travel.
    """
    def __init__(self, model):
        self.model = model
        self.work = mujoco.MjData(model)
        self.site = model.site("gripperframe").id
        self.jac = np.zeros((3, model.nv))
        self.lo, self.hi = model.jnt_range[:5].T
        self.rot = np.array([[0., -1., -1., -1., 0.], [-1., 0., 0., 0., 1.]])
        self.damping = .003 * np.eye(5)

    def move(self, q, axis, distance, dt):
        m, d = self.model, self.work
        d.qpos[:5] = q[:5]
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        mujoco.mj_jacSite(m, d, self.jac, None, self.site)
        before = pose(d)
        j = np.vstack((self.jac[:, :5], self.rot))
        delta = np.zeros(5)
        delta[axis] = distance
        for relax in (("none", "pitch", "both") if axis < 3 else ("none",)):
            a, b = j.copy(), delta.copy()
            a[3:] *= .06
            b[3:] *= .06
            if relax != "none":
                # Near an extended elbow, sacrifice pitch before losing travel.
                # Damping favours a small joint update over an ill-conditioned
                # exact pitch solution. Keep the roll constraint if feasible.
                a[3] *= .005
                if relax == "both":
                    a[4] *= .005
                a = np.vstack((a, self.damping if relax == "pitch" else self.damping * .1))
                b = np.r_[b, np.zeros(5)]
            free = np.ones(5, dtype=bool)
            dq = np.zeros(5)
            for _ in range(5):
                jf = a[:, free]
                if not jf.size:
                    break
                dq[free] = np.linalg.lstsq(jf, b-a[:, ~free]@dq[~free], rcond=1e-5)[0]
                exceeded = q[:5] + dq - np.clip(q[:5] + dq, self.lo, self.hi)
                i = np.argmax(np.abs(exceeded)*free)
                if not free[i] or abs(exceeded[i]) < 1.e-10:
                    break
                dq[i] -= exceeded[i]
                free[i] = False
            fraction = 1/max(1., np.max(abs(dq)/(dt*SPEED)))
            if axis < 3 and relax == "none" and fraction < .2:
                continue
            if fraction < .01:
                continue
            dq *= fraction
            d.qpos[:5] = np.clip(q[:5]+dq, self.lo, self.hi)
            mujoco.mj_kinematics(m, d)
            change = pose(d)-before
            along = change[axis]
            if along*distance <= 0 or abs(along) < .5*abs(fraction*distance):
                continue
            error = change[:3]-delta[:3]*fraction
            if np.linalg.norm(error) > max(.000004, .04*abs(fraction*distance)):
                continue
            if axis >= 3 and abs(change[7-axis]) > .001:
                continue
            q[:5] = d.qpos[:5]
            return abs(along)
        return 0.


class Motion:
    """One press at a time. A tap finishes its step, a hold ends on release."""
    def __init__(self, model, data, opened, closed):
        self.model, self.data = model, data
        self.solver = JogIK(model)
        self.q = data.qpos[:6].copy()
        self.opened, self.closed = opened, closed
        self.active = None
        self.held = False
        self.notice = ""
        self.h = model.opt.timestep
        self.kp = model.actuator_gainprm[:6, 0]
        self.lo, self.hi = model.actuator_ctrlrange[:6].T
        arm_root = model.body_rootid[model.body("gripper").id]
        self.arm_geom = model.body_rootid[model.geom_bodyid] == arm_root
        self.blocked = 0.

    def press(self, key, step):
        if not isinstance(key, str) or key not in DIRECTIONS or type(step) is not int or step not in STEPS:
            raise ValueError("Invalid direction or speed")
        if self.active:
            self.stop()
        self.active, self.held = key, True
        self.axis, self.sign = DIRECTIONS[key]
        self.age = self.silent = self.rate = 0.
        self.notice = ""
        if self.axis < 3:
            self.remaining = step / 1000
            self.speed = {5: .075, 10: .150}[step]
        elif self.axis < 5:
            self.remaining, self.speed = math.radians(step), math.radians(11*step)
        else:
            self.goal = self.opened if key == "open" else self.closed
            self.remaining, self.speed = abs(self.goal-self.q[5]), 1.65
        self.initial_speed = self.remaining/HOLD_DELAY

    def renew(self):
        if self.held:
            self.silent = 0.

    def segment(self, key, metres, step=5):
        """Use the same jog solver for a finite, preset simulation move."""
        self.press(key, step)
        if self.axis < 3:
            self.remaining = metres
        self.held = False

    def release(self):
        if not self.held:
            return
        self.held = False
        if self.age >= HOLD_DELAY or self.remaining <= 1.e-7:
            self.stop()

    def stop(self, notice=""):
        self.active, self.held, self.notice = None, False, notice

    def _increment(self):
        self.age += self.h
        self.silent += self.h
        if self.held and self.silent > TIMEOUT:
            self.stop("Stopped · Lost input")
            return
        continuous = self.held and self.age >= HOLD_DELAY and self.axis < 5
        speed = self.speed
        if self.held and self.axis < 5:
            # Ease into a continuous jog without a pause after the first step.
            ramp = min(1., max(0., (self.age-HOLD_DELAY)/.08))
            speed = self.initial_speed*(1-ramp)+self.speed*ramp
        if self.axis < 5:
            accel = self.speed/.028
            if not continuous:
                speed = min(speed, math.sqrt(2*accel*self.remaining))
            self.rate = min(speed, self.rate+accel*self.h)
            speed = self.rate
        amount = self.h*speed
        if not continuous:
            amount = min(amount, self.remaining)
        if amount > 1.e-7:
            if self.axis == 5:
                self.q[5] += math.copysign(amount, self.goal-self.q[5])
            else:
                amount = self.solver.move(self.q, self.axis, self.sign*amount, self.h)
                if not amount:
                    self.stop("Reach limit · Move in the opposite direction")
                    return
            self.remaining = max(0., self.remaining - amount)
        if self.remaining <= 1.e-7 and not self.held:
            self.stop()

    def tick(self):
        m, d = self.model, self.data
        if self.active:
            self._increment()
        # Gravity compensation plus position servos. Free bodies are never
        # commanded, constrained to the tool, or assigned positions at runtime.
        ctrl = self.q + d.qfrc_bias[:6]/self.kp
        d.ctrl[:6] = np.clip(ctrl, self.lo, self.hi)
        mujoco.mj_step(m, d)
        # Do not wind up a target behind a solid surface. Gripping a block
        # intentionally leaves a jaw error, so only watch the five arm axes.
        if (d.ncon and np.max(abs(self.q[:5]-d.qpos[:5])) > .022
                and np.any(self.arm_geom[d.contact.geom])):
            self.blocked += self.h
        else:
            self.blocked = 0.
        if self.blocked >= .012:
            self.q[:5] = np.clip(d.qpos[:5], self.solver.lo, self.solver.hi)
            self.blocked = 0.
            self.stop("Contact blocked motion · Reverse direction")

    def advance(self, steps):
        for _ in range(steps):
            self.tick()
        mujoco.mj_forward(self.model, self.data)
