# SO-101 model

The MJCF and STL files come from [The Robot Studio SO101 in MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/370c43965323c0944b433b202aac5058b5f907a9/robotstudio_so101) at revision `370c43965323c0944b433b202aac5058b5f907a9`. The model is distributed under the [Apache License 2.0](LICENSE).

This copy includes the 17 STL files referenced by the model's geometry. The unused `moving_jaw_so101_gripper_v1.stl` declaration was removed from [so101.xml](so101.xml). The remaining meshes are unchanged.

[The scene builder](../../ruasim/space_scene.py) adds the task, lighting and contact pads in memory. It also adjusts the solver settings, jaw actuator and wrist camera, and adds a fixed external camera. See [the simulator guide](../../docs/simulator.md) for the coordinate conventions.
