"""MCP server: control GEOVIA Surpac from Claude.

Run:  python server.py        (stdio transport)
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import uuid

import numpy as np
from mcp.server.mcpserver import MCPServer

import surpac_bridge as sb
import surpac_docs as docs
import surpac_drill as drill
import surpac_dump as dump
import surpac_estimate as est
import surpac_pit as pit
import surpac_str as sstr
import surpac_topo as topos
import surpac_vario as vario

INSTRUCTIONS = """
You control a running GEOVIA Surpac through its Remote Control socket.

Workflow:
1. Call surpac_status first. If Surpac is not found, ask the user to start Surpac.
2. Surpac is driven by SCL (Tcl 8.5 + Surpac commands such as SclFunction, SclCreateSwa,
   SclGetActiveViewport, sclGraphicsLayers, SclSwaOpenFile, blockModel..., sclDatabases).
   Look up exact syntax with surpac_docs_search / surpac_docs_read (section "scl" for the API).
3. Menu functions run via SclFunction "<FUNCTION NAME>" {<form params>}. Form ids/field names
   (e.g. frm00236 for RECALL FILE) are best learned from a recorded macro: ask the user to do
   the operation once with MACRO RECORD START ... END, then read the .tcl file. Use
   _action="display" in a form to let the user review it before it applies.
4. Python inside Surpac (surpac_run_python) runs in Surpac's own Python 3.12 runtime with
   numpy/pandas/geopandas/geolime etc.; it cannot call SCL directly, so exchange data via files.
5. String files (.str): records are string_no, Y(northing), X(easting), Z, D1... Use the offline
   tools to read/write them, then load them into Surpac.
6. surpac_design_pit makes conceptual pit strings, optionally with one spiral ramp and cut by a topography. Ask the user for
   the slope and ramp parameters instead of assuming them, and pass on the warnings in its report.
7. surpac_design_dump makes conceptual waste dump strings from the top platform down. Ask the user
   for face angle, berm and swell instead of assuming them.
8. Drillholes: run surpac_validate_drillholes before surpac_composite_drillholes. Confirm the dip
   sign and the handling of values below detection with the user, and ask for geological domains. Never hide skipped holes.
9. surpac_variogram proposes a model per domain. Show the plot, never present the model as final,
   and get the user's approval of top-cut and model before using them.
10. surpac_estimate_blocks needs a variogram model the user has approved; ask for block size and
   search settings too. Report its validation and warnings. It is not a classified resource.
Always tell the user before destructive actions (overwriting/deleting files, closing layers).
Paths in Tcl: use forward slashes or doubled backslashes.
"""

mcp = MCPServer("geovia-surpac", instructions=INSTRUCTIONS)

_state: dict = {"port": None, "pid": None}


def _port() -> int:
    env = os.environ.get("SURPAC_PORT")
    if env:
        return int(env)
    if _state["port"] and sb.ping(_state["port"], timeout=5):
        return _state["port"]
    want = _state.get("want_pid") or (int(os.environ["SURPAC_PID"]) if os.environ.get("SURPAC_PID") else None)
    insts = sb.discover(want) if want else _newest_first(sb.discover())
    for inst in insts:
        ports = [inst.port] if inst.port else inst.candidate_ports
        for p in ports:
            if sb.ping(p, timeout=5):
                _state.update(port=p, pid=inst.pid)
                docs.PREFERRED_HOME = inst.home
                return p
    raise RuntimeError(
        "No running Surpac with remote control found. Start Surpac (surpac2.exe) and try again, "
        "or set SURPAC_PORT."
    )


def _ver_key(inst: sb.SurpacInstance) -> tuple:
    try:
        return tuple(int(x) for x in (inst.version or "0").split("."))
    except ValueError:
        return (0,)


def _newest_first(insts: list[sb.SurpacInstance]) -> list[sb.SurpacInstance]:
    return sorted(insts, key=_ver_key, reverse=True)


def _fmt(r: sb.TclResult) -> str:
    status = "OK" if r.ok else f"ERROR (tcl code {r.code})"
    parts = [f"status: {status}"]
    if r.output.strip():
        parts.append("output:\n" + r.output.rstrip())
    parts.append("result:\n" + (r.result if r.result != "" else "(empty)"))
    return "\n".join(parts)


# --------------------------------------------------------------------------- live Surpac

@mcp.tool()
def surpac_status() -> str:
    """Find running Surpac instances and check the remote-control connection."""
    insts = _newest_first(sb.discover())
    info: dict = {"instances": []}
    for i in insts:
        ports = [i.port] if i.port else i.candidate_ports
        alive = [p for p in ports if sb.ping(p, timeout=5)]
        entry = {"pid": i.pid, "version": i.version, "install_dir": i.home, "port_source": i.source,
                 "ports": ports, "responding": alive}
        if alive and not _state.get("port") and (not _state.get("want_pid") or _state["want_pid"] == i.pid):
            _state.update(port=alive[0], pid=i.pid)
            docs.PREFERRED_HOME = i.home
        if alive:
            try:
                r = sb.run_tcl(alive[0], "list [info patchlevel] [pwd]", timeout=10, capture_puts=False)
                entry["tcl_version_and_cwd"] = r.result
            except Exception as e:  # noqa: BLE001
                entry["probe_error"] = str(e)
        info["instances"].append(entry)
    if len(insts) > 1:
        info["note"] = ("Several Surpac instances are running; connected to the newest. "
                        "Use surpac_select(pid) to switch.")
    info["connected_pid"] = _state.get("pid")
    info["docs_from"] = docs.surpac_home()
    if not insts:
        info["hint"] = "Surpac is not running. Ask the user to start it."
    return json.dumps(info, ensure_ascii=False, indent=2)


@mcp.tool()
def surpac_select(pid: int) -> str:
    """Switch to a specific running Surpac instance by process id (see surpac_status)."""
    for inst in sb.discover(pid):
        ports = [inst.port] if inst.port else inst.candidate_ports
        for p in ports:
            if sb.ping(p, timeout=5):
                _state.update(port=p, pid=pid, want_pid=pid)
                docs.PREFERRED_HOME = inst.home
                return f"Connected to Surpac {inst.version} (pid {pid}, port {p})"
    return f"Surpac pid {pid} not found or not responding"


@mcp.tool()
def surpac_run_tcl(script: str, timeout_s: float = 120, capture_puts: bool = True) -> str:
    """Run a Tcl/SCL script inside the running Surpac and return its result and puts output.

    Example: 'SclGetActiveViewport vp; $vp SclGetActiveLayer swa; $swa SclGetId' or
    'SclFunction "ZOOM ALL" {}'.
    """
    r = sb.run_tcl(_port(), script, timeout=timeout_s, capture_puts=capture_puts)
    return _fmt(r)


@mcp.tool()
def surpac_run_function(function_name: str, body: str = "", timeout_s: float = 300) -> str:
    """Run a Surpac menu function via SclFunction, e.g. function_name="RECALL FILE",
    body='frm00236={{ location="C:/data/pit1" ftype="S" ... }}' (form params as recorded in macros).
    Returns SCL_OK/SCL_ERROR status."""
    script = (
        "set __st [SclFunction " + _tcl_quote(function_name) + " " + _tcl_brace(body) + "]\n"
        "if {$__st == $SCL_OK} {set __r SCL_OK} else {set __r \"SCL_ERROR ($__st)\"}"
    )
    return _fmt(sb.run_tcl(_port(), script, timeout=timeout_s))


@mcp.tool()
def surpac_run_python(code: str, timeout_s: float = 300) -> str:
    """Run Python code inside Surpac's embedded Python runtime (via SclPythonExecutor).
    stdout/stderr are captured and returned. Has numpy, pandas, geopandas, ezdxf, geolime, etc."""
    out_dir = os.path.join(tempfile.gettempdir(), "geovia_surpac_mcp")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"py_{uuid.uuid4().hex}.out")
    b64 = base64.b64encode(code.encode("utf-8")).decode("ascii")
    py = (
        "import sys, io, base64, traceback\n"
        "_b = io.StringIO(); _o, _e = sys.stdout, sys.stderr; sys.stdout = sys.stderr = _b\n"
        "try:\n"
        f"    exec(compile(base64.b64decode('{b64}').decode('utf-8'), '<claude>', 'exec'), {{'__name__': '__main__'}})\n"
        "except BaseException:\n"
        "    traceback.print_exc()\n"
        "finally:\n"
        "    sys.stdout, sys.stderr = _o, _e\n"
        f"    open(r'{out_path}', 'w', encoding='utf-8').write(_b.getvalue())\n"
    )
    hexpy = py.encode("utf-8").hex()
    script = f"SclPythonExecutor script [binary format H* {hexpy}]"
    r = sb.run_tcl(_port(), script, timeout=timeout_s, capture_puts=False)
    text = ""
    ran = os.path.exists(out_path)
    if ran:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        os.remove(out_path)
    head = "status: OK" if r.ok else f"status: ERROR running SclPythonExecutor\n{r.result}"
    if not ran and r.ok:
        head += "\n(no output file - Python may not have run; check Surpac message window)"
    return head + "\npython output:\n" + (text or "(empty)")


# --------------------------------------------------------------------------- docs

@mcp.tool()
def surpac_docs_search(query: str, section: str | None = None, limit: int = 10) -> str:
    """Search the local Surpac reference manual. section examples: "scl" (SCL API),
    "string", "dtmtools", "blockmod", "database", "solids", "tcl", "guido"."""
    res = docs.search(query, limit=limit, section=section)
    if not res:
        return "No matches." if docs.docs_root() else "Surpac manual not found on this machine."
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def surpac_docs_read(topic: str, max_chars: int = 30000) -> str:
    """Read one manual topic as text, e.g. "scl/function.htm", "scl/swaopenfile", "string/..."."""
    return docs.read(topic, max_chars=max_chars)


# --------------------------------------------------------------------------- string files

@mcp.tool()
def surpac_read_string_file(path: str, include_points: bool = False, max_points: int = 2000) -> str:
    """Read a Surpac .str file (no Surpac needed): header, segments and per-segment stats
    (point count, closed, 2D/3D length, plan area, extent). include_points returns coordinates."""
    data = sstr.read_str(path)
    segs = []
    total = 0
    for i, s in enumerate(data["segments"]):
        e = {"index": i, "string": s["string"], **sstr.segment_stats(s["points"])}
        if include_points and total < max_points:
            pts = s["points"][: max_points - total]
            total += len(pts)
            e["coords"] = [[p["x"], p["y"], p["z"], *p["desc"]] for p in pts]
        segs.append(e)
    return json.dumps({"header": data["header"], "segment_count": len(segs), "segments": segs},
                      ensure_ascii=False, indent=1)


@mcp.tool()
def surpac_write_string_file(path: str, segments_json: str, name: str = "claude", purpose: str = "") -> str:
    """Write a Surpac .str file. segments_json: JSON list of
    {"string": 1, "points": [[x, y, z, "d1", ...], ...]} (x=easting, y=northing).
    Close a polygon by repeating the first point at the end. Refuses to overwrite existing files
    unless the path ends with '!' (stripped)."""
    overwrite = path.endswith("!")
    path = path.rstrip("!")
    if os.path.exists(path) and not overwrite:
        return f"File exists: {path}. Confirm with the user, then call again with '!' appended to path."
    segs = []
    for s in json.loads(segments_json):
        pts = []
        for p in s["points"]:
            if isinstance(p, dict):
                pts.append(p)
            else:
                pts.append({"x": p[0], "y": p[1], "z": p[2] if len(p) > 2 else 0, "desc": list(p[3:])})
        segs.append({"string": s.get("string", 1), "points": pts})
    n = sstr.write_str(path, segs, name=name, purpose=purpose)
    return f"Wrote {n} points in {len(segs)} segments to {path}"


# --------------------------------------------------------------------------- pit design

@mcp.tool()
def surpac_design_pit(output_path: str, bench_height: float, batter_angle: float, berm_width: float,
                      benches: int, base_path: str | None = None, base_string: int | None = None,
                      base_points: list[list[float]] | None = None, base_z: float | None = None,
                      density: float | None = None, ramp_width: float | None = None,
                      ramp_grade_pct: float | None = None, ramp_start: list[float] | None = None,
                      ramp_clockwise: bool = True, ramp_landing: float | None = None,
                      topo_path: str | None = None, overwrite: bool = False) -> str:
    """Design a conceptual open pit upwards from its base and write toe/crest strings
    to a .str file (no Surpac needed). Returns volume per bench and the overall slope angle.

    Base: either base_path (.str with one closed level segment; base_string picks a string number)
    or base_points [[x, y], ...] (x=easting) plus base_z. Units: metres, degrees, density in t/m3.
    Ramp (optional, convex base only): give ramp_width, ramp_grade_pct (10 = 10 %) and ramp_start
    [x, y], the point on the base where the road leaves the floor. It spirals up along the wall,
    with a flat ramp_landing per bench (default: automatic,
    at least the ramp width).
    Topography (optional): topo_path, a .str whose points (contours or spot heights) describe the
    ground. Volume, strings and ramp then stop at the ground surface. Without it the ground is
    assumed flat at the top crest. Choose enough benches to get above the highest ground.
    Crests are string 1, toes 2, ramp inner edge 3, ramp outer edge 4, daylight line 5. Set overwrite only after the user confirms."""
    points, z = _base_polygon(base_path, base_string, base_points, base_z)
    exists = _check_output(output_path, overwrite, base_path, topo_path)
    if exists:
        return exists
    ramp = _ramp(ramp_width, ramp_grade_pct, ramp_start, ramp_clockwise, ramp_landing)
    segments, report = pit.design_pit(points, z, bench_height, batter_angle, berm_width, benches, density, ramp,
                                      topos.Topo(sstr.read_str(topo_path)["segments"]) if topo_path else None)
    sstr.write_str(output_path, segments, name="pit", purpose="conceptual pit design")
    return json.dumps({"file": output_path, **report}, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- dump design

@mcp.tool()
def surpac_design_dump(output_path: str, lift_height: float, face_angle: float, berm_width: float,
                       lifts: int, top_path: str | None = None, top_string: int | None = None,
                       top_points: list[list[float]] | None = None, top_z: float | None = None,
                       swell_pct: float | None = None, waste_bcm: float | None = None,
                       ramp_width: float | None = None, ramp_grade_pct: float | None = None,
                       ramp_top: list[float] | None = None, ramp_clockwise: bool = True,
                       ramp_landing: float | None = None, topo_path: str | None = None,
                       overwrite: bool = False) -> str:
    """Design a conceptual waste dump from its top platform down to the ground and write the
    strings to a .str file (no Surpac needed). Returns volume per lift and the capacity.

    Top platform: either top_path (.str with one closed level segment; top_string picks a string
    number) or top_points [[x, y], ...] (x=easting) plus top_z. Units: metres, degrees.
    Lifts are counted from the top. swell_pct (30 = 30 %, net after compaction) converts the dump
    volume to bank cubic metres; waste_bcm checks whether that much waste fits.
    Topography (optional): topo_path, a .str with contours or spot heights; the dump then ends on
    it. Use enough lifts to get below the lowest ground. Without it the ground is assumed flat at
    the toe of the lowest lift.
    Ramp (optional, convex platform only): ramp_width, ramp_grade_pct (10 = 10 %) and ramp_top
    [x, y], the point on the platform edge where the road arrives. ramp_clockwise is the climbing
    direction; each lift has a flat ramp_landing (default: automatic,
    at least the ramp width).
    Crests are string 1, toes 2, ramp inner edge 3, ramp outer edge 4, toe line on the ground 5.
    Set overwrite only after the user confirms."""
    points, z = _base_polygon(top_path, top_string, top_points, top_z)
    exists = _check_output(output_path, overwrite, top_path, topo_path)
    if exists:
        return exists
    segments, report = dump.design_dump(
        points, z, lift_height, face_angle, berm_width, lifts, swell_pct, waste_bcm,
        _ramp(ramp_width, ramp_grade_pct, ramp_top, ramp_clockwise, ramp_landing),
        sstr.read_str(topo_path)["segments"] if topo_path else None)
    sstr.write_str(output_path, segments, name="dump", purpose="conceptual dump design")
    return json.dumps({"file": output_path, **report}, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- drillholes

@mcp.tool()
def surpac_validate_drillholes(collar_path: str, assay_path: str, survey_path: str | None = None,
                               columns: dict[str, dict[str, str]] | None = None,
                               grades: list[str] | None = None, dip_down_negative: bool = True,
                               geology_path: str | None = None) -> str:
    """Check drillhole CSV files (no Surpac needed): duplicates, holes without collar or survey,
    overlapping or unsampled intervals, depths past the end of hole, odd bends and grades.

    Columns are recognised by common names; check columns_used in the result. Otherwise map them, e.g.
    {"collar": {"hole": "BH", "x": "E", "y": "N", "z": "RL", "max_depth": "EOH"},
     "survey": {"hole": .., "depth": .., "azimuth": .., "dip": ..}, "assay": {"hole": .., "from": .., "to": ..}}.
    survey_path may be omitted if the collar file has azimuth and dip. grades: assay columns to use
    (default: all numeric ones). dip_down_negative: true if -90 is straight down.
    Domains (optional): geology_path, a CSV with hole, from, to and domain (map under "geology"), or an
    assay column mapped as {"assay": {"domain": ..}}."""
    db = drill.load(collar_path, survey_path, assay_path, columns, grades, dip_down_negative, geology_path)
    return json.dumps(drill.report(db), ensure_ascii=False, indent=1)


@mcp.tool()
def surpac_composite_drillholes(output_path: str, collar_path: str, assay_path: str, length: float,
                                survey_path: str | None = None,
                                columns: dict[str, dict[str, str]] | None = None,
                                grades: list[str] | None = None, dip_down_negative: bool = True,
                                below_detection: str = "half", min_coverage: float = 0.5,
                                skip_bad_holes: bool = False, geology_path: str | None = None,
                                overwrite: bool = False) -> str:
    """Make length-weighted composites with XYZ (minimum curvature) from drillhole CSV files and
    write them to .csv or .str (no Surpac needed). Inputs as in surpac_validate_drillholes.
    With domains, composites restart at every contact and never mix domains.

    length: composite length in metres, counted from the collar. below_detection: how "<0.01" and
    "-0.01" are used: half, zero or missing (-99, -999 etc. are always missing). min_coverage: share of
    the length that must be sampled. Stops on data errors; skip_bad_holes leaves those holes out
    (ask the user first). In a .str: string 1, D1 hole, D2 from, D3 to, then the
    domain if used, then the grades.
    Set overwrite only after the user confirms."""
    kind = os.path.splitext(output_path)[1].lower()
    if kind not in (".csv", ".str"):
        raise ValueError("output_path must end with .csv or .str")
    exists = _check_output(output_path, overwrite, collar_path, survey_path, assay_path, geology_path)
    if exists:
        return exists
    db = drill.load(collar_path, survey_path, assay_path, columns, grades, dip_down_negative, geology_path)
    composites, report = drill.composite(db, length, below_detection, min_coverage, skip_bad_holes)
    if kind == ".str":
        sstr.write_str(output_path, drill.to_segments(composites, db["grades"]),
                       name="composites", purpose="drillhole composites")
        report["descriptions"] = ["hole", "from", "to", *(["domain"] if db["runs"] is not None else []), *db["grades"]]
    else:
        data = drill.to_csv(composites, db["grades"])
        with open(output_path, "wb") as f:
            f.write(data)
    return json.dumps({"file": output_path, **report}, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- geostatistics

@mcp.tool()
def surpac_variogram(composites_path: str, grade: str, domain: str | None = None,
                     directions: list[list[float]] | None = None, lag: float | None = None,
                     lags: int | None = None, angle_tolerance: float = 22.5, bandwidth: float | None = None,
                     top_cut: float | None = None, columns: dict[str, str] | None = None,
                     plot_path: str | None = None, overwrite: bool = False) -> str:
    """Grade statistics, top-cut candidates, experimental variograms (downhole, omnidirectional and by
    direction) and a proposed spherical model, from a composite CSV (no Surpac needed).

    composites_path: output of surpac_composite_drillholes, or a CSV with hole, x, y, z, grade and
    optionally domain (map other names with columns, e.g. {"x": "E"}). With several domains and no
    domain given, only the statistics per domain are returned.
    directions: [[azimuth, dip], ...], dip negative downwards; default is a horizontal fan and vertical.
    Best use: first the default, then the directions that follow the geology. lag in metres
    (default: hole spacing). top_cut caps grades first. plot_path: .svg to write for review.
    Set overwrite only after the user confirms."""
    if plot_path:
        if not plot_path.lower().endswith(".svg"):
            raise ValueError("plot_path must end with .svg")
        exists = _check_output(plot_path, overwrite, composites_path)
        if exists:
            return exists
    report, plot = vario.run(composites_path, grade, domain, top_cut, columns, directions=directions, lag=lag,
                             lags=lags, angle_tolerance=angle_tolerance, bandwidth=bandwidth)
    if plot_path and plot:
        with open(plot_path, "w", encoding="utf-8") as f:
            f.write(plot)
        report = {"plot": plot_path, **report}
    return json.dumps(report, ensure_ascii=False, indent=1)


@mcp.tool()
def surpac_estimate_blocks(output_path: str, composites_path: str, grade: str, block_size: list[float],
                           nugget: float, partial_sill: float, ranges: list[float],
                           major_direction: list[float], semi_direction: list[float],
                           domain: str | None = None, top_cut: float | None = None,
                           search_passes: list[float] | None = None, min_samples: int = 6, max_samples: int = 16,
                           max_per_hole: int = 4, discretisation: list[int] | None = None, idw_power: float = 2,
                           origin: list[float] | None = None, counts: list[int] | None = None,
                           boundary_path: str | None = None, z_min: float | None = None,
                           z_max: float | None = None, columns: dict[str, str] | None = None,
                           plot_path: str | None = None, overwrite: bool = False) -> str:
    """Estimate block grades by ordinary block kriging, with inverse distance and nearest neighbour as
    checks, from a composite CSV (no Surpac needed). Writes one CSV row per block centre.

    Model (approved by the user, see surpac_variogram): nugget, partial_sill (without the nugget),
    spherical ranges [major, semi, minor] in metres, major_direction and semi_direction as
    [azimuth, dip] (dip negative downwards), perpendicular to each other; minor is normal to both.
    block_size [x, y, z]. Blocks are not rotated. Grid: origin (lower south-west corner) and counts, or
    by default the box around the composites; limit it with boundary_path (.str with closed plan
    strings), z_min and z_max. One domain per run. search_passes: factors of the ranges, default [1].
    discretisation: default [4, 4, 2]. plot_path: .svg swath plot.
    Returns global bias, slope of regression and cross-validation. No tonnage or classification.
    Set overwrite only after the user confirms."""
    if not output_path.lower().endswith(".csv") or plot_path and not plot_path.lower().endswith(".svg"):
        raise ValueError("output_path must end with .csv and plot_path with .svg")
    for path in filter(None, (output_path, plot_path)):
        exists = _check_output(path, overwrite, composites_path, boundary_path)
        if exists:
            return exists
    if top_cut is not None and not top_cut > 0:
        raise ValueError("top_cut must be > 0")
    db = vario.load(composites_path, grade, columns)
    pick = vario.pick_domain(db, domain)
    data = {k: db[k][pick] for k in ("xyz", "value", "hole")}
    if top_cut is not None:
        data["value"] = np.minimum(data["value"], top_cut)
    model = est.Model(nugget, partial_sill, ranges, major_direction, semi_direction)
    boundary = est.boundary_from_segments(sstr.read_str(boundary_path)["segments"]) if boundary_path else None
    blocks, report, swaths, warnings = est.estimate(
        data, model, block_size, search_passes or [1.0], min_samples, max_samples, max_per_hole,
        discretisation or [4, 4, 2], idw_power, origin, counts, boundary, z_min, z_max)
    if db["domain"] is None:
        warnings.append("No domain column: the estimate may mix geological domains.")
    csv_bytes = est.to_csv(blocks, block_size, grade, domain)
    with open(output_path, "wb") as f:
        f.write(csv_bytes)
    if plot_path:
        with open(plot_path, "w", encoding="utf-8") as f:
            f.write(est.swath_svg(swaths, f"Swath plot of {grade}" + (f", {domain}" if domain else "")))
    warnings.append("Not a classified resource: classification and reporting (KCMI, JORC) need a Competent Person.")
    settings = {"grade": grade, "domain": domain, "top_cut": top_cut, "composites": len(data["value"]),
                "nugget": nugget, "partial_sill": partial_sill, "ranges": ranges,
                "major_direction": major_direction, "semi_direction": semi_direction,
                "samples_min_max_per_hole": [min_samples, max_samples, max_per_hole]}
    return json.dumps(vario._round({"file": output_path, **({"plot": plot_path} if plot_path else {}),
                                    "settings": settings, **report, "warnings": warnings}),
                      ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- helpers

def _base_polygon(path: str | None, string: int | None, points: list | None,
                  z: float | None) -> tuple[list, float]:
    if (path is None) == (points is None):
        raise ValueError("give the polygon either as a file or as points")
    if path is not None:
        points, file_z = pit.base_from_segments(sstr.read_str(path)["segments"], string)
        return points, file_z if z is None else z
    if z is None:
        raise ValueError("a polygon given as points needs its elevation")
    return points, z


def _check_output(path: str, overwrite: bool, *inputs: str | None) -> str | None:
    """Message for the user if the file exists and may not be overwritten."""
    if not os.path.exists(path):
        return None
    if any(i and os.path.samefile(i, path) for i in inputs):
        raise ValueError("output_path must differ from the input files")
    if not overwrite:
        return f"File exists: {path}. Confirm with the user, then call again with overwrite=true."
    return None


def _ramp(width: float | None, grade_pct: float | None, start: list | None, clockwise: bool,
          landing: float | None) -> dict | None:
    given = [v is not None for v in (width, grade_pct, start)]
    if not all(given):
        if any(given) or landing is not None:
            raise ValueError("a ramp needs its width, grade and start point")
        return None
    return {"width": width, "grade_pct": grade_pct, "start": start, "clockwise": clockwise, "landing": landing}


def _tcl_quote(s: str) -> str:
    return '"' + "".join("\\" + c if c in '\\"$[]' else c for c in s) + '"'


def _tcl_brace(s: str) -> str:
    depth = 0
    for c in s:
        depth += (c == "{") - (c == "}")
        if depth < 0:
            break
    if depth == 0 and not s.endswith("\\"):
        return "{" + s + "}"
    return _tcl_quote(s)


if __name__ == "__main__":
    mcp.run()
