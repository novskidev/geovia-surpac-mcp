"""Drillhole CSV files: validation, desurveying (minimum curvature) and fixed-length composites."""

from __future__ import annotations

import csv
import io
import math
import re
import statistics

MAX_DEPTH = 20000.0
_TOL = 0.001          # m
_DOGLEG = 15.0        # degrees per 30 m, above this a survey is suspicious
_EXAMPLES = 10

_ALIASES = {
    "hole": "holeid hole bhid dhid holename holeno drillhole boreholeid borehole",
    "x": "x east easting xcollar eastingm",
    "y": "y north northing ycollar northingm",
    "z": "z rl elev elevation zcollar level",
    "max_depth": "maxdepth depth totaldepth eoh enddepth holedepth length td",
    "depth": "depth at surveydepth distance",
    "azimuth": "azimuth azi az bearing brg azimuthgrid",
    "dip": "dip inclination incl",
    "from": "from depthfrom fromm mfrom sampfrom",
    "to": "to depthto tom mto sampto",
    "domain": "domain geodomain oredomain zone lithology lith lithcode rocktype rockcode rock geology code",
}
_FIELDS = {  # (required, optional)
    "collar": (("hole", "x", "y", "z"), ("max_depth", "azimuth", "dip")),
    "survey": (("hole", "depth", "azimuth", "dip"), ()),
    "assay": (("hole", "from", "to"), ("domain",)),
    "geology": (("hole", "from", "to", "domain"), ()),
    "composites": (("hole", "x", "y", "z"), ("domain",)),
}
_NOT_GRADES = {"sample", "sampleid", "sampleno", "samplenumber", "length", "interval", "width", "recovery"}
_BLANK = {"", "-", "na", "n/a", "nan", "null", "none", "ns", "nr"}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _number(text: str) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _load(path: str, table: str, columns: dict | None) -> tuple[list[dict], dict, list[str]]:
    """Returns (rows with "_line", field -> column name, header)."""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header, rows = None, []
    for cells in reader:
        cells = [c.strip() for c in cells]
        if not any(cells):
            continue
        if header is None:
            header = cells
            if len(set(header)) != len(header):
                raise ValueError(f"{table} file has repeated column names: {header}")
            continue
        if delimiter != ",":  # decimal comma
            cells = [c.replace(",", ".") if re.fullmatch(r"[<>]?-?\d+,\d+", c) else c for c in cells]
        row = dict(zip(header, cells + [""] * (len(header) - len(cells))))
        row["_line"] = reader.line_num
        rows.append(row)
    if not rows:
        raise ValueError(f"{table} file has no data rows")

    given = columns or {}
    required, optional = _FIELDS[table]
    unknown = set(given) - set(required + optional)
    if unknown:
        raise ValueError(f"unknown {table} fields {sorted(unknown)}; use {list(required + optional)}")
    found = {}
    for field in required + optional:
        if field in given:
            if given[field] not in header:
                raise ValueError(f"{table} file has no column {given[field]!r}; it has {header}")
            found[field] = given[field]
            continue
        if table == "assay" and field == "domain":
            continue  # only on request, it changes the composites
        by_name = {_norm(h): h for h in reversed(header) if h not in given.values()}
        match = next((by_name[a] for a in _ALIASES[field].split() if a in by_name), None)
        if match:
            found[field] = match
        elif field in required:
            raise ValueError(f"cannot find the {field!r} column in the {table} file; it has {header}. "
                             "Name it with columns")
    return rows, found, header


def _grade(text: str) -> tuple[str, float | None]:
    """(kind, value), kind being ok, blank, code, below, above or bad."""
    if text.lower() in _BLANK:
        return "blank", None
    if text[0] in "<>":
        v = _number(text[1:].strip())
        if v is None or v < 0:
            return "bad", None
        return ("below" if text[0] == "<" else "above"), v
    v = _number(text)
    if v is None:
        return "bad", None
    if v >= 0:
        return "ok", v
    if re.fullmatch(r"-9+(\.0+|\.9+|\.25)?", text):
        return "code", None
    return "below", -v


class _Issues:
    def __init__(self):
        self.kinds: dict[tuple, dict] = {}
        self.bad_holes: set[str] = set()

    def add(self, severity: str, kind: str, hole: str, detail: str) -> None:
        e = self.kinds.setdefault((severity, kind), {"count": 0, "holes": set(), "examples": []})
        e["count"] += 1
        e["holes"].add(hole)
        if len(e["examples"]) < _EXAMPLES:
            e["examples"].append(f"{hole}: {detail}")
        if severity == "error":
            self.bad_holes.add(hole)

    def listing(self, severity: str) -> list[dict]:
        return [{"issue": k, "count": e["count"], "holes": len(e["holes"]), "examples": e["examples"]}
                for (s, k), e in self.kinds.items() if s == severity]


def _direction(azimuth: float, dip: float) -> tuple[float, float, float]:
    """Unit vector (east, north, up); dip is negative downwards."""
    a, d = math.radians(azimuth), math.radians(dip)
    return math.cos(d) * math.sin(a), math.cos(d) * math.cos(a), math.sin(d)


def _angle(u: tuple, v: tuple) -> float:
    return 2 * math.asin(min(1.0, math.dist(u, v) / 2))


class Trace:
    """Hole path by minimum curvature. The first and last directions are extended to the ends."""

    def __init__(self, collar: tuple, stations: list[tuple]):
        # stations: (depth, azimuth, dip) sorted by depth
        self.st = [(d, _direction(a, i)) for d, a, i in stations]
        if self.st[0][0] > 0:
            self.st.insert(0, (0.0, self.st[0][1]))
        self.pos = [collar]
        for i in range(len(self.st) - 1):
            self.pos.append(self._along(i, self.st[i + 1][0]))

    def _along(self, i: int, depth: float) -> tuple:
        d0, u = self.st[i]
        s = depth - d0
        if i + 1 == len(self.st):
            return tuple(p + s * c for p, c in zip(self.pos[i], u))
        d1, v = self.st[i + 1]
        full = _angle(u, v)
        if full < 1e-9:
            return tuple(p + s * c for p, c in zip(self.pos[i], u))
        part = full * s / (d1 - d0)
        w = [(math.sin(full - part) * a + math.sin(part) * b) / math.sin(full) for a, b in zip(u, v)]
        ratio = 1.0 if part < 1e-9 else 2 / part * math.tan(part / 2)
        return tuple(p + s / 2 * (a + b) * ratio for p, a, b in zip(self.pos[i], u, w))

    def at(self, depth: float) -> tuple:
        i = max(k for k, (d, _) in enumerate(self.st) if d <= depth or k == 0)
        return self._along(i, depth)


def load(collar_path: str, survey_path: str | None, assay_path: str, columns: dict | None = None,
         grades: list[str] | None = None, dip_down_negative: bool = True,
         geology_path: str | None = None) -> dict:
    """Read and check the tables. Domains come from the geology file or, if mapped, an assay column."""
    columns = columns or {}
    tables = [t for t in _FIELDS if t != "composites"]
    if set(columns) - set(tables):
        raise ValueError(f"columns must be grouped under {tables}")
    if geology_path and "domain" in (columns.get("assay") or {}):
        raise ValueError("take the domain from the geology file or from the assay file, not both")
    issues = _Issues()
    used: dict = {}

    rows, c, _ = _load(collar_path, "collar", columns.get("collar"))
    used["collar"] = c
    collars: dict[str, dict] = {}
    collar_dirs: dict[str, tuple] = {}
    for r in rows:
        hole, line = r[c["hole"]] or "(blank)", f"line {r['_line']}"
        if hole == "(blank)":
            issues.add("error", "collar without hole id", hole, line)
            continue
        if hole in collars:
            issues.add("error", "duplicate collar", hole, line)
            continue
        xyz = tuple(_number(r[c[k]]) for k in "xyz")
        depth = _number(r[c["max_depth"]]) if "max_depth" in c else None
        collars[hole] = {"xyz": xyz, "max_depth": depth}
        if None in xyz:
            issues.add("error", "collar coordinate missing or not a number", hole, line)
        if "max_depth" in c and (depth is None or not 0 < depth <= MAX_DEPTH):
            issues.add("error", "collar depth missing or not valid", hole, line)
            collars[hole]["max_depth"] = None
        if "azimuth" in c and "dip" in c:
            collar_dirs[hole] = (0.0, r[c["azimuth"]], r[c["dip"]], line)
    places: dict[tuple, str] = {}
    for hole, v in collars.items():
        if None not in v["xyz"] and places.setdefault(v["xyz"], hole) != hole:
            issues.add("warning", "same collar position as another hole", hole, places[v["xyz"]])

    stations: dict[str, list] = {}
    raw_stations: list[tuple] = []
    if survey_path:
        rows, c, _ = _load(survey_path, "survey", columns.get("survey"))
        used["survey"] = c
        raw_stations = [(r[c["hole"]] or "(blank)", _number(r[c["depth"]]), r[c["azimuth"]], r[c["dip"]],
                         f"line {r['_line']}") for r in rows]
    surveyed = {s[0] for s in raw_stations}
    from_collar = [h for h in collar_dirs if h not in surveyed]
    raw_stations += [(h, *collar_dirs[h]) for h in from_collar]
    positive = total = 0
    for hole, depth, azimuth, dip, line in raw_stations:
        if hole not in collars:
            issues.add("error", "survey for a hole without collar", hole, line)
            continue
        azimuth, dip = _number(azimuth), _number(dip)
        if depth is None or azimuth is None or dip is None or not 0 <= depth <= MAX_DEPTH:
            issues.add("error", "survey value missing or not valid", hole, line)
            continue
        if not 0 <= azimuth <= 360 or not -90 <= dip <= 90:
            issues.add("error", "azimuth or dip out of range", hole, f"{line}, azimuth {azimuth:g}, dip {dip:g}")
            continue
        dip = dip if dip_down_negative else -dip
        total += 1
        positive += dip > 0
        end = collars[hole]["max_depth"]
        if end is not None and depth > end + _TOL:
            issues.add("warning", "survey deeper than the hole", hole, f"{line}, {depth:g} > {end:g}")
        stations.setdefault(hole, []).append((depth, azimuth, dip))
    for hole, st in stations.items():
        st.sort()
        if st[0][0] > _TOL:
            issues.add("warning", "no survey at the collar, first one is used", hole, f"first at {st[0][0]:g} m")
        for a, b in zip(st, st[1:]):
            if b[0] - a[0] < _TOL:
                issues.add("error", "duplicate survey depth", hole, f"{b[0]:g} m")
                continue
            bend = math.degrees(_angle(_direction(*a[1:]), _direction(*b[1:])))
            if bend > 90:
                issues.add("error", "hole turns back on itself", hole, f"{bend:.0f} degrees, {a[0]:g}-{b[0]:g} m")
            elif bend / (b[0] - a[0]) * 30 > _DOGLEG and bend > 1:
                issues.add("warning", f"bend sharper than {_DOGLEG:g} degrees per 30 m", hole,
                           f"{bend:.1f} degrees, {a[0]:g}-{b[0]:g} m")
    for hole in collars:
        if hole not in stations:
            issues.add("error", "hole without usable survey", hole, "position below the collar is unknown")

    rows, c, header = _load(assay_path, "assay", columns.get("assay"))
    used["assay"] = c
    if grades:
        missing = [g for g in grades if g not in header]
        if missing:
            raise ValueError(f"assay file has no columns {missing}; it has {header}")
        grades = list(dict.fromkeys(grades))
    else:
        grades = []
        for h in header:
            if not h or h in c.values() or _norm(h) in _NOT_GRADES:
                continue
            kinds = [k for k in (_grade(r[h])[0] for r in rows) if k != "blank"]
            if kinds and sum(k != "bad" for k in kinds) >= 0.8 * len(kinds):
                grades.append(h)
    if not grades:
        raise ValueError(f"no grade columns found in the assay file; name them with grades. It has {header}")
    intervals: dict[str, list] = {}
    counts = {g: dict.fromkeys(("ok", "blank", "code", "below", "above", "bad"), 0) for g in grades}
    values: dict[str, list] = {g: [] for g in grades}
    for r in rows:
        hole, line = r[c["hole"]] or "(blank)", f"line {r['_line']}"
        if hole not in collars:
            issues.add("error", "assay for a hole without collar", hole, line)
            continue
        a, b = _number(r[c["from"]]), _number(r[c["to"]])
        if a is None or b is None or not 0 <= a < b <= MAX_DEPTH:
            issues.add("error", "interval missing or from not smaller than to", hole,
                       f"{line}, {r[c['from']]!r} to {r[c['to']]!r}")
            continue
        end = collars[hole]["max_depth"]
        if end is not None and b > end + _TOL:
            issues.add("error", "assay deeper than the hole", hole, f"{line}, {b:g} > {end:g}")
        parsed = {}
        for g in grades:
            kind, v = parsed[g] = _grade(r[g])
            counts[g][kind] += 1
            if kind == "bad":
                issues.add("warning", "unreadable grade, treated as missing", hole, f"{line}, {g} = {r[g]!r}")
            elif kind == "above":
                issues.add("warning", "grade above the detection limit, limit is used", hole, f"{line}, {g} = {r[g]}")
            elif kind == "ok":
                values[g].append((v, hole, line))
                if v > 100 and re.search(r"pct|percent|%", g, re.I):
                    issues.add("error", "grade above 100 %", hole, f"{line}, {g} = {v:g}")
        intervals.setdefault(hole, []).append((a, b, parsed, line))
    for hole, rows_ in intervals.items():
        rows_.sort(key=lambda i: i[:2])
        reach, last = 0.0, None
        for a, b, _, line in rows_:
            if last == (a, b):
                issues.add("error", "duplicate interval", hole, f"{line}, {a:g}-{b:g} m")
            elif a < reach - _TOL:
                issues.add("error", "overlapping intervals", hole, f"{line}, {a:g}-{b:g} m starts before {reach:g} m")
            elif a > reach + _TOL:
                issues.add("warning", "interval not sampled", hole, f"{reach:g}-{a:g} m")
            reach, last = max(reach, b), (a, b)
        end = collars[hole]["max_depth"]
        if end is not None and end > reach + _TOL:
            issues.add("warning", "interval not sampled", hole, f"{reach:g}-{end:g} m (end of hole)")
    for hole in collars:
        if hole not in intervals:
            issues.add("warning", "hole without assays", hole, "no intervals")

    geology = None
    if geology_path:
        geology = _geology(geology_path, columns.get("geology"), collars, issues, used)
    elif "domain" in c:
        geology = {}
        for r in rows:
            geology.setdefault(r[c["hole"]], {})[f"line {r['_line']}"] = r[c["domain"]]
        geology = {h: [(a, b, geology[h][line], line) for a, b, _, line in v] for h, v in intervals.items()}
    runs = None
    if geology is not None:
        runs = _runs(geology, intervals, issues)

    stats = {}
    for g in grades:
        v = sorted(x[0] for x in values[g])
        stats[g] = {"numeric": counts[g]["ok"], "blank": counts[g]["blank"], "missing_code": counts[g]["code"],
                    "below_detection": counts[g]["below"], "above_detection": counts[g]["above"],
                    "unreadable": counts[g]["bad"]}
        if v:
            stats[g].update(min=v[0], median=round(statistics.median(v), 4), mean=round(statistics.fmean(v), 4),
                            max=v[-1])
        if len(v) >= 20:
            limit = 10 * v[int(0.95 * (len(v) - 1))]
            for x, hole, line in values[g]:
                if x > limit > 0:
                    issues.add("warning", "extreme grade, over 10 x the 95th percentile", hole,
                               f"{line}, {g} = {x:g}")
    notes = []
    if total and positive > total / 2:
        notes.append("Most holes point UPWARDS with this dip convention. Check dip_down_negative before "
                     "using any coordinates.")
    if from_collar:
        notes.append(f"{len(from_collar)} holes have no survey rows; azimuth and dip come from the collar file.")
    if geology is None:
        likely = [h for h in header if _norm(h) in _ALIASES["domain"].split()]
        if likely:
            notes.append(f"The assay file has columns that look like geology ({', '.join(likely)}); they are not "
                         "used as domains unless mapped with columns.")
    if "max_depth" not in used["collar"]:
        notes.append("The collar file has no hole depth, so depths were not checked against it.")
    return {"collars": collars, "stations": stations, "intervals": intervals, "grades": grades,
            "issues": issues, "stats": stats, "columns": used, "notes": notes, "runs": runs}


def _geology(path: str, columns: dict | None, collars: dict, issues: _Issues, used: dict) -> dict:
    rows, c, _ = _load(path, "geology", columns)
    used["geology"] = c
    out: dict[str, list] = {}
    for r in rows:
        hole, line = r[c["hole"]] or "(blank)", f"line {r['_line']}"
        if hole not in collars:
            issues.add("error", "geology for a hole without collar", hole, line)
            continue
        a, b = _number(r[c["from"]]), _number(r[c["to"]])
        if a is None or b is None or not 0 <= a < b <= MAX_DEPTH:
            issues.add("error", "geology interval missing or from not smaller than to", hole,
                       f"{line}, {r[c['from']]!r} to {r[c['to']]!r}")
            continue
        end = collars[hole]["max_depth"]
        if end is not None and b > end + _TOL:
            issues.add("warning", "geology deeper than the hole", hole, f"{line}, {b:g} > {end:g}")
        out.setdefault(hole, []).append((a, b, r[c["domain"]], line))
    for hole, v in out.items():
        v.sort(key=lambda i: i[:2])
        reach = 0.0
        for a, b, _, line in v:
            if a < reach - _TOL:
                issues.add("error", "overlapping geology intervals", hole,
                           f"{line}, {a:g}-{b:g} m starts before {reach:g} m")
            reach = max(reach, b)
    return out


def _runs(geology: dict, intervals: dict, issues: _Issues) -> dict[str, list[list]]:
    """Per hole [from, to, domain], joining touching intervals of the same domain."""
    runs: dict[str, list[list]] = {}
    spellings: dict[str, dict[str, str]] = {}
    for hole, v in geology.items():
        out = runs.setdefault(hole, [])
        for a, b, domain, _ in v:
            if domain.lower() in _BLANK:
                continue
            spellings.setdefault(" ".join(domain.lower().split()), {}).setdefault(domain, hole)
            if out and out[-1][2] == domain and abs(a - out[-1][1]) <= _TOL:
                out[-1][1] = b
            else:
                out.append([a, b, domain])
    for names in spellings.values():
        if len(names) > 1:
            issues.add("warning", "domain written in several ways, kept as separate domains",
                       next(iter(names.values())), ", ".join(map(repr, names)))
    for hole, v in intervals.items():
        for a, b, _, line in v:
            parts = [(max(a, r[0]), min(b, r[1])) for r in runs.get(hole, ())
                     if min(b, r[1]) - max(a, r[0]) > _TOL]
            if sum(hi - lo for lo, hi in parts) < b - a - _TOL:
                issues.add("warning", "assay without a domain (fully or partly)", hole, f"{line}, {a:g}-{b:g} m")
            if len(parts) > 1:
                issues.add("warning", "assay crosses a domain contact", hole, f"{line}, {a:g}-{b:g} m")
    return runs


def report(db: dict) -> dict:
    issues = db["issues"]
    errors = issues.listing("error")
    domains: dict[str, float] = {}
    for v in (db["runs"] or {}).values():
        for a, b, domain in v:
            domains[domain] = domains.get(domain, 0.0) + b - a
    return {
        "valid": not errors, "holes": len(db["collars"]),
        "survey_stations": sum(map(len, db["stations"].values())),
        "assay_intervals": sum(map(len, db["intervals"].values())),
        "columns_used": db["columns"], "grades": db["stats"],
        **({"domain_length_m": {d: round(v, 2) for d, v in sorted(domains.items())}} if db["runs"] is not None else {}),
        "errors": errors, "warnings": issues.listing("warning"),
        "holes_with_errors": sorted(issues.bad_holes), "notes": db["notes"],
    }


def composite(db: dict, length: float, below_detection: str = "half", min_coverage: float = 0.5,
              skip_bad_holes: bool = False) -> tuple[list[dict], dict]:
    """Length-weighted composites, counted from the collar or, with domains, from each contact.
    Returns (composites, report)."""
    if not 0.1 <= length <= 1000:
        raise ValueError("composite length must be 0.1 to 1000 m")
    if not 0 < min_coverage <= 1:
        raise ValueError("min_coverage must be above 0 and at most 1")
    if below_detection not in ("half", "zero", "missing"):
        raise ValueError("below_detection must be half, zero or missing")
    bad = db["issues"].bad_holes
    if bad and not skip_bad_holes:
        kinds = [f"{e['issue']} ({e['count']})" for e in db["issues"].listing("error")]
        raise ValueError(f"the data has errors in {len(bad)} holes: {'; '.join(kinds)}. Run "
                         "surpac_validate_drillholes and fix them, or leave those holes out with skip_bad_holes")
    grades = db["grades"]
    factor = {"half": 0.5, "zero": 0.0}.get(below_detection)

    def value(kind: str, v: float | None) -> float | None:
        if kind == "below":
            return None if factor is None else v * factor
        return v

    out, dropped, no_domain = [], 0, 0.0
    # (domain, grade) -> [length, metal]
    raw: dict[tuple, list] = {}
    kept: dict[tuple, list] = {}

    def tally(table: dict, domain: str | None, g: str, size: float, metal: float) -> None:
        e = table.setdefault((domain, g), [0.0, 0.0])
        e[0] += size
        e[1] += metal

    holes = [h for h in db["intervals"] if h not in bad]
    for hole in holes:
        bins: dict[tuple, dict] = {}
        runs = [(0.0, math.inf, None)] if db["runs"] is None else db["runs"].get(hole, [])
        for a, b, parsed, _ in db["intervals"][hole]:
            vals = {g: v for g in grades if (v := value(*parsed[g])) is not None}
            covered = 0.0
            for start, end, domain in runs:
                p, q = max(a, start), min(b, end)
                if q - p < 1e-9:
                    continue
                covered += q - p
                for g, v in vals.items():
                    tally(raw, domain, g, q - p, (q - p) * v)
                for n in range(int((p - start) / length), math.ceil((q - start) / length)):
                    lo, hi = max(p, start + n * length), min(q, start + (n + 1) * length)
                    if hi - lo < 1e-9:
                        continue
                    e = bins.setdefault((start, n), {"from": lo, "to": hi, "domain": domain,
                                                     "g": {g: [0.0, 0.0] for g in grades}})
                    e["from"], e["to"] = min(e["from"], lo), max(e["to"], hi)
                    for g, v in vals.items():
                        e["g"][g][0] += hi - lo
                        e["g"][g][1] += (hi - lo) * v
            no_domain += b - a - covered
        trace = Trace(db["collars"][hole]["xyz"], db["stations"][hole])
        for key in sorted(bins):
            e = bins[key]
            good = {g: s for g, s in e["g"].items() if s[0] >= min_coverage * length - 1e-6}
            if not good:
                dropped += 1
                continue
            for g, s in good.items():
                tally(kept, e["domain"], g, *s)
            x, y, z = trace.at((e["from"] + e["to"]) / 2)
            out.append({"hole": hole, "from": e["from"], "to": e["to"], "x": x, "y": y, "z": z,
                        "domain": e["domain"],
                        "grades": {g: good[g][1] / good[g][0] if g in good else None for g in grades}})
    if not out:
        raise ValueError("no composites left; check the grades, domains, composite length and min_coverage")

    def means(domains: list) -> dict:
        res = {}
        for g in grades:
            r, c = ([sum(t[d, g][n] for d in domains if (d, g) in t) for n in (0, 1)] for t in (raw, kept))
            res[g] = {"samples": round(r[1] / r[0], 4) if r[0] else None,
                      "composites": round(c[1] / c[0], 4) if c[0] else None,
                      "sampled_length_kept_pct": round(100 * c[0] / r[0], 1) if r[0] else None}
        return res

    names = sorted({d for d, _ in raw}, key=str)
    rep = {
        "composites": len(out), "composite_length_m": length, "holes_used": len({c["hole"] for c in out}),
        "holes_skipped": sorted(bad), "dropped_short_or_unsampled": dropped,
        "below_detection": below_detection, "length_weighted_mean": means(names)}
    mixing = "Composites ignore geology and may mix domains. "
    if db["runs"] is not None:
        mixing = "Composites restart at every domain contact; leftovers under min_coverage are dropped. "
        rep["by_domain"] = {d: {"composites": sum(c["domain"] == d for c in out), **means([d])} for d in names}
        rep["assay_length_without_domain_m"] = round(no_domain, 2)
    rep["warnings"] = [f"{e['issue']}: {e['count']}" for e in db["issues"].listing("warning")] + db["notes"] + [
        mixing + "No top-cut or density weighting was applied. Azimuths are taken as grid north."]
    return out, rep


def to_csv(composites: list[dict], grades: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    domains = composites[0]["domain"] is not None
    w.writerow(["hole_id", "from", "to", "x", "y", "z", *(["domain"] if domains else []), *grades])
    for c in composites:
        w.writerow([c["hole"], *(f"{c[k]:.3f}" for k in ("from", "to", "x", "y", "z")),
                    *([c["domain"]] if domains else []),
                    *("" if c["grades"][g] is None else f"{c['grades'][g]:.6g}" for g in grades)])
    return buf.getvalue().encode("utf-8")


def to_segments(composites: list[dict], grades: list[str]) -> list[dict]:
    """One segment per hole, string 1. D1 hole, D2 from, D3 to, the domain if used, then the grades."""
    segments: dict[str, dict] = {}
    for c in composites:
        segments.setdefault(c["hole"], {"string": 1, "points": []})["points"].append({
            "x": c["x"], "y": c["y"], "z": c["z"],
            "desc": [c["hole"], f"{c['from']:.3f}", f"{c['to']:.3f}",
                     *([] if c["domain"] is None else [c["domain"]]),
                     *("" if c["grades"][g] is None else f"{c['grades'][g]:.6g}" for g in grades)]})
    return list(segments.values())
