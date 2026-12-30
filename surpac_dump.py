"""Conceptual waste dump: lifts and berms from the top platform down to the ground.

Upside down, a dump is a pit: the platform is the pit base and the ground is a mirrored surface.
So the geometry comes from surpac_pit with all elevations negated.
"""

from __future__ import annotations

import math

import surpac_pit as pit
import surpac_topo as topos


def _mirror(segments: list[dict]) -> list[dict]:
    return [{**s, "points": [{**p, "z": 0.0 - p["z"]} for p in s["points"]]} for s in segments]


def design_dump(top_xy: list, top_z: float, lift_height: float, face_angle: float, berm_width: float,
                lifts: int, swell_pct: float | None = None, waste_bcm: float | None = None,
                ramp: dict | None = None, topo_segments: list[dict] | None = None) -> tuple[list[dict], dict]:
    """Returns (segments for write_str, report). ramp as in surpac_pit, except that "clockwise" is
    the climbing direction and "start" the point where the road meets the platform."""
    numbers = [top_z, lift_height, face_angle, berm_width, swell_pct or 0, waste_bcm or 0]
    if not all(math.isfinite(v) for v in numbers):
        raise ValueError("all inputs must be finite numbers")
    if lift_height <= 0 or berm_width < 0 or not 0 < face_angle < 90:
        raise ValueError("need lift_height > 0, berm_width >= 0 and 0 < face_angle < 90")
    if not 1 <= lifts <= pit.MAX_BENCHES:
        raise ValueError(f"lifts must be 1 to {pit.MAX_BENCHES}")
    if swell_pct is not None and not 0 <= swell_pct <= 100:
        raise ValueError("swell_pct must be 0 to 100 (30 = 30 %)")
    if waste_bcm is not None and (waste_bcm <= 0 or swell_pct is None):
        raise ValueError("waste_bcm must be > 0 and needs swell_pct")

    topo = topos.Topo(_mirror(topo_segments)) if topo_segments is not None else None
    if ramp:
        ramp = {**ramp, "clockwise": not ramp["clockwise"]}  # the pit code travels away from the base
    try:
        mirrored, r = pit.design_pit(top_xy, -top_z, lift_height, face_angle, berm_width, lifts,
                                     ramp=ramp, topo=topo, join="round")
    except topos.NotReached as e:
        raise ValueError(f"the dump stops at Z {top_z - lifts * lift_height:g}, above ground that goes down "
                         f"to about {-e.level:.1f}; try {e.benches} lifts or more") from None
    except topos.NothingToCut:
        raise ValueError("the top platform is not above the ground surface") from None

    segments = _mirror(mirrored)
    kinds = {pit.TOE_STRING: (pit.CREST_STRING, "crest"), pit.CREST_STRING: (pit.TOE_STRING, "toe")}
    for s in segments:
        if s["string"] in kinds:
            s["string"], kind = kinds[s["string"]]
            for p in s["points"]:
                p["desc"] = [kind, p["desc"][1].replace("bench", "lift")]

    volume = r["total_volume_m3"]
    warnings = [f"Conceptual geometry only: no {'' if ramp else 'ramp, '}{'' if topo else 'topography, '}"
                "foundation, stability, drainage or rehabilitation check."]
    if not topo:
        warnings.append("Volume assumes flat ground at the toe of the lowest lift.")
    if face_angle > 40:
        warnings.append(f"A face of {face_angle:g} degrees is steeper than loose rock normally stands.")
    warnings += r["warnings"][1 if topo else 2:]
    report = {
        "top_z": top_z, "lowest_design_z": round(top_z - lifts * lift_height, 3),
        "overall_slope_deg": r["overall_slope_deg"] if "overall_slope_deg" in r else None,
        "dump_volume_m3": volume, "strings": r["strings"],
        "lifts_from_top": [
            {"lift": b["bench"], "crest_z": 0.0 - b["toe_z"], "toe_z": 0.0 - b["crest_z"],
             "crest_area_m2": b["toe_area_m2"], "toe_area_m2": b["crest_area_m2"],
             "volume_m3": b["volume_m3"]} for b in r["benches"]],
        "warnings": warnings,
    }
    if report["overall_slope_deg"] is None:
        del report["overall_slope_deg"]  # varies around the dump, see ramp
    if topo:
        t = r["topography"]
        report["topography"] = {
            "points": t["points"], "footprint_m2": t["daylight_area_m2"],
            "toe_z_min": 0.0 - t["daylight_z_max"], "toe_z_max": 0.0 - t["daylight_z_min"],
            "longest_triangle_edge_m": t["longest_triangle_edge_m"]}
    if ramp:
        info = r["ramp"]
        x, y, z = info.pop("exit_xyz")
        info["bottom_xyz"] = [x, y, 0.0 - z]
        info["direction_up"] = "counterclockwise" if ramp["clockwise"] else "clockwise"
        if "length_to_exit_m" in info:
            info["length_to_ground_m"] = info.pop("length_to_exit_m")
        report["ramp"] = info
    if swell_pct is not None:
        capacity = volume / (1 + swell_pct / 100)
        report["swell_pct"] = swell_pct
        report["capacity_bcm"] = round(capacity, 1)
        if waste_bcm is not None:
            report["waste_bcm"] = waste_bcm
            report["waste_loose_m3"] = round(waste_bcm * (1 + swell_pct / 100), 1)
            report["capacity_used_pct"] = round(100 * waste_bcm / capacity, 1)
            report["waste_fits"] = waste_bcm <= capacity
            if waste_bcm > capacity:
                warnings.append(f"The dump is too small: {waste_bcm - capacity:,.0f} bcm of waste does not fit.")
    return segments, report
