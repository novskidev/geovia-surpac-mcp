"""MCP server: control GEOVIA Surpac from Claude.

Run:  python server.py        (stdio transport)
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import uuid

from mcp.server.mcpserver import MCPServer

import surpac_bridge as sb
import surpac_docs as docs
import surpac_pit as pit
import surpac_str as sstr
import surpac_topo as topos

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
    with a flat ramp_landing per bench (default: ramp width).
    Topography (optional): topo_path, a .str whose points (contours or spot heights) describe the
    ground. Volume, strings and ramp then stop at the ground surface. Without it the ground is
    assumed flat at the top crest. Choose enough benches to get above the highest ground.
    Crests are string 1, toes 2, ramp inner edge 3, ramp outer edge 4, daylight line 5. Set overwrite only after the user confirms."""
    if (base_path is None) == (base_points is None):
        raise ValueError("give either base_path or base_points")
    if base_path is not None:
        points, file_z = pit.base_from_segments(sstr.read_str(base_path)["segments"], base_string)
        z = file_z if base_z is None else base_z
        if os.path.exists(output_path) and os.path.samefile(base_path, output_path):
            raise ValueError("output_path must differ from base_path")
    else:
        if base_z is None:
            raise ValueError("base_points needs base_z")
        points, z = base_points, base_z
    if topo_path and os.path.exists(output_path) and os.path.samefile(topo_path, output_path):
        raise ValueError("output_path must differ from topo_path")
    if os.path.exists(output_path) and not overwrite:
        return f"File exists: {output_path}. Confirm with the user, then call again with overwrite=true."
    given = [v is not None for v in (ramp_width, ramp_grade_pct, ramp_start)]
    if any(given) and not all(given) or ramp_landing is not None and not all(given):
        raise ValueError("a ramp needs ramp_width, ramp_grade_pct and ramp_start")
    ramp = {"width": ramp_width, "grade_pct": ramp_grade_pct, "start": ramp_start, "clockwise": ramp_clockwise,
            "landing": ramp_width if ramp_landing is None else ramp_landing} if all(given) else None
    segments, report = pit.design_pit(points, z, bench_height, batter_angle, berm_width, benches, density, ramp,
                                      topos.Topo(sstr.read_str(topo_path)["segments"]) if topo_path else None)
    sstr.write_str(output_path, segments, name="pit", purpose="conceptual pit design")
    return json.dumps({"file": output_path, **report}, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- helpers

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
