"""Geometry-only residual fields and normal transport for static cage fitting.

Regularize a displacement, never the authored garment positions themselves.
There is no skeletal/weight budget dependency in this module.
"""
import numpy as np


def edges_from_faces(faces):
    return np.asarray(sorted({tuple(sorted((a, b))) for f in faces
                              for a, b in zip(f, f[1:] + f[:1]) if a != b}), dtype=np.int64).reshape(-1, 2)


def vertex_normals(points, faces):
    normals = np.zeros_like(points, dtype=float)
    triangles = np.asarray([(f[0], f[i], f[i + 1]) for f in faces
                            for i in range(1, len(f) - 1)], dtype=np.int64)
    if len(triangles):
        n = np.cross(points[triangles[:, 1]] - points[triangles[:, 0]],
                     points[triangles[:, 2]] - points[triangles[:, 0]])
        for j in range(3):
            np.add.at(normals, triangles[:, j], n)
    length = np.linalg.norm(normals, axis=1)
    normals /= np.maximum(length, 1e-15)[:, None]
    return normals


def mesh_linear_maps(before, after, faces):
    """Least-squares surface differential, completed in the normal direction.

Both arguments are in the same world-coordinate system. This is a shading
transport approximation, not an injectivity certificate for the volume field.
"""
    before, after = np.asarray(before, float), np.asarray(after, float)
    edges = edges_from_faces(faces)
    a = np.zeros((len(before), 3, 3)); b = np.zeros_like(a)
    dx = before[edges[:, 1]] - before[edges[:, 0]]
    dy = after[edges[:, 1]] - after[edges[:, 0]]
    scale = np.maximum(np.einsum('ij,ij->i', dx, dx), 1e-20)
    aa = np.einsum('vi,vj->vij', dx, dx) / scale[:, None, None]
    bb = np.einsum('vi,vj->vij', dx, dy) / scale[:, None, None]
    for end in (0, 1):
        np.add.at(a, edges[:, end], aa); np.add.at(b, edges[:, end], bb)
    n0, n1 = vertex_normals(before, faces), vertex_normals(after, faces)
    a += np.einsum('vi,vj->vij', n0, n0)
    b += np.einsum('vi,vj->vij', n0, n1)
    # Identity only fills genuinely unconstrained directions/isolated vertices.
    return np.eye(3) + np.linalg.pinv(a, rcond=1e-8) @ (b - a)


def smooth_residual(desired, strength, edges, *, regularization=2., iterations=35,
                    anchor=0.05, initial=None):
    """Solve a diagonally dominant screened graph-Laplacian by Jacobi iteration.

min sum_i strength_i ||d_i-desired_i||^2 + anchor ||d||^2
    + regularization sum_(i,j) ||d_i-d_j||^2.
All quantities are residual displacements from the cage candidate. The positive
anchor leaves unsupported/free-standing panels near their transported shape.
"""
    desired = np.asarray(desired, float); strength = np.asarray(strength, float)
    if len(strength) != len(desired) or np.any(strength < 0) or anchor <= 0:
        raise ValueError('Invalid residual constraints')
    degree = np.bincount(edges.ravel(), minlength=len(desired)).astype(float)
    diagonal = strength + anchor + regularization * degree
    rhs = strength[:, None] * desired
    current = np.zeros_like(desired) if initial is None else np.asarray(initial, float).copy()
    for _ in range(iterations):
        total = np.zeros_like(current)
        for axis in range(3):
            total[:, axis] = (np.bincount(edges[:, 0], weights=current[edges[:, 1], axis], minlength=len(current))
                             + np.bincount(edges[:, 1], weights=current[edges[:, 0], axis], minlength=len(current)))
        current = (rhs + regularization * total) / diagonal[:, None]
    return current
