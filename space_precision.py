"""Local SO-101 gripper adjustments. All offsets start at the last servo goal."""
import math

import numpy as np

import joints
from space_live_ik import AtLimit


PRECISION = dict(step=1, angle=1, feed=5, angleRate=4)
HEIGHT = {'fineUp': 1, 'fineDown': -1}
WRIST = {'pitchUp': ('wrist_flex', -1), 'pitchDown': ('wrist_flex', 1),
         'rollMinus': ('wrist_roll', -1), 'rollPlus': ('wrist_roll', 1)}
TRIMS = HEIGHT.keys() | WRIST.keys()

# J2, J3 and J4 rotate about parallel axes. Equal and opposite angle changes
# keep tool pitch constant. The encoder resolution in degrees is shared.
BASIS = np.array([[1., 0.], [0., 1.], [-1., -1.]])
NEIGHBOURS = np.array([(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)])


class PrecisionPath:
    def __init__(self, arm, state, direction, max_rate):
        self.arm = arm
        self.vertical = direction in HEIGHT
        if self.vertical:
            self.sign = HEIGHT[direction]
            self.names = ('shoulder_lift', 'elbow_flex', 'wrist_flex')
            if tuple(arm.names[1:4]) != self.names:
                raise ValueError('关节顺序与竖直微调模型不匹配')
            self.rate = max_rate
            self.feed = PRECISION['feed']
        else:
            name, self.sign = WRIST[direction]
            self.names = (name,)
            self.feed = PRECISION['angleRate']
            self.rate = min(max_rate, self.feed / joints.bounds(arm, name)[2])
        self.start = self._read(state, 'goal')
        self.lo, self.hi = np.array([joints.bounds(arm, j)[:2] for j in self.names]).T
        self.tick = np.array([200 / (arm.ik.cal[j]['range_max'] - arm.ik.cal[j]['range_min'])
                              for j in self.names])
        self.counts = np.zeros_like(self.start)
        self.ramp = 0.

    def _read(self, state, field):
        return np.array([state[field][j] for j in self.names], dtype=float)

    def _bounds(self, state):
        # Bound both the requested and the measured positions, retaining the
        # existing static support offset. No threshold on tracking error.
        bias = self._read(state, 'position') - self._read(state, 'goal')
        low = (self.lo - self.start - np.minimum(bias, 0)) / self.tick
        high = (self.hi - self.start - np.maximum(bias, 0)) / self.tick
        return np.ceil(low - 1e-7), np.floor(high + 1e-7)

    def _vertical(self, state):
        """Calculate shoulder/elbow counts per mm, with J4 cancelling tilt."""
        q = np.array([state['position'][j] for j in self.arm.names], dtype=float)
        def point(counts):
            pose = q.copy()
            pose[1:4] += self.tick * counts
            return self.arm.ik.fk(pose)[:3, 3] * 1000
        start = point(0.)
        jac = np.column_stack([(point(d) - point(-d)) / 2 for d in BASIS.T])
        target = np.array([0., 0., self.sign])
        # Damping prevents very large opposing joint movements at singularities.
        pair = np.linalg.lstsq(np.vstack((jac, .012 * BASIS)), np.r_[target, 0., 0., 0.],
                               rcond=None)[0]
        predicted = jac @ pair
        if predicted[2] * self.sign <= np.linalg.norm(predicted[:2]):
            raise AtLimit('当前姿态难以保持角度竖直移动，请调整姿态')
        return pair, lambda c: point(c) - start

    def _wrist_counts(self):
        degrees_per_tick = self.tick[0] * joints.bounds(self.arm, self.names[0])[2]
        return np.array([self.sign / degrees_per_tick])

    def _command(self, counts):
        # Compensate for floating-point error before the driver truncates to
        # integer registers. All emitted goals stay inside calibrated travel.
        values = np.clip(self.start + counts * self.tick + 1e-9, self.lo, self.hi)
        return dict(zip(self.names, values.tolist()))

    def tap(self, state):
        low, high = self._bounds(state)
        if self.vertical:
            pair, displacement = self._vertical(state)
            distance = PRECISION['step']
            best = distance ** 2
            chosen = None
            # Quantize all three joints jointly so pitch survives rounding.
            for counts in (np.rint(pair * distance) + NEIGHBOURS) @ BASIS.T:
                if np.any(counts < low) or np.any(counts > high):
                    continue
                dx, dy, dz = displacement(counts)
                lateral = math.hypot(dx, dy)
                cost = (dz * self.sign - distance) ** 2 + 2 * lateral ** 2
                if dz * self.sign > lateral and cost < best:
                    best, chosen = cost, counts
            if chosen is None:
                raise AtLimit('保持角度时无法继续微调，请反向或调整姿态')
            self.counts = chosen
        else:
            self.counts = np.clip(np.rint(self._wrist_counts()*PRECISION['angle']), low, high)
            if self.counts[0]*self.sign <= 0:
                raise AtLimit('腕部已到校准端点，可反向调节')
        return self._command(self.counts)

    def sample(self, fraction):
        """Interpolate a tap or hold while preserving the zero angle sum."""
        ideal = self.counts * fraction
        counts = np.rint(ideal)
        if self.vertical:
            error = int(counts.sum())
            if error:
                counts[np.argmax(error * (counts - ideal))] -= error
        return self._command(counts)

    def advance(self, state, dt):
        if self.vertical:
            pair, _ = self._vertical(state)
            velocity = BASIS @ pair
        else:
            velocity = self._wrist_counts()
        self.ramp += (1 - self.ramp) * (1 - math.exp(-dt / .05))
        feed = min(self.feed, self.rate / max(abs(velocity * self.tick)))
        step = velocity * feed * dt * self.ramp
        low, high = self._bounds(state)
        # Stop before saturating one joint could turn a vertical trim into
        # an unintended wrist tilt. Never fall back to a different action.
        candidate = self.counts + step
        if np.any(candidate < low - 1e-7) or np.any(candidate > high + 1e-7):
            raise AtLimit('微调已到关节端点，请反向或调整姿态')
        self.counts = candidate
        return self.sample(1.)
