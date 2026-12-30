"""Conceptual open pit geometry: toe and crest strings from a base polygon."""

from __future__ import annotations

import math

from shapely.geometry import LineString, Polygon

import surpac_ramp as ramps
import surpac_topo as topos

CREST_STRING = 1
TOE_STRING = 2
DAYLIGHT_STRING = 5
MAX_BENCHES = 200
_SLICES = 16  # even; Simpson is exact while the outline keeps its topology


def base_from_segments(segments: list[dict], string: int | None = None) -> tuple[list[tuple], float]:
    """Pick the single closed, level segment of a parsed .str file. Returns (xy points, elevation)."""
    closed = [s for s in segments
              if (string is None or s["string"] == string) and len(s["points"]) > 3
              and (s["points"][0]["x"], s["points"][0]["y"]) == (s["points"][-1]["x"], s["points"][-1]["y"])]
    if len(closed) != 1:
        found = [s["string"] for s in closed]
        raise ValueError(f"need exactly one closed segment as base polygon, found {len(closed)} (strings {found})")
    pts = closed[0]["points"]
    zs = [p["z"] for p in pts]
    if max(zs) - min(zs) > 0.001:
        raise ValueError(f"base polygon is not level: Z runs from {min(zs)} to {max(zs)}")
    return [(p["x"], p["y"]) for p in pts], zs[0]


def design_pit(base_xy: list, base_z: float, bench_height: float, batter_angle: float,
               berm_width: float, benches: int, density: float | None = None,
               ramp: dict | None = None, topo: topos.Topo | None = None,
               join: str = "mitre") -> tuple[list[dict], dict]:
    """Expand the base upwards bench by bench. Returns (segments for write_str, report).
    ramp: {"width", "grade_pct", "start": [x, y], "clockwise", "landing" (None = automatic)} or None.
    topo: ground surface that limits the pit, or None for flat ground at the top crest."""
    numbers = [base_z, bench_height, batter_angle, berm_width, *(c for p in base_xy for c in p[:2])]
    if density is not None:
        numbers.append(density)
    if ramp:
        numbers += [ramp["width"], ramp["grade_pct"], ramp["landing"] or 0, *ramp["start"]]
    if not all(math.isfinite(v) for v in numbers):
        raise ValueError("all inputs must be finite numbers")
    if bench_height <= 0 or berm_width < 0 or not 0 < batter_angle <= 90:
        raise ValueError("need bench_height > 0, berm_width >= 0 and 0 < batter_angle <= 90")
    if not 1 <= benches <= MAX_BENCHES:
        raise ValueError(f"benches must be 1 to {MAX_BENCHES}")
    if density is not None and density <= 0:
        raise ValueError("density must be > 0")
    if ramp and (ramp["width"] <= 0 or ramp["landing"] is not None and ramp["landing"] <= 0 or not 0 < ramp["grade_pct"] <= 25
                 or len(ramp["start"]) < 2):
        raise ValueError("ramp needs width > 0, landing > 0, 0 < grade <= 25 % and a start [x, y]")
    if len(base_xy) < 3:
        raise ValueError("base polygon needs at least 3 points")
    base = Polygon([p[:2] for p in base_xy])
    if not base.is_valid or base.area <= 0:
        raise ValueError("base polygon is invalid (self-intersecting or zero area)")

    def outline(offset: float) -> Polygon:
        return base.buffer(offset, join_style=join, mitre_limit=5, quad_segs=32) if offset > 0 else base

    face = 0.0 if batter_angle == 90 else bench_height / math.tan(math.radians(batter_angle))
    segments: list[dict] = []
    rows: list[dict] = []
    islands = False

    def add(lines: list, z: float, string: int, kind: str, bench: int) -> None:
        for line in lines:
            segments.append({"string": string, "points": [
                {"x": x, "y": y, "z": z, "desc": [kind, f"bench {bench}"]} for x, y in line]})

    def rings(poly: Polygon) -> list:
        return [list(ring.coords) for ring in (poly.exterior, *poly.interiors)]

    shells = []
    ramped = None
    if ramp:
        ramped, inner, outer, ramp_info = ramps.design(
            base, base_z, bench_height, face, berm_width, benches, ramp["grade_pct"],
            ramp["start"], ramp["clockwise"], ramp["landing"], width=ramp["width"])

    for i in range(benches):
        start = i * (face + berm_width)
        toe_z = base_z + i * bench_height
        if ramped:
            toe, crest, volume, section = ramped[i]
            toe, crest = toe.simplify(0.01), crest.simplify(0.01)
        else:
            toe, crest = outline(start), outline(start + face)

            def section(frac: float, start=start) -> Polygon:
                return outline(start + face * frac)
        islands = islands or bool(toe.interiors or crest.interiors)
        shells.append((toe_z, toe, crest, section))
        if topo:
            continue
        add(rings(toe), toe_z, TOE_STRING, "toe", i + 1)
        add(rings(crest), toe_z + bench_height, CREST_STRING, "crest", i + 1)
        if not ramped:
            areas = [outline(start + face * k / _SLICES).area for k in range(_SLICES + 1)]
            volume = bench_height / (3 * _SLICES) * (
                areas[0] + 4 * sum(areas[1:-1:2]) + 2 * sum(areas[2:-1:2]) + areas[-1])
        rows.append({"bench": i + 1, "toe_z": round(toe_z, 3), "crest_z": round(toe_z + bench_height, 3),
                     "toe_area_m2": round(toe.area, 1), "crest_area_m2": round(crest.area, 1),
                     "volume_m3": round(volume, 1), "_v": volume})

    if topo:
        cut, daylight, topo_info, topo_warnings = topos.cut(topo, shells, bench_height, face, base)
        for i, c in enumerate(cut):
            z, top = shells[i][0], shells[i][0] + bench_height
            add(c["toe"], z, TOE_STRING, "toe", i + 1)
            add(c["crest"], top, CREST_STRING, "crest", i + 1)
            rows.append({"bench": i + 1, "toe_z": round(z, 3), "crest_z": round(top, 3),
                         "toe_area_m2": round(c["toe_area"], 1), "crest_area_m2": round(c["crest_area"], 1),
                         "volume_m3": round(c["volume"], 1), "_v": c["volume"]})
        for line in daylight:
            segments.append({"string": DAYLIGHT_STRING, "points": [
                {"x": x, "y": y, "z": z, "desc": ["daylight"]} for x, y, z in line]})

    total = sum(r.pop("_v") for r in rows)
    height = benches * bench_height
    run = benches * face + (benches - 1) * berm_width
    missing = [*([] if ramp else ["ramp"]), *([] if topo else ["topography"]), "ore/waste split"]
    warnings = [f"Conceptual geometry only: no {', '.join(missing)} or slope stability check."]
    if topo:
        warnings += topo_warnings
    else:
        warnings.append("Volume assumes flat ground at the top crest elevation.")
    if islands:
        warnings.append("The faces close around islands; check the outline or use a simpler base.")
    report = {
        "base_z": base_z, "top_z": round(base_z + height, 3), "depth_m": round(height, 3),
        "overall_slope_deg": round(math.degrees(math.atan2(height, run)), 2),
        "total_volume_m3": round(total, 1),
        "strings": {"crest": CREST_STRING, "toe": TOE_STRING},
        "benches": rows, "warnings": warnings,
    }
    if topo:
        report["topography"] = topo_info
        report["strings"]["daylight"] = DAYLIGHT_STRING
    if ramp:
        if topo:
            inner, outer, exit_info, ramp_warnings = topos.trim_ramp(topo, inner, outer)
            for key in ("road_length_m", "landing_length_m", "average_grade_pct_incl_landings"):
                del ramp_info[key]  # they describe the untrimmed ramp
            ramp_info.update(exit_info)
            warnings += ramp_warnings
        for string, kind, line in ((ramps.RAMP_INNER_STRING, "ramp inner", inner),
                                   (ramps.RAMP_OUTER_STRING, "ramp outer", outer)):
            segments.append({"string": string, "points": [
                {"x": x, "y": y, "z": z, "desc": [kind]} for x, y, z in LineString(line).coords]})
        report["strings"].update(ramp_inner=ramps.RAMP_INNER_STRING, ramp_outer=ramps.RAMP_OUTER_STRING)
        del report["overall_slope_deg"]  # varies around the pit, see ramp
        report["ramp"] = ramp_info
        warnings.append("Grade is measured on the road centreline; the inside of a bend is steeper. Truck turning "
                        "radius, safety bunds and drainage are not checked. The first landing enlarges the base polygon.")
    if density is not None:
        report["total_tonnes"] = round(total * density, 1)
    return segments, report
