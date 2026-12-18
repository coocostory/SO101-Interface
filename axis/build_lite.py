"""Create axis/model/so101-lite.bin. Uses NumPy, Node and meshoptimizer 0.22.0.

Run after build_model.py. Only the meshes are decimated, all joint pivots,
limits, material ordering and camera-fit bounds are taken from so101.bin.
"""
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
from build_model import DEST, smooth


# Triangle budgets favour the two long links and jaws over repeated motors.
BUDGET = {
    'base_motor_holder_so101_v1': 2000,
    'base_so101_v2': 2700,
    'sts3215_03a_v1': 800,
    'waveshare_mounting_plate_so101_v2': 230,
    'motor_holder_so101_base_v1': 1250,
    'rotation_pitch_so101_v1': 1600,
    'upper_arm_so101_v1': 2800,
    'under_arm_so101_v1': 3200,
    'motor_holder_so101_wrist_v1': 1100,
    'sts3215_03a_no_horn_v1': 800,
    'wrist_roll_pitch_so101_v2': 3400,
    'wrist_roll_follower_so101_v1': 2500,
    'wrist_roll_follower_so101_camera_mount': 450,
    'moving_jaw_so101_v1': 2100,
}

REDUCE = """
const simplifier = require(process.argv[1])
const bytes = require('node:fs').readFileSync(0)
const length = Number(process.argv[2])
const targetCount = Number(process.argv[3])
const vertices = new Float32Array(bytes.buffer, bytes.byteOffset, length)
const indices = new Uint32Array(bytes.buffer, bytes.byteOffset + length * 4)
simplifier.ready.then(() => {
  const [out] = simplifier.simplify(indices, vertices, 3, targetCount, 0.04)
  process.stdout.write(Buffer.from(out.buffer, out.byteOffset, out.byteLength))
})
"""


def build(simplifier):
    raw = (DEST / 'so101.bin').read_bytes()
    start = 4 + struct.unpack_from('<I', raw)[0]
    header = json.loads(raw[4:start])
    binary = bytearray()
    for name, mesh in header['meshes'].items():
        offset = start + mesh['offset']
        packed = np.frombuffer(raw, '<i2', 6 * mesh['vertices'], offset).reshape(-1, 6)
        indices = np.frombuffer(raw, '<u2', mesh['count'], offset + packed.nbytes)
        # Weld shading splits before simplification. Reconstruct the per-corner
        # normals and smooth groups from the reduced faces afterwards.
        points, weld = np.unique(packed[:, :3], axis=0, return_inverse=True)
        points = points.astype('<f4') / header['scale']
        indices = weld.ravel()[indices].astype('<u4')
        payload = points.tobytes() + indices.tobytes()
        result = subprocess.run(['node', '-e', REDUCE, str(simplifier), str(points.size),
                                 str(3 * BUDGET[name])], input=payload,
                                stdout=subprocess.PIPE, check=True).stdout
        triangles = points[np.frombuffer(result, '<u4').reshape(-1, 3)]
        # A collapse can leave collinear corners on the quantized STL lattice.
        # Remove zero-area triangles before regenerating the shading normals.
        lattice = np.rint(triangles * header['scale']).astype(np.int64)
        ab, ac = (lattice[:, 1:] - lattice[:, :1]).transpose(1, 0, 2)
        triangles = triangles[np.any(np.cross(ab, ac), axis=1)]
        vertices, faces = smooth(triangles)
        assert np.all(np.linalg.norm(vertices[:, 3:].astype(float), axis=1) > 32760)
        metal = np.zeros(len(faces), dtype=bool)
        if name.startswith('sts3215'):
            x, y, z = triangles.mean(axis=1).T
            metal = ((x - .0125)**2 + y*y < .0115**2) & (abs(z) > .0176)
        mesh.update(offset=len(binary), vertices=len(vertices), count=faces.size,
                    metal=int(metal.sum() * 3))
        binary.extend(vertices.tobytes())
        binary.extend(faces[~metal].tobytes())
        binary.extend(faces[metal].tobytes())
        print(f"{name}  {len(faces):,}")
    count = sum(header['meshes'][part['mesh']]['count'] // 3
                for body in header['bodies'] for part in body['parts']
                if part['mesh'] in header['meshes'])
    assert 20000 <= count <= 40000
    data = json.dumps(header, separators=(',', ':')).encode()
    data += b' ' * (-len(data) % 4)
    target = DEST / 'so101-lite.bin'
    target.write_bytes(struct.pack('<I', len(data)) + data + binary)
    print(f'{target.name}: {count:,} rendered triangles, {target.stat().st_size:,} bytes')


if __name__ == '__main__':
    build(DEST.parents[1] / 'node_modules/meshoptimizer/meshopt_simplifier.js')
