"""Block grade estimation: ordinary block kriging with inverse distance and nearest neighbour as checks."""

from __future__ import annotations

import csv
import io
import math
from html import escape

import numpy as np
import shapely

import surpac_drill as drill
import surpac_vario as vario

MAX_BLOCKS = 200_000
_CV_POINTS = 2000


class Model:
    """Nugget plus one spherical structure. Coordinates are scaled so that every range becomes 1."""

    def __init__(self, nugget: float, partial_sill: float, ranges: list, major: list, semi: list):
        if len(ranges) != 3 or len(major) != 2 or len(semi) != 2:
            raise ValueError("need ranges [major, semi, minor] and two directions [azimuth, dip]")
        if not all(math.isfinite(v) for v in (nugget, partial_sill, *ranges, *major, *semi)):
            raise ValueError("the variogram model must contain finite numbers")
        if nugget < 0 or partial_sill <= 0 or min(ranges) <= 0:
            raise ValueError("need nugget >= 0, partial_sill > 0 and ranges > 0")
        a, b = (np.array(drill._direction(*d)) for d in (major, semi))
        if abs(a @ b) > 0.02:
            raise ValueError(f"major and semi directions must be perpendicular; the angle is "
                             f"{math.degrees(math.acos(min(1, abs(a @ b)))):.1f} degrees")
        b = b - (a @ b) * a
        b /= np.linalg.norm(b)
        self.scale = np.array([a, b, np.cross(a, b)]) / np.array(ranges, dtype=float)[:, None]
        self.nugget, self.sill = float(nugget), float(partial_sill)

    def to_unit(self, xyz: np.ndarray) -> np.ndarray:
        return xyz @ self.scale.T

    def cov(self, h: np.ndarray) -> np.ndarray:
        return self.sill * (1 - vario.spherical(h, 1.0))


def _select(targets: np.ndarray, points: np.ndarray, hole: np.ndarray, radius: float, least: int, most: int,
            per_hole: int, own_hole: np.ndarray | None = None) -> list:
    """Per target (sample indices nearest first, distances) or None if there are too few."""
    out = []
    step = max(1, 2_000_000 // len(points))
    for s in range(0, len(targets), step):
        part = targets[s:s + step]
        dist = np.sqrt(((part[:, None] - points[None]) ** 2).sum(axis=2))
        for i, d in enumerate(dist):
            ok = d <= radius
            if own_hole is not None:
                ok &= hole != own_hole[s + i]
            idx = np.flatnonzero(ok)
            idx = idx[np.argsort(d[idx], kind="stable")]
            h = hole[idx]
            order = np.argsort(h, kind="stable")
            first = np.r_[True, h[order][1:] != h[order][:-1]] if len(h) else np.zeros(0, dtype=bool)
            start = np.maximum.accumulate(np.where(first, np.arange(len(h)), 0))
            rank = np.empty(len(h), dtype=int)
            rank[order] = np.arange(len(h)) - start
            idx = idx[rank < per_hole][:most]
            out.append((idx, d[idx]) if len(idx) >= least else None)
    return out


def _krige(model: Model, targets: np.ndarray, offsets: np.ndarray, own_cov: float, points: np.ndarray,
           value: np.ndarray, chosen: list) -> np.ndarray:
    """Ordinary kriging of the mean over offsets around each target.
    Returns rows (estimate, kriging variance, slope of regression), nan where nothing was chosen."""
    out = np.full((len(targets), 3), np.nan)
    groups: dict[int, list[int]] = {}
    for i, c in enumerate(chosen):
        if c is not None:
            groups.setdefault(len(c[0]), []).append(i)
    for n, members in groups.items():
        for s in range(0, len(members), 1000):
            rows = np.array(members[s:s + 1000])
            idx = np.array([chosen[i][0] for i in rows])
            p = points[idx]
            a = np.ones((len(rows), n + 1, n + 1))
            a[:, n, n] = 0
            a[:, :n, :n] = model.cov(np.sqrt(((p[:, :, None] - p[:, None]) ** 2).sum(axis=3)))
            k = np.arange(n)
            a[:, k, k] += model.nugget + 1e-9 * model.sill
            spots = targets[rows][:, None] + offsets[None]
            b = np.ones((len(rows), n + 1))
            b[:, :n] = model.cov(np.sqrt(((p[:, :, None] - spots[:, None]) ** 2).sum(axis=3))).mean(axis=2)
            w = np.linalg.solve(a, b[:, :, None])[:, :, 0]
            weights, mu = w[:, :n], w[:, n]
            shared = (weights * b[:, :n]).sum(axis=1)
            spread = shared - mu  # variance of the estimate
            out[rows, 0] = (weights * value[idx]).sum(axis=1)
            out[rows, 1] = own_cov - shared - mu
            out[rows, 2] = np.divide(shared, spread, out=np.full(len(rows), np.nan), where=spread > 1e-12)
    return out


def _merge_same_place(xyz, value, hole):
    _, first, inverse = np.unique(np.round(xyz, 4), axis=0, return_index=True, return_inverse=True)
    inverse = inverse.ravel()
    mean = np.bincount(inverse, value) / np.bincount(inverse)
    return xyz[first], mean, hole[first], len(value) - len(first)


def cross_validate(model: Model, xyz, value, hole, radius, least, most, per_hole) -> dict | None:
    """Estimate composites from the other holes only."""
    pick = np.arange(len(value))
    if len(pick) > _CV_POINTS:
        pick = np.sort(np.random.default_rng(1).choice(pick, _CV_POINTS, replace=False))
    u = model.to_unit(xyz)
    chosen = _select(u[pick], u, hole, radius, least, most, per_hole, hole[pick])
    r = _krige(model, u[pick], np.zeros((1, 3)), model.nugget + model.sill, u, value, chosen)
    done = ~np.isnan(r[:, 0])
    if done.sum() < 10:
        return None
    true, est, var = value[pick][done], r[done, 0], r[done, 1]
    err = est - true
    vary = est.std() > 1e-9 and true.std() > 1e-9
    return {"method": "each composite estimated without its own hole", "composites": int(done.sum()),
            "not_estimated": int((~done).sum()), "mean_true": float(true.mean()), "mean_estimate": float(est.mean()),
            "rmse": float(np.sqrt((err ** 2).mean())),
            "correlation": float(np.corrcoef(est, true)[0, 1]) if vary else None,
            "slope_true_on_estimate": float(np.cov(est, true, bias=True)[0, 1] / est.var()) if vary else None,
            "squared_error_to_kriging_variance": float((err ** 2 / var).mean())}


def _swaths(centres, size, results: dict, xyz, value) -> dict:
    out = {}
    for axis, name in enumerate(("easting", "northing", "elevation")):
        lo, hi = centres[:, axis].min() - size[axis] / 2, centres[:, axis].max() + size[axis] / 2
        n = round((hi - lo) / size[axis])
        width = size[axis] * max(1, math.ceil(n / 25))
        slices = max(1, math.ceil((hi - lo) / width - 1e-9))
        b = np.clip(((centres[:, axis] - lo) / width).astype(int), 0, slices - 1)
        c = np.floor((xyz[:, axis] - lo) / width).astype(int)
        rows = []
        for k in range(slices):
            m = b == k
            if m.any():
                v = value[c == k]
                rows.append({"at": lo + (k + 0.5) * width, "blocks": int(m.sum()),
                             **{key: float(r[m].mean()) for key, r in results.items()},
                             "composites": float(v.mean()) if len(v) else None})
        out[name] = rows
    return out


def swath_svg(swaths: dict, title: str) -> str:
    colours = {"ok": "#c00", "idw": "#090", "nn": "#05a", "composites": "#999"}
    names = {"ok": "kriging", "idw": "inverse distance", "nn": "nearest neighbour", "composites": "composites"}
    w, h = 720, 210
    top = 1.1 * max(r[k] for rows in swaths.values() for r in rows for k in colours if r[k] is not None) or 1
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{3 * h + 60}" font-family="sans-serif" '
           'font-size="11">', '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="12" y="22" font-size="15">{escape(title)}</text>']
    for i, (k, c) in enumerate(colours.items()):
        out.append(f'<path d="M{12 + i * 150},38h20" stroke="{c}" stroke-width="2"/>'
                   f'<text x="{38 + i * 150}" y="42">{names[k]}</text>')
    out.append('<text x="612" y="42" fill="#555">bars: blocks</text>')
    for i, (name, rows) in enumerate(swaths.items()):
        x0, y0, pw, ph = 55, 72 + i * h, w - 75, h - 60
        lo, hi = rows[0]["at"], rows[-1]["at"]
        most = max(r["blocks"] for r in rows)
        px = lambda v: x0 + 10 + (pw - 20) * (0.5 if hi == lo else (v - lo) / (hi - lo))  # noqa: E731, B023
        py = lambda v: y0 + ph * (1 - v / top)  # noqa: E731, B023
        out.append(f'<text x="{x0}" y="{y0 - 6}" font-weight="bold">{name}</text>')
        for r in rows:
            bar = ph * 0.35 * r["blocks"] / most
            out.append(f'<rect x="{px(r["at"]) - 4:.1f}" y="{y0 + ph - bar:.1f}" width="8" height="{bar:.1f}" '
                       'fill="#e4e4e4"/>')
        out.append(f'<path d="M{x0},{y0}V{y0 + ph}H{x0 + pw}" fill="none" stroke="#333"/>')
        for f in (0, 0.5, 1):
            out.append(f'<text x="{x0 - 4}" y="{py(top * f) + 4:.1f}" text-anchor="end">{top * f:.3g}</text>')
        for r in (rows[0], rows[len(rows) // 2], rows[-1]):
            out.append(f'<text x="{px(r["at"]):.1f}" y="{y0 + ph + 14}" text-anchor="middle">{r["at"]:.0f}</text>')
        for k, c in reversed(colours.items()):
            pts = " ".join(f"{px(r['at']):.1f},{py(r[k]):.1f}" for r in rows if r[k] is not None)
            out.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="1.6"/>')
    return "\n".join(out + ["</svg>\n"])


def _grid(xyz, size, origin, counts, boundary, z_min, z_max):
    if (origin is None) != (counts is None):
        raise ValueError("give both origin and counts, or neither")
    if origin is None:
        origin = np.floor(xyz.min(axis=0) / size) * size
        counts = np.maximum(1, np.ceil((xyz.max(axis=0) - origin) / size - 1e-9)).astype(int)
    else:
        if len(origin) != 3 or len(counts) != 3 or not all(map(math.isfinite, origin)) or min(counts) < 1:
            raise ValueError("origin must be [x, y, z] of the lower south-west corner, counts [nx, ny, nz] >= 1")
        origin, counts = np.array(origin, dtype=float), np.array(counts, dtype=int)
    total = math.prod(int(c) for c in counts)
    if total > 20 * MAX_BLOCKS:
        raise ValueError(f"the grid has {total:,} blocks; use larger blocks or a smaller area")
    axes = [origin[k] + (np.arange(counts[k]) + 0.5) * size[k] for k in range(3)]
    centres = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    keep = np.ones(len(centres), dtype=bool)
    if z_min is not None:
        keep &= centres[:, 2] >= z_min
    if z_max is not None:
        keep &= centres[:, 2] <= z_max
    if boundary is not None:
        shapely.prepare(boundary)
        keep &= shapely.contains_xy(boundary, centres[:, 0], centres[:, 1])
    centres = centres[keep]
    if not len(centres):
        raise ValueError("no blocks inside the limits")
    if len(centres) > MAX_BLOCKS:
        raise ValueError(f"{len(centres):,} blocks to estimate, the limit is {MAX_BLOCKS:,}; "
                         "use larger blocks or a smaller area")
    return centres, origin, counts


def boundary_from_segments(segments: list[dict]):
    """Plan area covered by the closed segments of a .str file."""
    rings = [[(p["x"], p["y"]) for p in s["points"]] for s in segments if len(s["points"]) > 3]
    polygons = [shapely.Polygon(r) for r in rings if r[0] == r[-1]]
    if not polygons or not all(p.is_valid for p in polygons):
        raise ValueError("the boundary file needs closed strings that do not cross themselves")
    return shapely.union_all(polygons)


def estimate(db: dict, model: Model, block_size: list, search: list, least: int, most: int, per_hole: int,
             discretisation: list, idw_power: float, origin=None, counts=None, boundary=None,
             z_min=None, z_max=None) -> tuple[dict, dict, dict, list[str]]:
    """db: xyz, value, hole. Returns (block columns, validation report, swaths, warnings)."""
    size = np.array(block_size, dtype=float)
    if size.shape != (3,) or not np.isfinite(size).all() or size.min() <= 0:
        raise ValueError("block_size must be [x, y, z] > 0")
    if len(discretisation) != 3 or not all(1 <= d <= 10 for d in discretisation):
        raise ValueError("discretisation must be [nx, ny, nz], each 1 to 10")
    if not 1 <= per_hole <= most or not 1 <= least <= most <= 100:
        raise ValueError("need 1 <= min_samples <= max_samples <= 100 and 1 <= max_per_hole <= max_samples")
    if not 1 <= len(search) <= 4 or min(search) <= 0 or not all(map(math.isfinite, search)) or \
            list(search) != sorted(set(search)):
        raise ValueError("search_passes must be 1 to 4 increasing factors > 0")
    if not 0 < idw_power <= 10:
        raise ValueError("idw_power must be above 0 and at most 10")
    warnings = []
    centre = db["xyz"].mean(axis=0)
    xyz, value, hole, merged = _merge_same_place(db["xyz"], db["value"], db["hole"])
    if merged:
        warnings.append(f"{merged} composites share a location with another; their mean was used.")
    if len(value) < least:
        raise ValueError(f"only {len(value)} composites, fewer than min_samples")
    centres, origin, counts = _grid(xyz, size, origin, counts, boundary, z_min, z_max)

    parts = [(np.arange(n) + 0.5) / n - 0.5 for n in discretisation]
    offsets = model.to_unit(np.stack(np.meshgrid(*parts, indexing="ij"), axis=-1).reshape(-1, 3) * size)
    inside = float(model.cov(np.sqrt(((offsets[:, None] - offsets[None]) ** 2).sum(axis=2))).mean())
    points, targets = model.to_unit(xyz - centre), model.to_unit(centres - centre)
    chosen: list = [None] * len(targets)
    used = np.zeros(len(targets), dtype=int)
    for n, factor in enumerate(search, 1):
        todo = np.flatnonzero(used == 0)
        if len(todo):
            for i, c in zip(todo, _select(targets[todo], points, hole, factor, least, most, per_hole)):
                if c is not None:
                    chosen[i], used[i] = c, n
    done = np.flatnonzero(used)
    if not len(done):
        raise ValueError("no block found enough samples; use longer search_passes or lower min_samples")
    chosen = [chosen[i] for i in done]
    k = _krige(model, targets[done], offsets, inside, points, value, chosen)
    negative = int((k[:, 0] < 0).sum())
    if negative:
        warnings.append(f"{negative} blocks had a negative kriged grade and were set to 0.")
    idw = []
    for idx, d in chosen:
        w = 1 / np.maximum(d, 1e-6) ** idw_power
        idw.append((w * value[idx]).sum() / w.sum())
    blocks = {"xyz": centres[done], "ok": np.maximum(k[:, 0], 0), "idw": np.array(idw),
              "nn": np.array([value[c[0][0]] for c in chosen]), "variance": k[:, 1], "slope": k[:, 2],
              "samples": np.array([len(c[0]) for c in chosen]),
              "holes": np.array([len(np.unique(hole[c[0]])) for c in chosen]), "pass": used[done]}

    results = {n: blocks[n] for n in ("ok", "idw", "nn")}
    means = {n: float(v.mean()) for n, v in results.items()}
    bias = 100 * (means["ok"] / means["nn"] - 1) if means["nn"] else None
    cv = cross_validate(model, xyz, value, hole, search[-1], least, most, per_hole)
    report = {
        "grid": {"origin_lower_corner": origin.tolist(), "counts": [int(c) for c in counts],
                 "block_size": size.tolist()},
        "blocks_considered": len(centres), "blocks_estimated": len(done),
        "blocks_per_pass": {f"{f:g} x range": int((used == n).sum()) for n, f in enumerate(search, 1)},
        "mean_grade": {"composites": float(value.mean()), "kriging": means["ok"], "inverse_distance": means["idw"],
                       "nearest_neighbour": means["nn"]},
        "kriging_vs_nearest_neighbour_pct": bias,
        "variance": {"composites": float(value.var()), "kriging": float(blocks["ok"].var()),
                     "expected_of_true_blocks": inside},
        "slope_of_regression": {"median": float(np.nanmedian(blocks["slope"])),
                                "blocks_below_0.8_pct": float(100 * (blocks["slope"] < 0.8).mean())},
        "cross_validation": cv}
    if len(done) < len(centres):
        warnings.append(f"{len(centres) - len(done)} blocks had too few samples and are not in the output.")
    if bias is not None and abs(bias) > 5:
        warnings.append(f"The kriged mean differs {bias:+.1f} % from nearest neighbour (rule of thumb: within 5 %). "
                        "Check the swath plot, search and model.")
    if (blocks["slope"] < 0.8).mean() > 0.5:
        warnings.append("More than half of the blocks have a slope of regression below 0.8: high grades are likely "
                        "overestimated and low grades underestimated. Try more samples or larger blocks.")
    if cv is None:
        warnings.append("Cross-validation was not possible with these search settings.")
    elif not 0.7 <= cv["squared_error_to_kriging_variance"] <= 1.4:
        warnings.append(f"Cross-validation errors are {cv['squared_error_to_kriging_variance']:.2f} x the kriging "
                        "variance (should be near 1); check the variogram sill and nugget.")
    if boundary is None:
        warnings.append("No boundary was given: blocks are limited by the grid and search only, not by geology. "
                        "Do not derive tonnage from the number of blocks.")
    return blocks, report, _swaths(centres[done], size, results, xyz, value), warnings


def to_csv(blocks: dict, size: list, grade: str, domain: str | None) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["x", "y", "z", "dx", "dy", "dz", *(["domain"] if domain is not None else []), f"{grade}_ok",
                f"{grade}_idw", f"{grade}_nn", "kriging_variance", "slope", "samples", "holes", "pass"])
    fixed = [f"{s:g}" for s in size]
    for i, p in enumerate(blocks["xyz"]):
        w.writerow([*(f"{v:.3f}" for v in p), *fixed, *([domain] if domain is not None else []),
                    *(f"{blocks[k][i]:.6g}" for k in ("ok", "idw", "nn", "variance")),
                    "" if math.isnan(blocks["slope"][i]) else f"{blocks['slope'][i]:.4f}",
                    *(int(blocks[k][i]) for k in ("samples", "holes", "pass"))])
    return buf.getvalue().encode("utf-8")
