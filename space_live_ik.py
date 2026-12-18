"""Local SO-101 translations in millimetres, bounded by calibrated travel."""

import numpy as np

import joints


class AtLimit(ValueError):
    """This direction is unavailable. Keep the session available for reversal."""


class JogPath:
    """Integrate a continuous tool velocity from the existing servo targets."""

    def __init__(self, arm, state, vector, speed, rate):
        self.arm = arm
        self.grip = np.isscalar(vector)
        self.names = ('gripper',) if self.grip else arm.names
        self.lo, self.hi = np.array([joints.bounds(arm, j)[:2] for j in self.names]).T
        self.command = np.array([state['goal'][j] for j in self.names], dtype=float)
        self.velocity = np.zeros_like(self.command)
        self.rate = rate
        self.axis = np.asarray(vector, dtype=float)
        self.speed = speed
        self.basis = np.eye(len(self.names))

    def _jacobian(self, pos):
        # Both position and orientation derivatives come from the same local
        # calibration/FK as the single-step planner. No iterative waypoint IK.
        fk = self.arm.ik.fk
        start = fk(pos)[:3, :]
        diff = np.array([(fk(pos + h * .001)[:3, :] - start) / .001
                         for h in self.basis])
        return diff[:, :, 3].T * 1000, diff[:, :, :3].reshape(len(pos), 9).T

    def advance(self, state, dt):
        # Keep sub-encoder increments across cycles. Restarting at the rounded
        # goal on every tick stalls slow axes and biases direction changes.
        low = self.lo - self.command
        high = self.hi - self.command
        if self.grip:
            desired = self.axis * self.rate
        else:
            pos = np.array([state['position'][j] for j in self.names])
            low = np.maximum(low, self.lo - pos)
            high = np.minimum(high, self.hi - pos)
            linear, rotation = self._jacobian(pos)
            lateral = linear - np.outer(self.axis, self.axis @ linear)
            jac = np.vstack((linear, 3 * lateral, 12 * rotation, .16 * self.basis))
            task = np.zeros(jac.shape[0])
            task[:3] = self.axis * self.speed
            desired = _bounded_step(jac, task, low / dt, high / dt)
            # Scale the entire vector so the fastest joint limits feed speed
            # without changing the direction of the end effector.
            desired *= self.rate / max(self.rate, np.max(np.abs(desired)))

        # Smooth startup and changes of IK velocity, never coast after release.
        weight = 1 - np.exp(-dt / .050)
        self.velocity += weight * (desired - self.velocity)
        delta = np.clip(self.velocity * dt, low, high)
        if self.grip:
            if not delta[0]:
                raise AtLimit('夹爪已到校准行程端点，可直接反向调节')
        else:
            movement = linear @ delta
            along = self.axis @ movement
            if along <= np.linalg.norm(movement - along * self.axis):
                raise AtLimit('当前姿态无法沿该方向移动，请反向或换一个方向')
        self.velocity = delta / dt
        self.command = np.clip(self.command + delta, self.lo, self.hi)
        return {j: float(x) for j, x in zip(self.names, self.command)}


def _bounded_step(jac, error, low, high):
    """Clamp saturated axes and redistribute the remaining task to free ones."""
    step = np.zeros_like(low)
    free = np.ones(len(low), dtype=bool)
    for _ in range(len(low)):
        remaining = error - jac[:, ~free] @ step[~free]
        step[free] = np.linalg.lstsq(jac[:, free], remaining, rcond=None)[0]
        clipped = np.clip(step, low, high)
        excess = abs(step - clipped)
        i = excess.argmax()
        if not excess[i]:
            break
        step[i] = clipped[i]
        free[i] = False
    return step


def translate(arm, state, vector, distance):
    names = arm.names
    pos = np.array([state['position'][j] for j in names], dtype=float)
    goal = np.array([state['goal'][j] for j in names], dtype=float)
    lo, hi = np.array([joints.bounds(arm, j)[:2] for j in names]).T
    # Plan from encoder feedback and apply the same increment to the previous
    # target. This preserves static support on a loaded elbow. Both endpoints
    # must fit the calibration, regardless of the size of the tracking gap.
    low = lo - np.minimum(pos, goal)
    high = hi - np.maximum(pos, goal)
    axis = np.asarray(vector, dtype=float)
    start = arm.ik.fk(pos)
    origin = start[:3, 3] * 1000

    def residual(delta):
        end = arm.ik.fk(pos + delta)
        offset = end[:3, 3] * 1000 - origin
        # Orientation and joint motion are soft costs. Penalize lateral drift
        # more than a short step when the full translation isn't reachable.
        lateral = offset - (offset @ axis) * axis
        rotation = (end[:3, :3] - start[:3, :3]).ravel()
        return np.concatenate((offset - distance * axis, 3 * lateral,
                               12 * rotation, .16 * delta))

    delta = np.zeros_like(pos)
    basis = np.eye(len(names)) * .001
    r = residual(delta)
    for _ in range(10):
        jac = np.column_stack([(residual(delta + h) - r) / .001 for h in basis])
        step = _bounded_step(jac, -r, low - delta, high - delta)
        if np.linalg.norm(step) < 1e-5:
            break
        # Backtrack near singularities where a linear approximation can fail.
        for scale in (1., .5, .25, .125, .0625):
            trial = np.clip(delta + scale * step, low, high)
            update = residual(trial)
            if update @ update < r @ r:
                delta, r = trial, update
                break
        else:
            break

    # Encoder feedback sits on a discrete grid. Round relative to the existing
    # register before checking direction, as tiny axes may disappear entirely.
    travel = [arm.ik.cal[j]['range_max'] - arm.ik.cal[j]['range_min'] for j in names]
    ticks = 200 / np.array(travel)
    delta = np.clip(np.rint(delta / ticks) * ticks, low, high)
    offset = arm.ik.fk(pos + delta)[:3, 3] * 1000 - origin
    along = offset @ axis
    if along <= np.linalg.norm(offset - along * axis):
        raise AtLimit('当前姿态无法沿该方向移动，请反向或换一个方向')
    # LeRobot truncates the raw value. Compensate for floating-point roundoff
    # at exact tick boundaries without crossing either calibrated endpoint.
    command = np.clip(goal + delta + 1e-9, lo, hi)
    return {j: float(command[i]) for i, j in enumerate(names) if delta[i] != 0}
