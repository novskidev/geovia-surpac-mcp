"""Grade statistics, top-cut candidates and variograms of composites, with a proposed spherical model."""

from __future__ import annotations

import math
from html import escape

import numpy as np

import surpac_drill as drill

MAX_POINTS = 10000
MIN_PAIRS = 30        # lags with fewer pairs are shown but not fitted
_DEFAULT_DIRECTIONS = [[0, 0], [45, 0], [90, 0], [135, 0], [0, -90]]


def load(path: str, grade: str, columns: dict | None = None) -> dict:
    """Composites with a numeric grade: hole, xyz, value and domain arrays (domain None if absent)."""
    rows, c, header = drill._load(path, "composites", columns)
    if grade not in header:
        raise ValueError(f"no column {grade!r}; the file has {header}")
    hole, xyz, value, domain, blank = [], [], [], [], 0
    for r in rows:
        p = [drill._number(r[c[k]]) for k in "xyz"]
        if None in p or not r[c["hole"]]:
            raise ValueError(f"line {r['_line']}: hole or coordinate missing or not a number")
        if r[grade].lower() in drill._BLANK:
            blank += 1
            continue
        v = drill._number(r[grade])
        if v is None or v < 0:
            raise ValueError(f"line {r['_line']}: {grade} = {r[grade]!r} is not a usable grade; "
                             "make composites with surpac_composite_drillholes")
        hole.append(r[c["hole"]])
        xyz.append(p)
        value.append(v)
        domain.append(r[c["domain"]] if "domain" in c else "")
    if not value:
        raise ValueError(f"no {grade} values in the file")
    return {"hole": np.unique(hole, return_inverse=True)[1], "xyz": np.array(xyz, dtype=float),
            "value": np.array(value, dtype=float), "blank": blank, "columns": c,
            "domain": np.array(domain) if "domain" in c else None}


def statistics(v: np.ndarray) -> dict:
    mean, sd = float(v.mean()), float(v.std())
    out = {"count": len(v), "mean": mean, "variance": sd ** 2, "cv": sd / mean if mean else None,
           "min": float(v.min()), "max": float(v.max()),
           "percentiles": {f"p{q:g}": float(np.percentile(v, q)) for q in (25, 50, 75, 90, 95, 97.5, 99)}}
    return _round(out)


def top_cuts(v: np.ndarray) -> dict:
    """Effect of capping at high percentiles."""
    rows = []
    for q in (95, 97.5, 99, 99.5):
        cap = float(np.percentile(v, q))
        c = np.minimum(v, cap)
        if (v > cap).any() and c.mean() > 0:
            rows.append({"percentile": q, "top_cut": cap, "composites_cut": int((v > cap).sum()),
                         "mean_after": float(c.mean()), "metal_removed_pct": 100 * (1 - float(c.mean() / v.mean())),
                         "cv_after": float(c.std() / c.mean())})
    cv = v.std() / v.mean() if v.mean() else 0
    return _round({"candidates": rows, "hint": (
        "CV is above 1.2, so consider a top-cut. Choose it from the histogram and geology, not from this table alone."
        if cv > 1.2 else "CV is not above 1.2 (rule of thumb); a top-cut may not be needed.")})


def _round(x):
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_round(v) for v in x]
    return float(f"{x:.5g}") if isinstance(x, float) else x


def _spacing(xyz: np.ndarray, hole: np.ndarray) -> float | None:
    """Median distance to the nearest composite in another hole."""
    pick = np.linspace(0, len(xyz) - 1, min(len(xyz), 1000)).astype(int)
    near = []
    for i in pick:
        other = hole != hole[i]
        if other.any():
            near.append(np.sqrt(((xyz[other] - xyz[i]) ** 2).sum(axis=1).min()))
    return float(np.median(near)) if near else None


def _downhole_step(xyz: np.ndarray, hole: np.ndarray) -> float | None:
    steps = []
    for h in np.unique(hole):
        p = xyz[hole == h]
        steps += list(np.sqrt((np.diff(p, axis=0) ** 2).sum(axis=1)))
    steps = [s for s in steps if s > 1e-6]
    return float(np.median(steps)) if steps else None


def experimental(xyz: np.ndarray, value: np.ndarray, hole: np.ndarray, series: list[dict]) -> int:
    """Adds "points" [{distance, gamma, pairs}] to each series: {"lag", "lags", "same_hole" or "vector",
    "cos", "bandwidth"}. Returns the number of pairs at the same location."""
    for s in series:
        s["sum"] = np.zeros((3, s["lags"] + 1))
    reach = max(s["lag"] * (s["lags"] + 0.5) for s in series)
    n, same_place = len(value), 0
    step = max(1, 1_000_000 // n)
    for a in range(0, n, step):
        b = min(n, a + step)
        d = xyz[None, a:] - xyz[a:b, None]
        h = np.sqrt((d ** 2).sum(axis=2))
        i, j = np.nonzero(h <= reach)
        keep = j > i  # j counts from a, like i
        i, j = i[keep], j[keep]
        d, h = d[i, j], h[i, j]
        same_place += int((h < 1e-6).sum())
        g = (value[a + i] - value[a + j]) ** 2 / 2
        same = hole[a + i] == hole[a + j]
        for s in series:
            k = np.rint(h / s["lag"]).astype(int)
            m = (k <= s["lags"]) & (h >= 1e-6)
            if s.get("same_hole"):
                m &= same
            if s.get("vector") is not None:
                along = np.abs(d @ s["vector"])
                m &= along >= h * s["cos"] - 1e-9
                if s["bandwidth"] is not None:
                    m &= h ** 2 - along ** 2 <= s["bandwidth"] ** 2 + 1e-9
            for row, w in enumerate((None, h[m], g[m])):
                s["sum"][row] += np.bincount(k[m], w, minlength=s["lags"] + 1)
    for s in series:
        count, dist, gamma = s.pop("sum")
        s["points"] = [{"distance": float(dist[k] / count[k]), "gamma": float(gamma[k] / count[k]),
                        "pairs": int(count[k])} for k in range(len(count)) if count[k]]
    return same_place


def spherical(h, reach):
    r = np.minimum(np.asarray(h, dtype=float) / reach, 1)
    return 1.5 * r - 0.5 * r ** 3


def fit(series: list[dict], variance: float) -> dict | None:
    """One spherical structure: nugget and sill shared by all series, a range for each. Searches a
    full grid, so there are no starting values. Lags weigh pairs / distance, each series the same."""
    data = []
    for s in series:
        p = [q for q in s["points"] if q["pairs"] >= MIN_PAIRS]
        if len(p) < 3:
            continue
        h, g, n = (np.array([q[k] for q in p], dtype=float) for k in ("distance", "gamma", "pairs"))
        w = n / h
        ranges = np.geomspace(h[0], 2 * h[-1], 90)
        data.append((s, g / variance, w / w.sum(), ranges, spherical(h[None, :], ranges[:, None]), h[-1]))
    if not data:
        return None
    best = None
    share = np.linspace(0, 1, 51)
    for sill in np.arange(0.4, 1.8, 0.02):
        cost, picks = 0, []
        for _, g, w, _, shape, _ in data:
            model = sill * (share[:, None, None] + (1 - share[:, None, None]) * shape[None])
            e = ((model - g) ** 2 * w).sum(axis=2)
            picks.append(e.argmin(axis=1))
            cost = cost + e.min(axis=1)
        k = int(cost.argmin())
        if best is None or cost[k] < best[0]:
            best = (cost[k], sill, share[k], [int(p[k]) for p in picks])
    cost, sill, nugget, picks = best
    out = {"type": "spherical, one structure", "nugget": float(nugget * sill * variance),
           "partial_sill": float((1 - nugget) * sill * variance), "total_sill": float(sill * variance),
           "nugget_share_pct": float(100 * nugget), "sill_to_variance": float(sill),
           "fit_error_pct_of_variance": float(100 * math.sqrt(cost / len(data))), "ranges_m": {}, "unreliable": []}
    for (s, _, _, ranges, _, longest), k in zip(data, picks):
        out["ranges_m"][s["name"]] = float(ranges[k])
        if ranges[k] > longest:
            out["unreliable"].append(f"{s['name']}: range is longer than the data shows ({longest:.0f} m)")
        elif ranges[k] <= ranges[0] * 1.001:
            out["unreliable"].append(f"{s['name']}: range is shorter than the first lag")
    if nugget > 0.98:
        out["unreliable"].append("almost pure nugget: no spatial continuity found, the ranges mean nothing")
    return out


def analyse(xyz: np.ndarray, value: np.ndarray, hole: np.ndarray, directions: list | None = None,
            lag: float | None = None, lags: int | None = None, angle_tolerance: float = 22.5,
            bandwidth: float | None = None) -> tuple[list[dict], dict | None, list[str]]:
    """Returns (series with points, model or None, warnings)."""
    if len(value) < 30:
        raise ValueError(f"only {len(value)} composites; a variogram needs at least 30")
    if value.var() < 1e-12:
        raise ValueError("all grades are the same")
    for v in (lag, bandwidth):
        if v is not None and not (math.isfinite(v) and v > 0):
            raise ValueError("lag and bandwidth must be > 0")
    if not 0 < angle_tolerance <= 90:
        raise ValueError("angle_tolerance must be above 0 and at most 90 degrees")
    if lags is not None and not 3 <= lags <= 100:
        raise ValueError("lags must be 3 to 100")
    dirs = _DEFAULT_DIRECTIONS if directions is None else directions
    if not 1 <= len(dirs) <= 12 or any(len(d) != 2 or not all(map(math.isfinite, d)) or not -90 <= d[1] <= 90
                                       for d in dirs):
        raise ValueError("directions must be 1 to 12 pairs [azimuth, dip], dip -90 to 90")
    warnings = []
    if len(value) > MAX_POINTS:
        keep = np.sort(np.random.default_rng(1).choice(len(value), MAX_POINTS, replace=False))
        warnings.append(f"{MAX_POINTS} of {len(value)} composites, picked at random, were used for the variogram.")
        xyz, value, hole = xyz[keep], value[keep], hole[keep]
    xyz = xyz - xyz.mean(axis=0)
    step = _downhole_step(xyz, hole)
    extent = float(np.linalg.norm(np.ptp(xyz, axis=0)))
    if lag is None:
        lag = _spacing(xyz, hole) or step
        if not lag or lag < 1e-3:
            raise ValueError("cannot choose a lag from the data; give lag")
    if lags is None:
        lags = max(4, min(20, int(extent / 2 / lag)))
    series = []
    if step:
        longest = max(np.linalg.norm(np.ptp(xyz[hole == h], axis=0)) for h in np.unique(hole))
        series.append({"name": "downhole", "lag": step, "lags": max(4, min(20, int(longest / 2 / step))),
                       "same_hole": True})
    series.append({"name": "omnidirectional", "lag": lag, "lags": lags})
    for az, dip in dirs:
        series.append({"name": f"azimuth {az:g} dip {dip:g}", "lag": lag, "lags": lags,
                       "vector": np.array(drill._direction(az, dip)),
                       "cos": math.cos(math.radians(angle_tolerance)), "bandwidth": bandwidth})
    same_place = experimental(xyz, value, hole, series)
    if same_place:
        warnings.append(f"{same_place} pairs of composites share the same location and were ignored.")

    omni = next(s for s in series if s["name"] == "omnidirectional")
    usable = [s for s in series if s is not omni and sum(p["pairs"] >= MIN_PAIRS for p in s["points"]) >= 3]
    skipped = [s["name"] for s in series if s is not omni and s not in usable]
    if skipped:
        warnings.append(f"Too few pairs to fit: {', '.join(skipped)}. Try a longer lag or a wider tolerance.")
    if not any(s["name"] != "downhole" for s in usable):
        usable.append(omni)
    model = fit(usable, float(value.var()))
    if "downhole" not in [s["name"] for s in usable]:
        warnings.append("No usable downhole variogram, so the nugget is a guess.")
    ranges = list(model["ranges_m"].values()) if model else []
    if angle_tolerance > 10 and ranges and max(ranges) > 1.5 * min(ranges):
        # simulated 100 x 60 x 20 m ranges came out as 75 x 50 x 20 with 22.5 degrees, 97 x 57 x 20 with 5
        warnings.append(f"Ranges differ by direction, and a {angle_tolerance:g} degree tolerance mixes directions: the "
                        "longest ranges are probably too short. Compare with angle_tolerance 5 to 10 or a "
                        "bandwidth of a few composite lengths, if enough pairs remain.")
    if value.std() > 1.5 * value.mean():
        warnings.append("Very skewed grades: the variogram is dominated by a few high values. Consider a top-cut.")
    return series, model, warnings


def svg(series: list[dict], model: dict | None, variance: float, title: str) -> str:
    """Small panels with experimental points (hollow: too few pairs), model and variance."""
    w, h, cols = 340, 240, 3
    rows = math.ceil(len(series) / cols)
    top = max([variance * 1.2] + [p["gamma"] for s in series for p in s["points"] if p["pairs"] >= MIN_PAIRS]) * 1.1
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{cols * w}" height="{rows * h + 50}" '
           'font-family="sans-serif" font-size="11">', '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="12" y="22" font-size="15">{escape(title)}</text>',
           '<text x="12" y="40" fill="#555">points: experimental with pair counts (hollow: under '
           f'{MIN_PAIRS} pairs), red: proposed model, dashed: variance</text>']
    for i, s in enumerate(series):
        x0, y0 = i % cols * w + 48, i // cols * h + 75
        pw, ph = w - 65, h - 70
        far = s["lag"] * (s["lags"] + 0.5)
        px = lambda d: x0 + pw * d / far  # noqa: E731, B023
        py = lambda g: y0 + ph * (1 - min(g, top) / top)  # noqa: E731, B023
        reach = (model or {"ranges_m": {}})["ranges_m"].get(s["name"])
        label = s["name"] + (f", range {reach:.0f} m" if reach else ", not fitted")
        out.append(f'<text x="{x0}" y="{y0 - 6}" font-weight="bold">{escape(label)}</text>'
                   f'<path d="M{x0},{y0}V{y0 + ph}H{x0 + pw}" fill="none" stroke="#333"/>'
                   f'<path d="M{x0},{py(variance):.1f}H{x0 + pw}" stroke="#888" stroke-dasharray="4 3"/>')
        for f in (0, 0.5, 1):
            out.append(f'<text x="{px(far * f):.1f}" y="{y0 + ph + 14}" text-anchor="middle">{far * f:.0f}</text>'
                       f'<text x="{x0 - 4}" y="{py(top * f) + 4:.1f}" text-anchor="end">{top * f:.3g}</text>')
        if reach:
            d = np.linspace(0, far, 60)
            g = model["nugget"] + model["partial_sill"] * spherical(d, reach)
            line = " ".join(f"{px(a):.1f},{py(b):.1f}" for a, b in zip(d, g))
            out.append(f'<polyline points="{line}" fill="none" stroke="#c00" stroke-width="1.5"/>')
        for p in s["points"]:
            solid = p["pairs"] >= MIN_PAIRS
            out.append(f'<circle cx="{px(p["distance"]):.1f}" cy="{py(p["gamma"]):.1f}" r="3" stroke="#05a" '
                       f'fill="{"#05a" if solid else "white"}"/><text x="{px(p["distance"]):.1f}" '
                       f'y="{py(p["gamma"]) - 6:.1f}" font-size="7" fill="#555" text-anchor="middle">'
                       f'{p["pairs"]}</text>')
    return "\n".join(out + ["</svg>\n"])


def pick_domain(db: dict, domain: str | None) -> np.ndarray:
    """Mask of the composites in the domain. Refuses to mix domains."""
    if db["domain"] is None:
        if domain is not None:
            raise ValueError("the file has no domain column")
        return np.ones(len(db["value"]), dtype=bool)
    names = sorted(set(db["domain"].tolist()))
    if domain is None and len(names) == 1:
        return np.ones(len(db["value"]), dtype=bool)
    if domain not in names:
        raise ValueError(f"choose one domain; the file has {names}")
    return db["domain"] == domain


def run(path: str, grade: str, domain: str | None = None, top_cut: float | None = None,
        columns: dict | None = None, **options) -> tuple[dict, str | None]:
    """Returns (report, svg or None)."""
    db = load(path, grade, columns)
    if top_cut is not None and not (math.isfinite(top_cut) and top_cut > 0):
        raise ValueError("top_cut must be > 0")
    head = {"grade": grade, "columns_used": db["columns"], "composites_without_grade": db["blank"]}
    if db["domain"] is not None:
        names = sorted(set(db["domain"].tolist()))
        if domain is None and len(names) > 1:
            return {**head, "domains": {n: {"statistics": statistics(v), "top_cuts": top_cuts(v)}
                                        for n in names for v in [db["value"][db["domain"] == n]]},
                    "next": "No variogram yet: domains must not be mixed. Call again with one domain."}, None
    pick = pick_domain(db, domain)
    raw = db["value"][pick]
    value = raw if top_cut is None else np.minimum(raw, top_cut)
    series, model, warnings = analyse(db["xyz"][pick], value, db["hole"][pick], **options)
    if db["domain"] is None:
        warnings.append("No domain column: the result may mix geological domains.")
    report = {**head, "domain": domain, "statistics": statistics(raw), "top_cuts": top_cuts(raw)}
    if top_cut is not None:
        report["top_cut_applied"] = {"value": top_cut, "composites_cut": int((raw > top_cut).sum()),
                                     "statistics": statistics(value)}
    report["experimental"] = {s["name"]: {"lag_m": s["lag"], "points": s["points"]} for s in series}
    report["proposed_model"] = model
    report["warnings"] = warnings + [
        "The model is a PROPOSAL from a least-squares fit. A geologist or geostatistician must check it against "
        "the plot and the geology before it is used for estimation.",
        "Statistics are not declustered. Nugget and sill are shared by all directions (no zonal anisotropy)."]
    name = f"{grade}{'' if domain is None else ', ' + domain}{'' if top_cut is None else f', top-cut {top_cut:g}'}"
    return _round(report), svg(series, model, float(value.var()), "Variogram of " + name)
