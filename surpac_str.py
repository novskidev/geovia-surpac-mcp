"""Read/write Surpac ASCII string files (.str) without Surpac running.

Layout:
    line 1  header:  name, date, purpose, styles file
    line 2  axis:    0, y1, x1, z1, y2, x2, z2
    records: string_no, Y(northing), X(easting), Z, D1, D2, ...
    a record with string_no 0 ends a segment; "0, 0,0,0, END" ends the file.
"""

from __future__ import annotations

import datetime as _dt
import math
import os

DEFAULT_ENCODING = os.environ.get("SURPAC_STR_ENCODING", "cp1251")


def read_str(path: str, encoding: str = DEFAULT_ENCODING) -> dict:
    with open(path, encoding=encoding, errors="replace") as f:
        lines = f.read().splitlines()
    if len(lines) < 2:
        raise ValueError("not a Surpac string file (too short)")
    header = [h.strip() for h in lines[0].split(",")]
    segments: list[dict] = []
    cur: list[dict] = []
    cur_str = None
    for ln in lines[2:]:
        if not ln.strip():
            continue
        parts = [p.strip() for p in ln.split(",")]
        try:
            sn = int(float(parts[0]))
        except ValueError:
            continue
        if sn == 0:
            if cur:
                segments.append({"string": cur_str, "points": cur})
                cur, cur_str = [], None
            if len(parts) > 4 and parts[4].upper() == "END":
                break
            continue
        y, x, z = (float(parts[i]) for i in (1, 2, 3))
        if cur_str is not None and sn != cur_str and cur:
            segments.append({"string": cur_str, "points": cur})
            cur = []
        cur_str = sn
        cur.append({"x": x, "y": y, "z": z, "desc": [p for p in parts[4:]]})
    if cur:
        segments.append({"string": cur_str, "points": cur})
    return {"header": header, "segments": segments}


def segment_stats(points: list[dict]) -> dict:
    n = len(points)
    closed = n > 2 and (points[0]["x"], points[0]["y"]) == (points[-1]["x"], points[-1]["y"])
    length2d = sum(math.dist((a["x"], a["y"]), (b["x"], b["y"])) for a, b in zip(points, points[1:]))
    length3d = sum(math.dist((a["x"], a["y"], a["z"]), (b["x"], b["y"], b["z"])) for a, b in zip(points, points[1:]))
    area = 0.0
    if closed:
        area = abs(sum(a["x"] * b["y"] - b["x"] * a["y"] for a, b in zip(points, points[1:]))) / 2
    xs, ys, zs = [p["x"] for p in points], [p["y"] for p in points], [p["z"] for p in points]
    return {
        "points": n, "closed": closed, "length_2d": round(length2d, 3), "length_3d": round(length3d, 3),
        "area_plan": round(area, 3),
        "extent": {"xmin": min(xs), "xmax": max(xs), "ymin": min(ys), "ymax": max(ys), "zmin": min(zs), "zmax": max(zs)},
    }


def write_str(path: str, segments: list[dict], name: str = "claude", purpose: str = "",
              styles: str = "ssi_styles:styles.ssi", encoding: str = DEFAULT_ENCODING) -> int:
    """segments: [{"string": int, "points": [{"x","y","z","desc":[...]}, ...]}, ...]"""
    def field(value) -> str:
        # The format has no quoting, so these would silently shift the columns.
        text = str(value)
        if any(c in text for c in ",\r\n"):
            raise ValueError(f"commas and line breaks are not allowed in .str fields: {text!r}")
        return text

    name, purpose = field(name), field(purpose)
    date = _dt.date.today().strftime("%d-%b-%y")
    out = [f"{name},{date},{purpose},{styles}",
           "0,           0.000,           0.000,           0.000,           0.000,           0.000,           0.000"]
    count = 0
    for seg in segments:
        sn = int(seg.get("string", 1))
        for p in seg["points"]:
            desc = p.get("desc") or []
            if isinstance(desc, str):
                desc = [desc]
            rec = f"{sn:>4},{float(p['y']):>16.3f},{float(p['x']):>16.3f},{float(p.get('z', 0)):>16.3f},"
            rec += ",".join(field(d) for d in desc)
            out.append(rec.rstrip(","))
            count += 1
        out.append("0,           0.000,           0.000,           0.000,")
    out.append("0,           0.000,           0.000,           0.000, END")
    # Encode before opening: opening truncates, so a failure later would empty an existing file.
    data = ("\r\n".join(out) + "\r\n").encode(encoding)
    with open(path, "wb") as f:
        f.write(data)
    return count
