"""Exercise the bench independently of the UI and the IK implementation."""
import math
import unittest

import mujoco
import numpy as np

from . import space_scene as scene


# Five-servo reference poses with gripperframe pointing down. The pickup
# and release stops are 13 mm above the mat. Travel height is 63 mm.
PICK = [.38171932, .11677054, .32451520, 1.12951058, -1.14039700]
OVER = [-.49194805, .11127977, -.04951028, 1.50902683, -2.01406438]
DROP = [-.49194805, .19794713, .21392177, 1.15892743, -2.01406438]


class SpaceSceneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = scene.make_model()

    def setUp(self):
        self.data = scene.initial(self.model)

    def move(self, arm, jaw, seconds):
        """Only command the six servos. MuJoCo integrates all motion."""
        dt = self.model.opt.timestep
        start = self.data.ctrl.copy()
        delta = np.array([*arm, jaw]) - start
        steps = round(seconds / dt)
        for i in range(1, steps + 1):
            self.data.ctrl[:] = start + delta * (.5 - .5 * math.cos(math.pi * i / steps))
            mujoco.mj_step(self.model, self.data)
        mujoco.mj_step(self.model, self.data, nstep=round(.2 / dt))
        mujoco.mj_forward(self.model, self.data)

    def test_initial(self):
        self.assertEqual(self.model.nu, 6)
        self.assertEqual(self.model.neq, 0)
        self.assertEqual(self.model.joint("cube_free").type[0], mujoco.mjtJoint.mjJNT_FREE)
        grip = self.data.site("gripperframe")
        np.testing.assert_allclose(grip.xpos, [.220, -.085, .063], atol=1e-6)
        np.testing.assert_allclose(grip.xmat.reshape(3, 3),
                                   [[0, 1, 0], [0, 0, -1], [-1, 0, 0]], atol=1e-6)
        np.testing.assert_allclose(self.data.body("cube").xpos, scene.CUBE)
        self.assertFalse(scene.success(self.data))

    def transfer(self, jaw):
        self.move(PICK, scene.OPEN, .6)
        self.move(PICK, jaw, .45)
        self.move(scene.HOME[:5], jaw, .65)
        self.move(OVER, jaw, 1.4)
        self.assertFalse(scene.success(self.data))
        if jaw == scene.CLOSE:
            self.assertGreater(self.data.body("cube").xpos[2], .060)
            contacts = {self.model.geom(i).name for c in self.data.contact
                        if self.model.geom("cube").id in c.geom for i in c.geom}
            self.assertEqual(contacts, {"fixed_pad", "moving_pad", "cube"})
        self.move(DROP, jaw, .65)
        self.assertFalse(scene.success(self.data))
        self.move(DROP, scene.OPEN, .4)
        self.move(OVER, scene.OPEN, .6)

    def test_grasp_carry_release(self):
        self.transfer(scene.CLOSE)
        self.assertTrue(scene.success(self.data))
        np.testing.assert_allclose(self.data.body("cube").xpos, scene.GOAL, atol=.004)

    def test_same_path_without_grasp(self):
        self.transfer(scene.OPEN)
        self.assertFalse(scene.success(self.data))
        np.testing.assert_allclose(self.data.body("cube").xpos, scene.CUBE, atol=.001)
