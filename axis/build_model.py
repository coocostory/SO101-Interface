"""Rebuild the offline viewer mesh from the local Menagerie SO-101. Needs NumPy."""
import json
from pathlib import Path
import shutil
import struct
import xml.etree.ElementTree as ET

import numpy as np


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / 'models' / 'so101'
DEST = ROOT / 'model'
# Coordinates are stored as signed integers, in 5-micrometre steps.
SCALE = 200000
STL = np.dtype([('normal', '<3f4'), ('vertices', '<(3,3)f4'), ('flags', '<u2')])


def numbers(text):
    return [float(x) for x in text.split()]


def transform(element):
    pos = numbers(element.get('pos', '0 0 0'))
    w, x, y, z = numbers(element.get('quat', '1 0 0 0'))
    return dict(p=pos, q=[x, y, z, w])


def normalize(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-14)


def smooth(triangles):
    """Average adjacent normals within 40 degrees, preserving holes and hard edges."""
    edge = normalize(np.roll(triangles, -1, axis=1) - triangles)
    other = -np.roll(edge, 1, axis=1)
    face = normalize(np.cross(edge[:, 0], other[:, 0]))
    weights = np.arccos(np.clip(np.sum(edge * other, axis=2), -1, 1)).ravel()
    point = np.rint(triangles.reshape(-1, 3) * SCALE)
    assert np.max(abs(point)) < 32767
    point = point.astype('<i2')
    _, index, counts = np.unique(point, axis=0, return_inverse=True, return_counts=True)
    order = index.ravel().argsort()
    starts = counts.cumsum() - counts
    normals = np.empty_like(point, dtype=np.float32)
    for count in np.unique(counts):
        ids = order[starts[counts == count, None] + np.arange(count)]
        adjacent = face[ids // 3]
        similar = np.einsum('bik,bjk->bij', adjacent, adjacent) > np.cos(np.deg2rad(40))
        normals[ids] = normalize(np.einsum('bij,bjk,bj->bik', similar, adjacent, weights[ids]))
    vertex = np.column_stack([point, np.rint(normals * 32767).astype('<i2')])
    unique, indices = np.unique(vertex, axis=0, return_inverse=True)
    assert len(unique) < 65536
    return unique, indices.reshape(-1, 3).astype('<u2')


def pack_mesh(name, filename, binary):
    t = np.fromfile(SOURCE / 'assets' / filename, offset=84, dtype=STL)['vertices']
    vertices, faces = smooth(t)
    # The shaft and horn are part of the motor STL. Give just these faces a
    # separate material, keeping the original triangles and joint pivots.
    metal = np.zeros(len(t), dtype=bool)
    if name.startswith('sts3215'):
        x, y, z = t.mean(axis=1).T
        metal = ((x - .0125)**2 + y*y < .0115**2) & (abs(z) > .0176)
    points = np.unique(vertices[:, :3], axis=0)
    # Small set of extreme vertices used for per-frame camera fitting.
    angle = np.linspace(0, 2*np.pi, 16, endpoint=False)
    z = np.linspace(-1, 1, 11)
    directions = np.array([(np.sqrt(1-h*h)*np.cos(a), np.sqrt(1-h*h)*np.sin(a), h)
                           for h in z for a in angle])
    extremes = np.unique(np.einsum("ik,jk->ij", points, directions).argmax(axis=0))
    result = dict(offset=len(binary), vertices=len(vertices), count=faces.size,
                  metal=int(metal.sum() * 3), hull=points[extremes].ravel().tolist())
    binary.extend(vertices.tobytes())
    binary.extend(faces[~metal].tobytes())
    binary.extend(faces[metal].tobytes())
    return result


def build():
    scene = ET.parse(SOURCE / 'so101.xml')
    filenames = {Path(m.get('file')).stem: m.get('file') for m in scene.findall('./asset/mesh')}
    binary = bytearray()
    meshes = {}
    bodies = []

    def add(element, parent):
        body = dict(parent=parent, parts=[], **transform(element))
        idx = len(bodies)
        bodies.append(body)
        joint = element.find('joint')
        if joint is not None:
            assert joint.get('axis') == '0 0 1' and joint.get('pos') is None
            body.update(joint=joint.get('name'), limits=numbers(joint.get('range')))
        for geom in element.findall('geom'):
            if geom.get('class') != 'visual' and geom.get('group') not in ('1', '2'):
                continue
            mesh = geom.get('mesh')
            if mesh:
                if mesh not in meshes:
                    meshes[mesh] = pack_mesh(mesh, filenames[mesh], binary)
                body['parts'].append(dict(mesh=mesh, **transform(geom)))
            else:
                body['parts'].append(dict(mesh=geom.get('name'), size=numbers(geom.get('size')),
                                          **transform(geom)))
        for child in element.findall('body'):
            add(child, idx)

    add(scene.find('./worldbody/body'), -1)
    header = json.dumps(dict(scale=SCALE, meshes=meshes, bodies=bodies),
                        separators=(',', ':')).encode()
    header += b' ' * (-len(header) % 4)
    DEST.mkdir(exist_ok=True)
    (DEST / 'so101.bin').write_bytes(struct.pack('<I', len(header)) + header + binary)
    shutil.copyfile(SOURCE / 'LICENSE', DEST / 'SO101-LICENSE.txt')
    print(f'{len(meshes)} distinct meshes, {len(bodies)} bodies, {len(binary):,} bytes')


if __name__ == '__main__':
    build()
