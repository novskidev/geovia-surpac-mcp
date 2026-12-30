"""Ground surface from .str points (Delaunay triangles) and the part of a pit that lies below it."""

from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import MultiPoint, Polygon

_DZ = 0.5            # largest slice thickness, m
_STEP = 0.2          # largest sideways step between slices, m
_MAX_SLICES = 600
_MIN_LINE = 0.5      # drop shorter leftovers of clipped strings, m


class NothingToCut(ValueError):
    pass


class NotReached(ValueError):
    """The design ends before the ground does."""

    def __init__(self, message: str, level: float, benches: int):
        super().__init__(message)
        self.level, self.benches = level, benches


class Topo:
    def __init__(self, segments: list[dict]):
        heights: dict[tuple, list] = {}
        for s in segments:
            for p in s["points"]:
                if not all(math.isfinite(p[k]) for k in "xyz"):
                    raise ValueError("topography contains non-finite coordinates")
                heights.setdefault((p["x"], p["y"]), []).append(p["z"])
        self.conflicts = sum(max(z) - min(z) > 0.01 for z in heights.values())
        self.count = len(heights)
        tris = [] if self.count < 3 else [
            g for g in shapely.delaunay_triangles(MultiPoint(list(heights))).geoms if g.area > 1e-6]
        if not tris:
            raise ValueError("topography needs at least 3 points that are not on one line")
        z = {k: sum(v) / len(v) for k, v in heights.items()}
        # sorted corners: neighbours then interpolate a shared edge identically
        corners = [sorted(g.exterior.coords[:3]) for g in tris]
        self.tri = np.array([[(x, y, z[x, y]) for x, y in c] for c in corners])
        self.hull = shapely.convex_hull(MultiPoint(list(heights)))
        self._index()

    def _index(self) -> None:
        self.geoms = shapely.polygons(self.tri[:, :, :2])
        self.tree = shapely.STRtree(self.geoms)

    def crop(self, area: Polygon) -> None:
        keep = np.sort(self.tree.query(area, predicate="intersects"))
        if not len(keep):
            raise ValueError("topography does not cover the design")
        self.tri = self.tri[keep]
        self._index()

    def ground(self, xy) -> np.ndarray:
        """Ground elevation at points; outside the triangles the nearest one is extended."""
        xy = np.asarray(xy, dtype=float)[:, :2]
        idx = self.tree.query_nearest(shapely.points(xy), all_matches=False)[1]
        a, b, c = (self.tri[idx, k] for k in range(3))
        u, v, w = b - a, c - a, xy - a[:, :2]
        det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        s = (w[:, 0] * v[:, 1] - w[:, 1] * v[:, 0]) / det
        t = (u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]) / det
        return a[:, 2] + s * u[:, 2] + t * v[:, 2]

    def above(self, z: float, inclusive: bool = False):
        """Plan area where the ground is higher than z (or level with it, if inclusive)."""
        f = self.tri[:, :, 2] - z
        inside = f >= 0 if inclusive else f > 0
        full = inside.all(axis=1)
        parts = list(self.geoms[full])
        for i in np.flatnonzero(inside.any(axis=1) & ~full):
            pts = []
            for j, k in ((0, 1), (1, 2), (2, 0)):
                if inside[i, j]:
                    pts.append(self.tri[i, j, :2])
                if inside[i, j] != inside[i, k]:
                    lo, hi = min(j, k), max(j, k)
                    r = f[i, lo] / (f[i, lo] - f[i, hi])
                    pts.append(self.tri[i, lo, :2] + r * (self.tri[i, hi, :2] - self.tri[i, lo, :2]))
            if len(pts) >= 3:
                parts.append(Polygon(pts))
        return shapely.union_all(parts)


def _polygons(geom) -> list[Polygon]:
    return [g for g in shapely.get_parts(geom, return_index=False) if g.geom_type == "Polygon" and g.area > 0] \
        if geom.geom_type != "GeometryCollection" else [p for g in geom.geoms for p in _polygons(g)]


def _clip_rings(poly: Polygon, region) -> list[list[tuple]]:
    out = []
    for ring in (poly.exterior, *poly.interiors):
        cut = shapely.line_merge(shapely.union_all(
            [g for g in shapely.get_parts(ring.intersection(region)) if g.length > 0]))
        out += [list(g.coords) for g in shapely.get_parts(cut) if g.length >= _MIN_LINE]
    return out


def cut(topo: Topo, shells: list[tuple], bench_height: float, face: float, base: Polygon):
    """shells: per bench (toe_z, toe, crest, section), section(f) being the outline at a fraction f
    of the bench height. face: horizontal width of a bench face. Returns (per bench dicts, daylight rings xyz, info, warnings)."""
    top_z = shells[-1][0] + bench_height
    topo.crop(shells[-1][2].buffer(1))
    dz = min(_DZ, _STEP * bench_height / face) if face > 0 else _DZ
    dz = max(dz, bench_height * len(shells) / _MAX_SLICES)
    n = math.ceil(bench_height / dz)
    dz = bench_height / n

    slices, ends = [], []
    for z, toe, crest, section in shells:
        # midpoints for the volume; toe and crest level only complete the footprint
        slices.append([section((k + 0.5) / n).intersection(topo.above(z + (k + 0.5) * dz)) for k in range(n)])
        ends.append((topo.above(z), topo.above(z + bench_height, inclusive=True)))
    pieces = [g for row in slices for g in row]
    for (_, toe, crest, _), (low, high) in zip(shells, ends):
        pieces += [toe.intersection(low), crest.intersection(high)]
    everything = _polygons(shapely.union_all(pieces))
    # a hill behind the daylight line is not part of this pit
    kept = [g for g in everything if g.intersection(base).area > 0]
    if not kept:
        raise NothingToCut("the pit base is not below the ground surface")
    pit = shapely.union_all(kept)

    unfinished = pit.intersection(shells[-1][2]).intersection(topo.above(top_z + 0.001))
    if unfinished.area > 0.01:
        high = topo.tri[topo.tree.query(unfinished, predicate="intersects"), :, 2].max()
        need = max(len(shells) + 1, math.ceil((high - shells[0][0]) / bench_height))
        raise NotReached(f"the pit stops at Z {top_z:g}, below ground that reaches about {high:.1f}; "
                         f"try {need} benches or more", float(high), need)
    if not topo.hull.buffer(-0.01).contains(pit):
        raise ValueError("the design runs past the edge of the topography; supply a larger survey area")

    near = pit.buffer(0.05)
    rows = []
    for (z, toe, crest, _), (low, high), row in zip(shells, ends, slices):
        low, high = low.intersection(near), high.intersection(near)
        rows.append({"volume": dz * sum(g.intersection(pit).area for g in row),
                     "toe_area": toe.intersection(low).area, "crest_area": crest.intersection(high).area,
                     "toe": _clip_rings(toe, low), "crest": _clip_rings(crest, high)})

    rings = []
    # the slices leave a staircase where the ground crosses a face
    for g in _polygons(pit.simplify(max(_STEP, 1.1 * face * dz / bench_height))):
        for ring in (g.exterior, *g.interiors):
            xy = np.array(ring.segmentize(5).coords)
            rings.append([(x, y, z) for (x, y), z in zip(xy, topo.ground(xy))])
    used = topo.tri[topo.tree.query(pit, predicate="intersects")]
    rim = [p[2] for r in rings for p in r]
    info = {"points": topo.count, "daylight_area_m2": round(pit.area, 1),
            "daylight_z_min": round(min(rim), 2), "daylight_z_max": round(max(rim), 2),
            "longest_triangle_edge_m": round(float(
                np.hypot(*np.moveaxis(used - np.roll(used, 1, axis=1), 2, 0)[:2]).max()), 1)}
    warnings = ["Ground is a plain triangulation of the topography points, without breaklines. "
                "Slope angles are for the full design height, not for where the wall meets the ground."]
    if topo.conflicts:
        warnings.append(f"{topo.conflicts} topography locations have several elevations; the mean was used.")
    if len(everything) > len(kept):
        warnings.append("Separate areas beyond the daylight line were left out.")
    if base.difference(topo.above(shells[0][0])).area > 0.01:
        warnings.append("Part of the base polygon is already past the ground surface.")
    return rows, rings, info, warnings


def trim_ramp(topo: Topo, inner: list, outer: list) -> tuple[list, list, dict, list[str]]:
    """End the ramp where its centreline reaches the ground."""
    a, b = np.array(inner), np.array(outer)
    mid = (a + b) / 2
    f = topo.ground(mid) - mid[:, 2]
    if f[0] <= 0:
        raise ValueError("the ramp start is already past the ground surface")
    out = np.flatnonzero(f <= 0)
    if not len(out):
        raise ValueError("the ramp does not reach the ground surface; add benches or lifts")
    k = int(out[0])
    r = f[k - 1] / (f[k - 1] - f[k])
    a, b = (np.vstack([q[:k], q[k - 1] + r * (q[k] - q[k - 1])]) for q in (a, b))
    mid = (a + b) / 2
    fill = max(float((q[:, 2] - topo.ground(q)).max()) for q in (a, b))
    info = {"length_to_exit_m": round(float(np.hypot(*np.diff(mid[:, :2], axis=0).T).sum()), 1),
            "exit_xyz": [round(float(v), 2) for v in mid[-1]]}
    warnings = ["Faces past the ramp exit still leave room for the ramp, so the volume is on the high side."]
    if fill > 0.5:
        warnings.append(f"A ramp edge is up to {fill:.1f} m past the ground surface before the exit; "
                        "it needs local fill (pit) or cut (dump).")
    return [tuple(map(float, p)) for p in a], [tuple(map(float, p)) for p in b], info, warnings
