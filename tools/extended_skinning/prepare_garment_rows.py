"""Prepare source-vertex exception rows for the S + SX export using study 31.

The S FBX must carry source IDs from this exact mesh. These indices are not
Unity indices. The builder maps each source row to all of its imported copies.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(stock_path, full_path, reference_path, geometry_path):
    with np.load(stock_path, allow_pickle=False) as data:
        stock = data["S"]
        columns = data["columns"]
    with np.load(full_path, allow_pickle=False) as data:
        if not np.array_equal(data["columns"], columns):
            raise ValueError("S and the complete reference have different bone columns")
        full = data["S_u"].astype(np.float64)
        exception_mask = data["exceptions"]
    if stock.ndim != 2 or stock.shape != full.shape or len(columns) != stock.shape[1]:
        raise ValueError("Incompatible weight dimensions")
    if columns.ndim != 1 or len(set(columns.tolist())) != len(columns):
        raise ValueError("Ambiguous bone names")
    if exception_mask.dtype != np.bool_ or exception_mask.shape != (len(stock),):
        raise ValueError("An explicit per-vertex exception mask is required")
    counts = np.count_nonzero(stock, axis=1)
    if (not np.isfinite(stock).all() or np.any(stock < 0) or counts.max() > 4 or
            np.any(np.abs(stock.sum(axis=1, dtype=np.float64)-1) > 1e-6)):
        raise ValueError("The supplied S mesh has invalid four-weight rows")
    totals = full.sum(axis=1)
    if not np.isfinite(full).all() or np.any(full < 0) or np.any(totals <= 0):
        raise ValueError("Invalid complete source weights")
    full /= totals[:, None]
    source = np.flatnonzero(exception_mask)
    with np.load(reference_path, allow_pickle=False) as ref:
        if not np.array_equal(source, ref["E"]) or not np.array_equal(full[source], ref["SX_rows"]):
            raise ValueError("Source exceptions do not reproduce study 31 SX")
    with np.load(geometry_path, allow_pickle=False) as mesh:
        if mesh["rest"].shape != (len(stock), 3):
            raise ValueError("Source geometry and weight vertex counts disagree")
        edges = mesh["edges"]
    if edges.ndim != 2 or edges.shape[1] != 2 or not np.issubdtype(edges.dtype, np.integer):
        raise ValueError("Invalid source edge list")
    if edges.size and (edges.min() < 0 or edges.max() >= len(stock)):
        raise ValueError("Source edge endpoint is out of range")
    boundary = edges[exception_mask[edges[:, 0]] != exception_mask[edges[:, 1]]]
    indices = np.unique(boundary)
    neighbours = indices[~exception_mask[indices]]
    # Canonical ordering for Unity BoneWeight1, stable bone-column order on ties.
    rows = full[source]
    order = np.argsort(-rows, axis=1, kind="stable")
    sorted_weights = np.take_along_axis(rows, order, axis=1)
    positive = sorted_weights > 0
    lengths = np.count_nonzero(positive, axis=1)
    if np.any(lengths > 255):
        raise ValueError("An exception exceeds the byte-sized influence count")
    payload = dict(columns=columns, source_ids=source.astype(np.int32),
                   counts=lengths.astype(np.uint8), bone_indices=order[positive].astype(np.int32),
                   weights=sorted_weights[positive].astype(np.float32),
                   adjacent_ordinary_ids=neighbours.astype(np.int32))
    # Reconstruct from the actual outgoing packed data. Leave E's neighbours on S.
    decoded = stock.astype(np.float64)
    decoded[source] = 0
    decoded[np.repeat(source, lengths), payload["bone_indices"]] = payload["weights"]
    quantization = float(np.max(np.abs(decoded[source]-full[source]), initial=0))
    if quantization > 6e-8 or not np.array_equal(decoded[~exception_mask], stock[~exception_mask]):
        raise ValueError("Packed rows changed the reference or an ordinary vertex")
    report = dict(source_vertices=len(stock), exception_vertices=len(source),
                  ordinary_vertices=int((~exception_mask).sum()), adjacent_ordinary_vertices=len(neighbours),
                  exception_influences=int(lengths.sum()), max_exception_influences=int(lengths.max(initial=0)),
                  outside_equal=True, max_exception_weight_error_float32=quantization)
    return payload, report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("stock","full","reference","geometry","output"):
        p.add_argument("--"+arg, type=Path, required=True)
    a = p.parse_args()
    inputs = dict(stock=a.stock, full=a.full, reference=a.reference, geometry=a.geometry)
    payload, report = prepare(*inputs.values())
    a.output.mkdir(parents=True, exist_ok=True)
    packet = a.output/"source-exceptions.npz"
    np.savez_compressed(packet, **payload)
    report["inputs"] = {key:dict(path=str(path.resolve()),sha256=sha256(path)) for key,path in inputs.items()}
    report["packet_sha256"] = sha256(packet)
    (a.output/"source-audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(json.dumps({k:v for k,v in report.items() if k!="inputs"}))


if __name__ == "__main__":
    main()
