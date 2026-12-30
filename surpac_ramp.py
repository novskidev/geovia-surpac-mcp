"""Conceptual open pit with one spiral ramp, for convex pit bases.

Every outline is a set of offsets D along rays normal to the base polygon (corners become fans of
rays). Per bench the road climbs from toe to crest level and pushes the wall above it outwards by
the road width. A flat landing joins it to the next bench, where it steps out over the berm.
"""

from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

RAMP_INNER_STRING = 3
RAMP_OUTER_STRING = 4
_STEP = 0.5      # ray spacing, m
_TAPER = 0.15    # sideways drift of the wall where the road meets its own previous lap
_JOG = 0.25      # largest sideways shift per metre of landing
_SLICES = 8      # even, for Simpson


class _ShortLanding(ValueError):
    pass


class _Rays:
    def __init__(self, base: Polygon, clockwise: bool, fan_radius: float):
        if base.convex_hull.area - base.area > 1e-6 * base.area:
            raise ValueError("a ramp needs a convex base polygon; use a convex base or design without a ramp")
        v = np.array(orient(base).exterior.coords)[:-1]
        edge = np.roll(v, -1, axis=0) - v
        length = np.hypot(*edge.T)
        heading = np.arctan2(edge[:, 1], edge[:, 0]) - math.pi / 2  # outward normal, ccw ring
        pts, angles = [], []
        for i in range(len(v)):
            turn = (heading[i] - heading[i - 1]) % (2 * math.pi)
            if turn > math.pi:  # collinear vertex with rounding noise
                turn = 0.0
            for a in np.linspace(-turn, 0, max(2, math.ceil(turn * fan_radius / _STEP) + 1)):
                pts.append(v[i])
                angles.append(heading[i] + a)
            for t in np.linspace(0, 1, math.ceil(length[i] / _STEP) + 1)[1:-1]:
                pts.append(v[i] + t * edge[i])
                angles.append(heading[i])
        self.p, a = np.array(pts), np.array(angles)
        if clockwise:
            self.p, a = self.p[::-1], a[::-1]
        self.n = np.column_stack([np.cos(a), np.sin(a)])
        self.size = len(self.p)

    def points(self, idx, offsets) -> np.ndarray:
        idx = np.asarray(idx) % self.size
        return self.p[idx] + self.n[idx] * np.asarray(offsets)[:, None]

    def polygon(self, offsets):
        # a road wedge at a sharp corner may touch the base in one point only, giving a MultiPolygon
        poly = Polygon(self.points(np.arange(self.size), offsets))
        return poly if poly.is_valid else poly.buffer(0)

    def cast(self, poly: Polygon) -> np.ndarray:
        """Farthest offset along each ray that is still on the polygon outline."""
        x0, y0, x1, y1 = poly.bounds
        reach = np.full(self.size, math.hypot(x1 - x0, y1 - y0) + 1)
        shapely.prepare(poly)
        lines = shapely.linestrings(np.stack([self.p, self.points(np.arange(self.size), reach)], axis=1))
        xy, idx = shapely.get_coordinates(shapely.intersection(lines, poly), return_index=True)
        out = np.zeros(self.size)
        np.maximum.at(out, idx, ((xy - self.p[idx]) * self.n[idx]).sum(axis=1))
        return out

    def taper(self, offsets: np.ndarray) -> np.ndarray:
        """Widen gradually ahead of an outward step, so the road never meets it abruptly."""
        d = offsets.copy()
        for k in range(2 * self.size - 1, -1, -1):
            j, nxt = k % self.size, (k + 1) % self.size
            gap = math.dist(self.p[j], self.p[nxt])
            turn = math.acos(max(-1.0, min(1.0, float(self.n[j] @ self.n[nxt]))))
            d[j] = max(d[j], d[nxt] - _TAPER * (gap + d[nxt] * turn))
        return d


def _single(geom) -> Polygon:
    if geom.geom_type != "Polygon":
        raise ValueError("the outline broke into pieces; use a larger or simpler base")
    return Polygon(geom.exterior)


def _cumlen(xy: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])


def _advance(rays: _Rays, start: int, target: float, offsets_at) -> tuple[np.ndarray, np.ndarray]:
    """Take rays from start until the centreline is at least target long. offsets_at(idx, t) gives
    centreline offsets for progress t = 0..1. Returns (ray indices, cumulative length)."""
    for count in range(2, rays.size):
        idx = np.arange(start, start + count)
        t = np.linspace(0, 1, count)
        for _ in range(3):
            length = _cumlen(rays.points(idx, offsets_at(idx, t)))
            if length[-1] < target * 0.9:
                break
            t = length / length[-1]
        if length[-1] >= target:
            return idx, length
    raise ValueError("the ramp needs more than one lap within a single bench; "
                     "use a larger base, lower benches or a steeper grade")


def _narrowest(inner: list, outer: list, width: float) -> float:
    """Smallest distance between the road edges, ignoring other laps of the ramp."""
    a, b = (np.array(line)[:, :2] for line in (inner, outer))
    reach = math.ceil(2 * width / _STEP)
    near = np.clip(np.arange(len(a))[:, None] + np.arange(-reach, reach + 1), 0, len(a) - 1)
    return float(min(shapely.distance(shapely.points(p), shapely.linestrings(q[near])).min()
                     for p, q in ((a, b), (b, a))))


def design(base: Polygon, base_z: float, bench_height: float, face: float, berm: float, benches: int,
           grade_pct: float, start_xy: list[float], clockwise: bool, landing: float | None, width: float):
    """Returns (list of (toe, crest, volume, section), ramp inner xyz, ramp outer xyz, info).
    landing None picks a length that is enough to step over the berm."""
    length = max(width, berm / _JOG) if landing is None else landing
    for _ in range(10):
        try:
            result = _fit_width(base, base_z, bench_height, face, berm, benches, grade_pct, start_xy,
                                clockwise, length, width=width)
            result[3]["landing_m"] = round(length, 1)
            return result
        except _ShortLanding:
            if landing is not None:
                raise
            length *= 1.1
    raise ValueError("no landing length found that crosses the berm; use a narrower berm or a larger base")


def _fit_width(*args, width: float):
    # The road is laid out along the rays; where the wall runs askew to them it is narrower than
    # that, so widen the layout until the narrowest spot has the requested width.
    road = width
    for _ in range(8):
        result = _build(*args, width=width, road=road)
        narrowest = _narrowest(result[1], result[2], width)
        if narrowest >= width - 0.01:
            result[3]["narrowest_width_m"] = round(narrowest, 2)
            return result
        road *= width / narrowest
    raise ValueError("could not keep the requested ramp width; use a larger or simpler base")


def _build(base: Polygon, base_z: float, bench_height: float, face: float, berm: float, benches: int,
           grade_pct: float, start_xy: list[float], clockwise: bool, landing: float,
           width: float, road: float):
    rays = _Rays(base, clockwise, width)
    size = rays.size
    near = np.hypot(*(rays.p - np.array(start_xy[:2], dtype=float)).T)
    at = np.flatnonzero(near <= near.min() + 1e-9)
    # a corner owns a run of rays: take the last one in travel direction
    begin = int(next(i for i in at if (i + 1) % size not in at))

    core = full = np.zeros(size)
    prev_inner = None
    out, inner_xyz, outer_xyz = [], [], []
    road_length = landing_length = 0.0
    for i in range(benches):
        z = base_z + i * bench_height
        land, land_len = _advance(rays, begin, landing, lambda idx, t: core[idx % size] + road / 2)
        start = int(land[-1])
        if np.any((full - core)[np.arange(start, start + 3) % size] > 0.01):
            raise _ShortLanding("ramp_landing is too short to cross the berm here; increase it")
        shift = 0.0 if prev_inner is None else core[begin % size] - prev_inner
        if abs(shift) > _JOG * land_len[-1] + 1e-6:
            raise _ShortLanding(f"the road shifts {shift:.1f} m sideways on a landing; "
                             f"ramp_landing must be at least {abs(shift) / _JOG:.0f} m")
        climb, climb_len = _advance(rays, start, bench_height * 100 / grade_pct,
                                    lambda idx, t: core[idx % size] + face * t + road / 2)
        if len(land) + len(climb) >= size:
            raise ValueError("the ramp laps itself within a single bench; "
                             "use a larger base, lower benches or a steeper grade")
        t = climb_len / climb_len[-1]

        toe_d = full.copy()
        k = land % size
        toe_d[k] = np.maximum(toe_d[k], core[k] + road)
        toe = _single(rays.polygon(toe_d))

        def section(frac: float, toe=toe, core=core, climb=climb, t=t) -> Polygon:
            """Excavated outline at a fraction of the bench height."""
            grown = toe.buffer(face * frac, quad_segs=32) if face * frac > 0 else toe
            d = np.zeros(size)
            k = climb[t <= frac + 1e-12] % size
            d[k] = core[k] + face * frac + road
            return _single(shapely.union(grown, rays.polygon(d)))

        areas = [section(k / _SLICES).area for k in range(_SLICES + 1)]
        volume = bench_height / (3 * _SLICES) * (
            areas[0] + 4 * sum(areas[1:-1:2]) + 2 * sum(areas[2:-1:2]) + areas[-1])
        crest = section(1.0)
        out.append((toe, crest, volume, section))

        inner = core[land % size] - shift * (1 - land_len / land_len[-1])
        for dst, d in ((inner_xyz, inner), (outer_xyz, inner + road)):
            dst += [(x, y, z) for x, y in rays.points(land, d)]
        inner = core[climb % size] + face * t
        for dst, d in ((inner_xyz, inner), (outer_xyz, inner + road)):
            dst += [(x, y, z + bench_height * f) for (x, y), f in zip(rays.points(climb, d), t)]
        road_length += climb_len[-1]
        landing_length += land_len[-1]

        begin, prev_inner = int(climb[-1]), float(inner[-1])
        if i + 1 < benches:
            full = rays.taper(rays.cast(crest.buffer(berm, quad_segs=32) if berm > 0 else crest))
            # just past the road exit the wall still bulges out; the road follows the wall beneath
            plain = toe.buffer(face + berm, quad_segs=32) if face + berm > 0 else toe
            beneath = rays.taper(rays.cast(plain))
            core = full.copy()
            for j in range(begin, begin + size):
                if j > begin and full[j % size] - beneath[j % size] <= 0.01:
                    break
                core[j % size] = beneath[j % size]

    height = benches * bench_height
    run = rays.cast(out[-1][1]) - rays.cast(out[0][0])
    slopes = np.degrees(np.arctan2(height, run))
    a, b = inner_xyz[-1], outer_xyz[-1]
    info = {
        "width_m": width, "max_grade_pct": grade_pct,
        "road_length_m": round(road_length, 1), "landing_length_m": round(landing_length, 1),
        "average_grade_pct_incl_landings": round(100 * height / (road_length + landing_length), 2),
        "direction_up": "clockwise" if clockwise else "counterclockwise",
        "exit_xyz": [round((p + q) / 2, 2) for p, q in zip(a, b)],
        "steepest_overall_slope_deg": round(float(slopes.max()), 2),
        "flattest_overall_slope_deg": round(float(slopes.min()), 2),
    }
    return out, inner_xyz, outer_xyz, info
