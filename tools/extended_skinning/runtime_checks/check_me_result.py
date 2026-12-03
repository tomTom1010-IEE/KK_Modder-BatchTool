"""Reject a completed KKS ME capture if fifth-bone displacement or isolation regressed."""
import argparse
import csv
import json
from pathlib import Path


def check(ok, label):
    if not ok:
        raise ValueError(label)


def verify_analysis(path):
    data = json.loads(path.read_text(encoding="utf8"))
    modes = data["modes"]
    ref = modes["Mixed"]
    check(ref["settings"] == "Unlimited/Auto" and ref["screen_delta_px"] > 110,
          "baseline was already truncated before ME")
    for key in ("Mixed", "SXME", "SXafter", "SXreload"):
        m = modes[key]
        check(m["settings"] == "Unlimited/Auto" and abs(m["tail"] - 0.1) < 0.0001, key + ": tail")
        check(m["pe"] == 100 and set(m["actual_key_values"]) == {100}, key + ": morph")
        check(abs(m["target_horizontal_mm"] - ref["target_horizontal_mm"]) < 0.05 and
              abs(m["screen_delta_px"] - ref["screen_delta_px"]) <= 1, key + ": deformation")
    for view in ("main", "mirror"):
        diffs = data["differences"]["Mixed->SXME"][view]
        check(diffs["normal_pixels"] > 0 and diffs["coverage_xor"] == 0 and diffs["depth_pixels"] == 0,
              view + ": expected normals change without changing coverage or depth")
    print("PASS: real ME changed normals, not the silhouette, depth, morph, or fifth-bone displacement")


def verify_pair(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    def row(phase, name):
        values = [r for r in rows if r["phase"] == phase and name + "[0]#0" in r["path"]]
        check(len(values) == 1, phase + "/" + name)
        return values[0]
    control, target = "SBCST_Control5", "SBCST_Target"
    before = row("before-ME", target)
    after = row("ME-first-only", target)
    check(before["meshA"] != before["meshB"] and before["meshA"] != after["meshA"] and
          before["meshB"] == after["meshB"], "editing one wearer changed the other")
    for phase in ("probe-off", "probe-on", "before-ME", "ME-first-only"):
        c = row(phase, control)
        check(c["meshA"] == c["meshB"] == row("probe-off", control)["meshA"], "sibling changed")
    check("ME replacement retained=True other wearer unchanged=True" in
          (path.parent / "events.txt").read_text(encoding="utf-8-sig"), "ME copy not retained")
    print("PASS: only wearer's target changed; control stayed shared")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path)
    parser.add_argument("--pairs", type=Path)
    args = parser.parse_args()
    verify_analysis(args.analysis)
    if args.pairs:
        verify_pair(args.pairs)
