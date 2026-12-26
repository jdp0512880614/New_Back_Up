"""Grows the brain in hive/web/brain.bin. Only needed to change its shape: pip install numpy scipy, then run it.

Each hemisphere starts smooth. A pattern-forming equation (Swift-Hohenberg) then runs over its surface, seeded with
the main grooves of a real brain, and settles into winding ridges the way a growing cortex buckles into folds.

The file is int16 (x, y, z, height) per vertex, scaled by 16000: two hemispheres, then the cerebellum. Triangles are not
stored: brain.js rebuilds them with the same subdivision as sphere().
"""

from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix, diags, identity
from scipy.sparse.linalg import splu


def sphere(level):
    t = (1 + 5**0.5) / 2
    points = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t),
              (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
             (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    points = [np.array(p) / np.linalg.norm(p) for p in points]
    for _ in range(level):
        middle, split = {}, []

        def between(a, b):
            key = (min(a, b), max(a, b))
            if key not in middle:
                p = points[a] + points[b]
                middle[key] = len(points)
                points.append(p / np.linalg.norm(p))
            return middle[key]

        for a, b, c in faces:
            x, y, z = between(a, b), between(b, c), between(c, a)
            split += [(a, x, z), (b, y, x), (c, z, y), (x, y, z)]
        faces = split
    return np.array(points), np.array(faces)


# --- the smooth shape: x out to the side, y up, z forward ---

def ellipsoid(p, centre, radii):
    q = (p - centre) / radii
    k = np.linalg.norm(q, axis=1)
    return k * (k - 1) / np.maximum(np.linalg.norm(q / radii, axis=1), 1e-9)


def join(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b * (1 - h) + a * h - k * h * (1 - h)


def hemisphere(p):
    d = ellipsoid(p, [0.10, 0.10, 0.06], [0.60, 0.60, 0.86])  # the main dome
    d = join(d, ellipsoid(p, [0.20, 0.00, 0.56], [0.38, 0.40, 0.44]), 0.16)  # frontal
    d = join(d, ellipsoid(p, [0.20, 0.02, -0.62], [0.36, 0.38, 0.40]), 0.16)  # occipital
    d = join(d, ellipsoid(p, [0.42, -0.30, 0.16], [0.25, 0.22, 0.52]), 0.07)  # temporal
    return -join(-d, p[:, 0] - 0.018, 0.05)  # flat where the hemispheres face each other


def onto(shape, directions, centre):
    low, high = np.zeros(len(directions)), np.full(len(directions), 2.0)
    for _ in range(40):
        mid = (low + high) / 2
        inside = shape(centre + directions * mid[:, None]) < 0
        low, high = np.where(inside, mid, low), np.where(inside, high, mid)
    return centre + directions * low[:, None]


def relax(points, faces, shape, rounds):
    """Even out the triangles while staying on the shape."""
    n = len(points)
    i, j = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]).T
    link = coo_matrix((np.ones(len(i)), (i, j)), (n, n)).tocsr()
    link = diags(1 / np.asarray(link.sum(1)).ravel()) @ link
    e = 1e-3
    for _ in range(rounds):
        points = points + 0.6 * (link @ points - points)
        slope = np.stack([shape(points + e * a) - shape(points - e * a) for a in np.eye(3)], 1) / (2 * e)
        points = points - (shape(points) / np.maximum((slope**2).sum(1), 0.05))[:, None] * slope
    return points


def normals(points, faces):
    a, b, c = (points[faces[:, k]] for k in range(3))
    n = np.zeros_like(points)
    for k in range(3):
        np.add.at(n, faces[:, k], np.cross(b - a, c - a))
    return n / np.linalg.norm(n, axis=1, keepdims=True)


def laplacian(points, faces):
    n, rows, cols, values = len(points), [], [], []
    for k in range(3):
        o, a, b = faces[:, k], faces[:, (k + 1) % 3], faces[:, (k + 2) % 3]
        u, v = points[a] - points[o], points[b] - points[o]
        cot = np.clip((u * v).sum(1) / np.linalg.norm(np.cross(u, v), axis=1), 0.02, 5) / 2
        rows += [a, b]
        cols += [b, a]
        values += [cot, cot]
    w = coo_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(cols))), (n, n)).tocsr()
    area = np.zeros(n)
    size = np.linalg.norm(np.cross(points[faces[:, 1]] - points[faces[:, 0]], points[faces[:, 2]] - points[faces[:, 0]]), axis=1) / 6
    for k in range(3):
        np.add.at(area, faces[:, k], size)
    return diags(1 / area) @ (w - diags(np.asarray(w.sum(1)).ravel()))


# --- the folds ---

# Main grooves on the outer side, as (z, y) paths.
GROOVES = [
    ([(0.52, -0.16), (0.30, -0.10), (0.05, -0.02), (-0.22, 0.10)], 0.045, 1.6),  # lateral fissure
    ([(0.10, 0.70), (0.06, 0.45), (0.16, 0.25), (0.14, 0.06)], 0.030, 1.0),  # central
    ([(0.28, 0.62), (0.26, 0.40), (0.34, 0.18), (0.32, 0.02)], 0.028, 0.8),  # precentral
    ([(-0.08, 0.68), (-0.12, 0.42), (-0.04, 0.22), (-0.06, 0.08)], 0.028, 0.8),  # postcentral
    ([(0.56, -0.36), (0.25, -0.28), (-0.05, -0.18), (-0.34, 0.02)], 0.030, 0.9),  # upper temporal
    ([(0.34, 0.44), (0.56, 0.34), (0.78, 0.16)], 0.028, 0.7),  # upper frontal
    ([(-0.16, 0.40), (-0.40, 0.36), (-0.66, 0.28)], 0.028, 0.7),  # between the parietal lobes
]


def seed(points, rng):
    u = rng.normal(0, 0.9, len(points))
    side = points[:, 0] > 0.12
    zy = points[:, [2, 1]]
    for path, width, depth in GROOVES:
        path = np.array(path) + rng.normal(0, 0.022, (len(path), 2))
        near = np.full(len(points), 9.0)
        for a, b in zip(path, path[1:]):
            t = np.clip(((zy - a) @ (b - a)) / ((b - a) @ (b - a)), 0, 1)
            near = np.minimum(near, np.linalg.norm(zy - a - t[:, None] * (b - a), axis=1))
        u -= side * depth * np.exp(-((near / width) ** 2))
    return u


def fold(points, faces, start, wavelength, steps=45):
    k2 = (2 * np.pi / wavelength) ** 2
    one = identity(len(points), format="csc")
    pull = one + laplacian(points, faces) / k2
    dt, drive = 0.25, 0.8
    solve = splu((one * (1 - dt * drive) + dt * (pull @ pull)).tocsc())
    u = start
    for _ in range(steps):
        u = solve.solve(u + dt * (0.15 * u**2 - u**3))
    return u


def crowns(u):
    """0 at the bottom of a groove to 1 on a crown: crowns broad and round, grooves narrow."""
    low, high = np.percentile(u, [2, 96])
    t = np.clip((u - low) / (high - low), 0, 1)
    return 1 - (1 - t) ** 2


def build():
    level = 6
    unit, faces = sphere(level)
    rng = np.random.default_rng(11)
    parts = []
    for side in (1, -1):
        smooth = relax(onto(hemisphere, unit, np.array([0.24, 0.05, 0.04])), faces, hemisphere, 60)
        u = fold(smooth, faces, seed(smooth, rng), 0.122)
        height = crowns(u)
        flat = np.clip((smooth[:, 0] - 0.03) / 0.08, 0.25, 1)
        shaped = smooth - normals(smooth, faces) * ((1 - height) * 0.062 * flat)[:, None]
        shaped[:, 0] *= side
        parts.append(np.column_stack([shaped, height]))

    # The cerebellum: fine, nearly level leaves.
    unit5, faces5 = sphere(level)
    leaf = lambda p: join(ellipsoid(p, [0.21, 0, 0], [0.27, 0.19, 0.25]), ellipsoid(p, [-0.21, 0, 0], [0.27, 0.19, 0.25]), 0.05)
    smooth = relax(onto(leaf, unit5, np.zeros(3)), faces5, leaf, 40)
    bend = smooth[:, 1] + 0.28 * smooth[:, 2] - 0.35 * np.abs(smooth[:, 0]) ** 1.6
    height = 1 - (0.5 - 0.5 * np.sin(bend * 2 * np.pi / 0.036)) ** 3
    shaped = smooth - normals(smooth, faces5) * ((1 - height) * 0.016)[:, None] + [0, -0.44, -0.50]
    parts.append(np.column_stack([shaped, height]))
    return np.concatenate(parts)


if __name__ == "__main__":
    data = build()
    out = Path(__file__).parents[1] / "hive" / "web" / "brain.bin"
    out.write_bytes(np.round(data * 16000).astype("<i2").tobytes())
    print(len(data), "vertices", out.stat().st_size, "bytes", data.min(0), data.max(0))
