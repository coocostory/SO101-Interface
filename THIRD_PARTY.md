# Third-party materials

| Component | Source and changes | License |
| --- | --- | --- |
| SO-101 robot model | [The Robot Studio SO-101 in MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/370c43965323c0944b433b202aac5058b5f907a9/robotstudio_so101). The bundled XML omits an unused mesh. The practice scene adds cameras, a work surface, finger pads, and a cube at runtime. | [Apache 2.0](models/so101/LICENSE) |
| WebGL arm geometry | Derived from the same model. The conversion indexes, quantizes, and simplifies visual meshes for the viewer. [Conversion notes](axis/model/NOTICE.txt) | [Apache 2.0](axis/model/SO101-LICENSE.txt) |
| Three.js r182 | [Three.js](https://github.com/mrdoob/three.js/tree/r182), distributed as two local JavaScript modules | [MIT](axis/model/THREE-LICENSE.txt) |
| Interface icons | Selected [Tabler Icons](https://github.com/tabler/tabler-icons) in a local SVG sprite | [MIT](space/TABLER-LICENSE.txt) |

These notices apply to the listed components. Dependencies installed through Python and npm retain their own licenses.
