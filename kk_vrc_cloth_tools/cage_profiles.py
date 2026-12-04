"""Independent, versioned geometry cages. No bone-rule or weight dependencies.

A profile is a sampled surface proxy, not necessarily a closed/enclosing Mesh
Deform cage. Correspondence is explicit: template, point IDs and faces must agree.
Coordinates are captured world-space Blender units; the capture transform and
body/shape-key state belong in metadata. Repositioning a cage creates a new field.
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path

import numpy as np

SCHEMA = "kkvrc.geometry-cage"
VERSION = 1


def array_digest(*arrays):
    digest = hashlib.sha256()
    for a in arrays:
        a = np.ascontiguousarray(a)
        digest.update(str(a.dtype).encode())
        digest.update(str(a.shape).encode())
        digest.update(a.tobytes())
    return digest.hexdigest()


def validate(profile):
    if profile.get("schema") != SCHEMA or profile.get("version") != VERSION:
        raise ValueError("Unsupported geometry cage schema/version")
    if not profile.get("template_id") or not profile.get("profile_id"):
        raise ValueError("A cage needs explicit template and profile IDs")
    points = np.asarray(profile["points"], dtype=float)
    ids = profile["point_ids"]
    regions = profile["regions"]
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 4:
        raise ValueError("A cage requires at least four 3D control points")
    if not np.isfinite(points).all():
        raise ValueError("Non-finite cage coordinates")
    if len(ids) != len(points) or len(set(ids)) != len(ids):
        raise ValueError("Cage point IDs must be unique and complete")
    if len(regions) != len(points) or any(not isinstance(r, str) or not r for r in regions):
        raise ValueError("Every cage point needs a named geometry region")
    for face in profile["faces"]:
        if len(face) < 3 or len(set(face)) != len(face):
            raise ValueError("Degenerate cage face indices")
        if any(not isinstance(i, int) or i < 0 or i >= len(points) for i in face):
            raise ValueError("Cage face index out of range")
    if profile.get("space") != "WORLD":
        raise ValueError("Version 1 cage coordinates must be WORLD")
    unit = float(profile.get("unit_scale", 1.0))
    if not np.isfinite(unit) or unit <= 0:
        raise ValueError("Invalid cage unit scale")
    return profile


def make(profile_id, template_id, points, faces, regions, *, point_ids=None,
         metadata=None, unit_scale=1.0):
    points = np.asarray(points, dtype=float)
    return validate({
        "schema": SCHEMA, "version": VERSION, "profile_id": str(profile_id),
        "template_id": str(template_id), "space": "WORLD",
        "unit_scale": float(unit_scale), "points": points.tolist(),
        "faces": [[int(v) for v in face] for face in faces],
        "point_ids": list(point_ids) if point_ids is not None else [f"p{i:06d}" for i in range(len(points))],
        "regions": list(regions), "metadata": metadata or {},
    })


def pair(source, target):
    validate(source); validate(target)
    for field in ("template_id", "point_ids", "faces", "regions", "unit_scale"):
        if source[field] != target[field]:
            raise ValueError(f"Cage correspondence mismatch: {field}; equal vertex counts are insufficient")
    return np.asarray(source["points"], float), np.asarray(target["points"], float)


def fingerprint(profile):
    validate(profile)
    # Metadata is not geometry, but template/IDs/connectivity/regions and units are.
    payload = {k: profile[k] for k in ("schema", "version", "template_id", "space", "unit_scale", "point_ids", "regions", "faces", "points")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def save(profile, path):
    validate(profile)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(profile, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def load(path):
    with Path(path).open(encoding="utf-8") as stream:
        return validate(json.load(stream))
