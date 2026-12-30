"""Offline tests: a fake Surpac Remote Control server backed by a real Tcl interpreter."""

import json
import math
import os
import socket
import sys
import tempfile
import threading
import tkinter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import surpac_bridge as sb  # noqa: E402
import surpac_docs as docs  # noqa: E402
import surpac_str as sstr  # noqa: E402


def fake_surpac(port_holder, ready):
    tcl = tkinter.Tcl()
    tcl.eval('set SCL_OK 0; proc SclFunction {name body} { puts "running $name"; return 0 }')
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port_holder.append(srv.getsockname()[1])
    ready.set()
    while True:
        c, _ = srv.accept()
        buf = b""
        while b"TCLSCRIPTEND" not in buf:
            buf += c.recv(65536)
        text = buf.decode("ascii")
        assert text.startswith("RCTL\nTCLSCRIPTBEGIN\n")
        script = text[len("RCTL\nTCLSCRIPTBEGIN\n"): text.index("TCLSCRIPTEND")]
        try:
            res = tcl.eval(script)
        except tkinter.TclError as e:
            res = "TCLERR " + str(e)
        c.sendall(res.encode("utf-8"))
        c.close()


def main():
    ph, ready = [], threading.Event()
    threading.Thread(target=fake_surpac, args=(ph, ready), daemon=True).start()
    ready.wait()
    port = ph[0]

    assert sb.ping(port), "ping failed"

    r = sb.run_tcl(port, 'puts "Halo, Surpac — Ω ⌀"; set x [expr {2+3}]')
    assert r.ok and r.result == "5" and "Halo, Surpac — Ω ⌀" in r.output, r

    r = sb.run_tcl(port, 'set a {braces { and } "quotes" $dollar [brackets]}')
    assert r.ok and r.result == 'braces { and } "quotes" $dollar [brackets]', r

    r = sb.run_tcl(port, "error boom")
    assert not r.ok and r.code == 1 and "boom" in r.result, r

    # puts must be restored after the call
    r = sb.run_tcl(port, "llength [info commands ::__mcp_orig_puts]", capture_puts=False)
    assert r.result == "0", r

    # run_function wrapper from server.py
    import server
    os.environ["SURPAC_PORT"] = str(port)
    out = server.surpac_run_function("ZOOM ALL", "")
    assert "SCL_OK" in out and "running ZOOM ALL" in out, out

    # .str round trip
    p = os.path.join(tempfile.mkdtemp(), "t.str")
    sstr.write_str(p, [{"string": 1, "points": [
        {"x": 0, "y": 0, "z": 10, "desc": ["a"]}, {"x": 100, "y": 0, "z": 10},
        {"x": 100, "y": 50, "z": 10}, {"x": 0, "y": 0, "z": 10}]},
        {"string": 2, "points": [{"x": 5, "y": 5, "z": 1}, {"x": 6, "y": 6, "z": 2}]}])
    d = sstr.read_str(p)
    assert len(d["segments"]) == 2
    st = sstr.segment_stats(d["segments"][0]["points"])
    assert st["closed"] and st["area_plan"] == 2500.0, st
    assert d["segments"][0]["points"][0]["desc"] == ["a"]

    # a failed write must leave the existing file untouched
    with open(p, "rb") as fh:
        before = fh.read()
    for bad in ("\u2300", "ore, high", "two\nlines"):
        try:
            sstr.write_str(p, [{"string": 1, "points": [{"x": 1, "y": 2, "desc": [bad]}]}])
        except ValueError:  # UnicodeEncodeError is a subclass
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
        with open(p, "rb") as fh:
            assert fh.read() == before, bad
    assert before.count(b"\r\n") == before.count(b"\n") and b"\r\r" not in before

    # run_python: silent code is not reported as "did not run", a missing output file is
    real_run_tcl = sb.run_tcl

    def run_script(port, script, **kw):
        exec(bytes.fromhex(script.split("H* ")[1].rstrip("]")).decode("utf-8"), {})
        return sb.TclResult(0, "", "")

    try:
        sb.run_tcl = run_script
        assert "no output file" not in server.surpac_run_python("x = 1")
        assert "hello" in server.surpac_run_python("print('hello')")
        sb.run_tcl = lambda *a, **kw: sb.TclResult(0, "", "")
        assert "no output file" in server.surpac_run_python("x = 1")
    finally:
        sb.run_tcl = real_run_tcl

    # pit design: rectangle against the analytic volume, A(d) = 8000 + 360d + 4d^2
    pit_path = os.path.join(tempfile.mkdtemp(), "pit.str")
    args = dict(bench_height=10, batter_angle=70, berm_width=5, benches=5, density=2.5)
    rect = [[1000, 5000], [1100, 5000], [1100, 5080], [1000, 5080]]
    rep = json.loads(server.surpac_design_pit(pit_path, base_points=rect, base_z=100, **args))
    face = 10 / math.tan(math.radians(70))
    prim = lambda d: 8000 * d + 180 * d ** 2 + 4 * d ** 3 / 3  # noqa: E731
    want = sum((prim(i * (face + 5) + face) - prim(i * (face + 5))) * 10 / face for i in range(5))
    assert abs(rep["total_volume_m3"] - want) < 0.1, (rep["total_volume_m3"], want)
    assert abs(rep["total_tonnes"] - want * 2.5) < 0.1
    assert rep["top_z"] == 150
    assert abs(rep["overall_slope_deg"] - math.degrees(math.atan(50 / (5 * face + 20)))) < 0.01
    segs = sstr.read_str(pit_path)["segments"]
    assert len(segs) == 10 and all(sstr.segment_stats(s["points"])["closed"] for s in segs)
    top = sstr.segment_stats(segs[-1]["points"])
    assert abs(top["area_plan"] - rep["benches"][-1]["crest_area_m2"]) < 1
    assert "File exists" in server.surpac_design_pit(pit_path, base_points=rect, base_z=100, **args)

    # concave base read from a file: outlines stay valid and berms keep their width
    from shapely.geometry import Polygon
    base_path = os.path.join(os.path.dirname(pit_path), "base.str")
    ell = [(0, 0), (120, 0), (120, 40), (50, 40), (50, 100), (0, 100), (0, 0)]
    sstr.write_str(base_path, [{"string": 7, "points": [{"x": x, "y": y, "z": 20} for x, y in ell]}])
    server.surpac_design_pit(pit_path, base_path=base_path, overwrite=True, **args)
    polys = [Polygon([(q["x"], q["y"]) for q in s["points"]]) for s in sstr.read_str(pit_path)["segments"]]
    assert all(q.is_valid for q in polys)
    assert all(b.contains(a) for a, b in zip(polys, polys[1:]))
    for crest, toe in zip(polys[1::2], polys[2::2]):
        assert abs(crest.exterior.distance(toe.exterior) - 5) < 0.01

    # ramp: measure the written strings, for both directions and several starts
    from shapely.geometry import LineString, Point
    plain = rep["total_volume_m3"]
    hexagon = [[150 + 90 * math.cos(k * math.pi / 3), 90 * math.sin(k * math.pi / 3)] for k in range(6)]
    for shape, start, clockwise in ((rect, [1000, 5000], True), (rect, [1000, 5000], False),
                                    (rect, [1060, 5080], True), (hexagon, [240, 0], False)):
        rep = json.loads(server.surpac_design_pit(
            pit_path, base_points=shape, base_z=100, overwrite=True, ramp_width=25, ramp_grade_pct=10,
            ramp_start=start, ramp_clockwise=clockwise, **args))
        if shape is rect:
            assert rep["total_volume_m3"] > plain
        segs = sstr.read_str(pit_path)["segments"]
        rings = [Polygon([(q["x"], q["y"]) for q in s["points"]]) for s in segs if s["string"] in (1, 2)]
        inner, outer = ([(q["x"], q["y"], q["z"]) for q in s["points"]] for s in segs[-2:])
        assert len(rings) == 10 and [s["string"] for s in segs[-2:]] == [3, 4]
        assert all(q.is_valid for q in rings)
        for k in range(5):
            toe, crest = rings[2 * k], rings[2 * k + 1]
            assert crest.buffer(0.03).contains(toe.buffer(face)), (start, clockwise, k)
            if k < 4:
                assert rings[2 * k + 2].buffer(0.03).contains(crest.buffer(5)), (start, clockwise, k)
        outer_line, inner_line = LineString([q[:2] for q in outer]), LineString([q[:2] for q in inner])
        mids = [tuple((u + v) / 2 for u, v in zip(a, b)) for a, b in zip(inner, outer)]
        assert abs(mids[0][2] - 100) < 1e-6 and abs(mids[-1][2] - 150) < 1e-6
        for line, other in ((inner, outer_line), (outer, inner_line)):
            assert min(Point(q[:2]).distance(other) for q in line) > 24.95, (start, clockwise)
        # grade over 5 m or more, so mm rounding in the file does not matter
        j = 0
        for k in range(len(mids)):
            while math.dist(mids[j + 1][:2], mids[k][:2]) >= 5 and j + 1 < k:
                j += 1
            run = sum(math.dist(p[:2], q[:2]) for p, q in zip(mids[j:k], mids[j + 1:k + 1]))
            assert mids[k][2] - mids[j][2] <= run * 0.1 + 0.02, (start, clockwise, k)
        for q in inner + outer:
            k = min(int((q[2] - 100) / 10), 4)
            # inside the crest of its own bench, on rock that the bench below left standing
            assert rings[2 * k + 1].buffer(0.03).contains(Point(q[:2]))
            if k and q[2] - 100 - 10 * k > 0.01:
                assert rings[2 * k - 1].distance(Point(q[:2])) > 4.9, (start, clockwise, q)

    # vertical walls without berms: laps of the ramp touch each other
    rep = json.loads(server.surpac_design_pit(
        pit_path, base_points=rect, base_z=100, overwrite=True, bench_height=10, batter_angle=90, berm_width=0,
        benches=8, ramp_width=12, ramp_grade_pct=8, ramp_start=[1100, 5080]))
    assert rep["ramp"]["narrowest_width_m"] >= 11.98, rep["ramp"]

    # topography
    import numpy as np
    topo_path = os.path.join(os.path.dirname(pit_path), "topo.str")

    def survey(ground, x0=850, x1=1250, y0=4850, y1=5230):
        pts = [{"x": x, "y": y, "z": ground(x, y)} for x in range(x0, x1 + 1, 20) for y in range(y0, y1 + 1, 20)]
        sstr.write_str(topo_path, [{"string": 1, "points": pts}])

    def run_topo(**kw):
        r = json.loads(server.surpac_design_pit(pit_path, base_z=100, topo_path=topo_path, overwrite=True,
                                                **{"base_points": rect, **args, **kw}))
        return r, sstr.read_str(pit_path)["segments"]

    # flat ground at the top crest gives the same pit as no topography; at a berm it stops there
    survey(lambda x, y: 150)
    rep, segs = run_topo()
    assert abs(rep["total_volume_m3"] - plain) < 5, (rep["total_volume_m3"], plain)
    assert abs(rep["topography"]["daylight_area_m2"] - rep["benches"][-1]["crest_area_m2"]) < 1
    assert len(segs) == 11
    survey(lambda x, y: 120)
    rep, segs = run_topo()
    assert abs(rep["total_volume_m3"] - sum(b["volume_m3"] for b in rep["benches"][:2])) < 0.2
    assert abs(rep["topography"]["daylight_area_m2"] - rep["benches"][1]["crest_area_m2"]) < 1

    # vertical walls under sloping ground: mean height times area
    survey(lambda x, y: 130 + 0.1 * (x - 1000))
    rep, _ = run_topo(batter_angle=90, berm_width=0)
    assert abs(rep["total_volume_m3"] - 8000 * 35) < 20, rep["total_volume_m3"]
    assert abs(rep["topography"]["daylight_area_m2"] - 8000) < 1

    # sloping ground over benched walls, against a pit surface computed point by point
    plane = lambda x, y: 125 + 0.08 * (x - 1050) + 0.05 * (y - 5040)  # noqa: E731
    survey(plane)
    rep, segs = run_topo()
    gx, gy = np.meshgrid(np.arange(900.25, 1200, 0.5), np.arange(4900.25, 5180, 0.5))
    d = np.maximum.reduce([1000 - gx, gx - 1100, 5000 - gy, gy - 5080, np.zeros_like(gx)])
    bench = np.floor(d / (face + 5))
    pit_z = 100 + 10 * bench + np.minimum((d - bench * (face + 5)) / face, 1) * 10
    depth = np.maximum(plane(gx, gy) - pit_z, 0)
    assert abs(rep["total_volume_m3"] / (depth.sum() / 4) - 1) < 0.002, (rep["total_volume_m3"], depth.sum() / 4)
    assert abs(rep["topography"]["daylight_area_m2"] / ((depth > 0).sum() / 4) - 1) < 0.01
    assert any(not sstr.segment_stats(s["points"])["closed"] for s in segs if s["string"] == 1)
    for s in segs:
        for q in s["points"]:
            gap = plane(q["x"], q["y"]) - q["z"]
            assert abs(gap) < 0.02 if s["string"] == 5 else gap > -0.02, (s["string"], q)

    # the ramp ends on the ground, at full width
    no_ramp = rep["total_volume_m3"]
    rep, segs = run_topo(ramp_width=25, ramp_grade_pct=10, ramp_start=[1000, 5000])
    assert rep["total_volume_m3"] > no_ramp
    x, y, z = rep["ramp"]["exit_xyz"]
    assert abs(plane(x, y) - z) < 0.02, rep["ramp"]
    a, b = (s["points"][-1] for s in segs if s["string"] in (3, 4))
    # the layout may be a little wider, to keep 25 m where the wall runs askew
    assert 24.95 < math.dist((a["x"], a["y"]), (b["x"], b["y"])) < 28

    # too few benches, a survey that is too small, a base above ground
    for kw, area in ((dict(benches=1), {}), ({}, dict(x0=990, x1=1110, y0=4990, y1=5090)), (dict(base_z=300), {})):
        survey(plane, **area)
        try:
            server.surpac_design_pit(pit_path, base_points=rect, topo_path=topo_path, overwrite=True,
                                     **{"base_z": 100, **args, **kw})
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {kw} {area}")

    # dump on flat ground: A(d) = 30000 + 700d + pi d^2 around a 200 x 150 platform
    dump_path = os.path.join(os.path.dirname(pit_path), "dump.str")
    top = [[950, 4970], [1150, 4970], [1150, 5120], [950, 5120]]
    dargs = dict(lift_height=10, face_angle=37, berm_width=8, lifts=3)

    def run_dump(**kw):
        r = json.loads(server.surpac_design_dump(dump_path, overwrite=True,
                                                 **{"top_points": top, "top_z": 160, **dargs, **kw}))
        return r, sstr.read_str(dump_path)["segments"]

    dface = 10 / math.tan(math.radians(37))
    prim = lambda d: 30000 * d + 350 * d ** 2 + math.pi * d ** 3 / 3  # noqa: E731
    want = sum((prim(i * (dface + 8) + dface) - prim(i * (dface + 8))) * 10 / dface for i in range(3))
    rep, segs = run_dump(swell_pct=25, waste_bcm=1e6)
    flat_dump = rep["dump_volume_m3"]
    assert abs(flat_dump / want - 1) < 1e-4, (flat_dump, want)
    assert abs(rep["capacity_bcm"] - flat_dump / 1.25) < 0.1 and rep["waste_loose_m3"] == 1250000
    assert rep["waste_fits"] == (1250000 <= flat_dump)
    assert not run_dump(swell_pct=25, waste_bcm=flat_dump)[0]["waste_fits"]
    assert [(s["string"], s["points"][0]["z"]) for s in segs] == [
        (1, 160), (2, 150), (1, 150), (2, 140), (1, 140), (2, 130)]
    assert segs[0]["points"][0]["desc"] == ["crest", "lift 1"]

    # dump on sloping ground, against a dump surface computed point by point
    survey(plane, 700, 1400, 4700, 5400)
    rep, segs = run_dump(topo_path=topo_path, lifts=6)
    gx, gy = np.meshgrid(np.arange(750.25, 1350, 0.5), np.arange(4750.25, 5350, 0.5))
    d = np.hypot(np.maximum.reduce([950 - gx, gx - 1150, np.zeros_like(gx)]),
                 np.maximum.reduce([4970 - gy, gy - 5120, np.zeros_like(gx)]))
    lift = np.floor(d / (dface + 8))
    dump_z = 160 - 10 * lift - np.minimum((d - lift * (dface + 8)) / dface, 1) * 10
    thick = np.maximum(dump_z - plane(gx, gy), 0)
    assert abs(rep["dump_volume_m3"] / (thick.sum() / 4) - 1) < 0.002, (rep["dump_volume_m3"], thick.sum() / 4)
    assert abs(rep["topography"]["footprint_m2"] / ((thick > 0).sum() / 4) - 1) < 0.01
    for s in segs:
        for q in s["points"]:
            gap = q["z"] - plane(q["x"], q["y"])
            assert abs(gap) < 0.02 if s["string"] == 5 else gap > -0.02, (s["string"], q)

    # dump ramp: from the platform down to the ground, climbing in the requested direction
    no_ramp = rep["dump_volume_m3"]
    for clockwise in (True, False):
        rep, segs = run_dump(topo_path=topo_path, lifts=8, ramp_width=25, ramp_grade_pct=8,
                             ramp_top=[1150, 4970], ramp_clockwise=clockwise)
        assert rep["dump_volume_m3"] > no_ramp
        x, y, z = rep["ramp"]["bottom_xyz"]
        assert abs(plane(x, y) - z) < 0.02, rep["ramp"]
        a, b = ([(q["x"], q["y"], q["z"]) for q in s["points"]] for s in segs if s["string"] in (3, 4))
        assert a[0][2] == 160 and all(p[2] >= q[2] for p, q in zip(a, a[1:]))
        assert min(Point(q[:2]).distance(LineString([p[:2] for p in b])) for q in a) > 24.95
        up = LineString([p[:2] for p in a[::-1]])
        cx, cy = 1050, 5045
        turn = sum((p[0] - cx) * (q[1] - cy) - (q[0] - cx) * (p[1] - cy)
                   for p, q in zip(up.coords, up.coords[1:]))
        assert (turn < 0) == clockwise

    for kw in (dict(lifts=1), dict(top_z=100), dict(face_angle=90), dict(waste_bcm=5), dict(lifts=0),
               dict(ramp_width=25), dict(top_z=None)):
        try:
            server.surpac_design_dump(dump_path, overwrite=True, topo_path=topo_path,
                                      **{"top_points": top, "top_z": 160, **dargs, "lifts": 6, **kw})
        except ValueError as e:
            assert "pit" not in str(e).split(), e
        else:
            raise AssertionError(f"accepted {kw}")

    for bad in (dict(ramp_width=25), dict(ramp_width=25, ramp_grade_pct=10, ramp_start=[0, 0])):
        try:  # incomplete ramp, then a ramp on the concave base
            server.surpac_design_pit(pit_path, base_path=base_path, overwrite=True, **{**args, **bad})
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad}")

    for bad in (dict(batter_angle=0), dict(bench_height=-1), dict(benches=0), dict(berm_width=float("nan"))):
        try:
            server.surpac_design_pit(pit_path, base_path=base_path, overwrite=True, **{**args, **bad})
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad}")

    # drillholes: clean data, one straight inclined hole and one bending along a circle
    import csv
    import random
    ddir = tempfile.mkdtemp()
    names = {k: os.path.join(ddir, k + ".csv") for k in ("collar", "survey", "assay")}

    def table(name, *rows, sep=","):
        with open(names[name], "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, delimiter=sep).writerows(rows)

    paths = {k + "_path": v for k, v in names.items()}
    rng = random.Random(3)
    collar = [["HoleID", "Easting", "Northing", "RL", "EOH"],
              ["A1", 1000, 5000, 100, 60], ["A2", 1100, 5000, 110, 90]]
    survey = [["HoleID", "Depth", "Azimuth", "Dip"], ["A1", 0, 90, -60], ["A2", 0, 0, -90], ["A2", 90, 0, -30]]
    assay = [["HoleID", "From", "To", "SampleID", "Au", "Cu_pct"]]
    for hole, end in (("A1", 60), ("A2", 90)):
        at = 0.0
        while at < end:
            to = min(end, round(at + rng.choice((0.4, 0.7, 1, 1.5, 2.3)), 1))
            assay.append([hole, at, to, 1000 + len(assay), round(rng.lognormvariate(0, 0.6), 3),
                          round(rng.uniform(0, 2), 3)])
            at = to
    table("collar", *collar), table("survey", *survey), table("assay", *assay)
    rep = json.loads(server.surpac_validate_drillholes(**paths))
    assert rep["valid"] and not rep["notes"], rep
    # A2 really does bend that much
    assert [(e["issue"][:12], e["count"]) for e in rep["warnings"]] == [("bend sharper", 1)], rep["warnings"]
    assert list(rep["grades"]) == ["Au", "Cu_pct"]

    comp_path = os.path.join(ddir, "comp.csv")
    rep = json.loads(server.surpac_composite_drillholes(comp_path, length=2, **paths))
    with open(comp_path, encoding="utf-8") as fh:
        comps = list(csv.DictReader(fh))
    assert rep["composites"] == len(comps) == 75
    for c in comps:
        f, t, mid = float(c["from"]), float(c["to"]), (float(c["from"]) + float(c["to"])) / 2
        # grade by sampling every 10 cm, the resolution of the intervals
        got = []
        for k in range(round((t - f) * 10)):
            d_ = f + 0.05 + k * 0.1
            got += [r[4] for r in assay[1:] if r[0] == c["hole_id"] and r[1] < d_ < r[2]]
        assert abs(float(c["Au"]) - sum(got) / len(got)) < 1e-4, c
        if c["hole_id"] == "A1":
            want = 1000 + mid * 0.5, 5000, 100 - mid * math.sin(math.radians(60))
        else:  # 60 degrees of a circle over 90 m
            r_, w_ = 90 / math.radians(60), mid / 90 * math.radians(60)
            want = 1100, 5000 + r_ * (1 - math.cos(w_)), 110 - r_ * math.sin(w_)
        assert math.dist(want, [float(c[k]) for k in "xyz"]) < 0.002, (c, want)
    for m in rep["length_weighted_mean"].values():
        assert m["samples"] == m["composites"] and m["sampled_length_kept_pct"] == 100
    assert "File exists" in server.surpac_composite_drillholes(comp_path, length=2, **paths)
    comp_str = os.path.join(ddir, "comp.str")
    server.surpac_composite_drillholes(comp_str, length=2, **paths)
    segs = sstr.read_str(comp_str)["segments"]
    assert [len(s["points"]) for s in segs] == [30, 45]
    q = segs[0]["points"][0]
    assert q["desc"] == ["A1", "0.000", "2.000", comps[0]["Au"], comps[0]["Cu_pct"]]
    assert abs(q["x"] - float(comps[0]["x"])) < 0.001 and abs(q["y"] - float(comps[0]["y"])) < 0.001

    # semicolons, decimal commas, positive dip down, own column names
    comma = lambda rows: [[str(v).replace(".", ",") if isinstance(v, float) else v for v in r] for r in rows]  # noqa: E731
    table("survey", ["BH", "m", "Azimuth", "Tilt"], *[[*r[:3], -r[3]] for r in survey[1:]], sep=";")
    table("assay", *comma(assay), sep=";")
    opts = dict(columns={"survey": {"hole": "BH", "depth": "m", "dip": "Tilt"}})
    assert "UPWARDS" in str(json.loads(server.surpac_validate_drillholes(**paths, **opts))["notes"])
    server.surpac_composite_drillholes(comp_path, length=2, overwrite=True, dip_down_negative=False, **paths, **opts)
    with open(comp_path, encoding="utf-8") as fh:
        assert list(csv.DictReader(fh)) == comps

    # grades: detection limits, missing codes, coverage
    table("collar", collar[0], ["B1", 0, 0, 0, 7])
    table("survey", survey[0], ["B1", 0, 0, -90])
    table("assay", ["HoleID", "From", "To", "Au"], ["B1", 0, 1, "<0.02"], ["B1", 1, 2, 1], ["B1", 2, 3, -0.02],
          ["B1", 3, 4, -999], ["B1", 4, 5, ""], ["B1", 6, 7, 4])
    for mode, want in (("half", [0.505, 0.01, 4]), ("zero", [0.5, 0, 4]), ("missing", [1, 4])):
        server.surpac_composite_drillholes(comp_path, length=2, below_detection=mode, overwrite=True, **paths)
        with open(comp_path, encoding="utf-8") as fh:
            assert [float(r["Au"]) for r in csv.DictReader(fh)] == want, mode
    rep = json.loads(server.surpac_composite_drillholes(comp_path, length=2, min_coverage=1, overwrite=True, **paths))
    assert rep["composites"] == 1 and rep["dropped_short_or_unsampled"] == 3, rep

    # planted errors are all found, and nothing else
    table("collar", collar[0], *[[h, i * 50, 0, 100, 10] for i, h in enumerate(
        ("OK", "DUP", "OVER", "GAP", "DEEP", "NOSURV", "NOASSAY", "REV", "TWICE", "DIP", "ST"))], ["DUP", 1, 1, 1, 10])
    table("survey", survey[0], *[[h, 0, 0, -90] for h in
                                 ("OK", "DUP", "OVER", "GAP", "DEEP", "NOASSAY", "REV", "TWICE", "ST", "GHOST1")],
          ["DIP", 0, 0, -95], ["ST", 0, 0, -80])
    good = lambda h: [[h, 0, 5, 1], [h, 5, 10, 2]]  # noqa: E731
    table("assay", ["HoleID", "From", "To", "Au"], *good("OK"), *good("DUP"), *good("NOSURV"), *good("DIP"),
          *good("ST"), ["OVER", 0, 6, 1], ["OVER", 5, 10, 1], ["GAP", 0, 4, 1], ["GAP", 5, 10, 1],
          ["DEEP", 0, 11, 1], ["REV", 5, 0, 1], ["REV", 0, 10, 1], *good("TWICE"), ["TWICE", 5, 10, 2],
          ["GHOST2", 0, 1, 1])
    rep = json.loads(server.surpac_validate_drillholes(**paths))
    found = {e["issue"]: e["count"] for e in rep["errors"]}
    assert found == {"duplicate collar": 1, "survey for a hole without collar": 1, "azimuth or dip out of range": 1,
                     "duplicate survey depth": 1, "hole without usable survey": 2, "assay deeper than the hole": 1,
                     "interval missing or from not smaller than to": 1, "assay for a hole without collar": 1,
                     "overlapping intervals": 1, "duplicate interval": 1}, found
    assert {e["issue"]: e["count"] for e in rep["warnings"]} == {"interval not sampled": 1, "hole without assays": 1}
    assert not rep["valid"]
    os.remove(comp_path)
    try:
        server.surpac_composite_drillholes(comp_path, length=2, **paths)
    except ValueError:
        assert not os.path.exists(comp_path)
    else:
        raise AssertionError("composited data with errors")
    rep = json.loads(server.surpac_composite_drillholes(comp_path, length=2, skip_bad_holes=True, **paths))
    assert rep["holes_used"] == 2 and "OVER" in rep["holes_skipped"]

    # domains: from a geology file, against sampling every 10 cm
    names["geology"] = os.path.join(ddir, "geology.csv")
    geo_path = names["geology"]
    table("collar", *collar), table("survey", *survey), table("assay", *assay)
    geo = [["A1", 0, 12.3, "WASTE"], ["A1", 12.3, 20, "ORE"], ["A1", 20, 31.7, "ORE"], ["A1", 31.7, 60, "WASTE"],
           ["A2", 0, 40.4, "WASTE"], ["A2", 40.4, 41.1, "ORE"], ["A2", 41.1, 80, "WASTE"]]
    table("geology", ["HoleID", "From", "To", "Lith"], *geo)
    rep = json.loads(server.surpac_validate_drillholes(geology_path=geo_path, **paths))
    assert rep["valid"] and rep["domain_length_m"] == {"ORE": 20.1, "WASTE": 119.9}, rep
    assert {"assay crosses a domain contact", "assay without a domain (fully or partly)"} <= {
        e["issue"] for e in rep["warnings"]}
    rep = json.loads(server.surpac_composite_drillholes(comp_path, length=2, geology_path=geo_path,
                                                        overwrite=True, **paths))
    with open(comp_path, encoding="utf-8") as fh:
        comps = list(csv.DictReader(fh))
    for c in comps:
        f, t = float(c["from"]), float(c["to"])
        assert any(g[0] == c["hole_id"] and g[3] == c["domain"] for g in geo)
        got = []
        for k in range(round((t - f) * 10)):
            d_ = f + 0.05 + k * 0.1
            assert [g[3] for g in geo if g[0] == c["hole_id"] and g[1] < d_ < g[2]] == [c["domain"]], (c, d_)
            got += [r[4] for r in assay[1:] if r[0] == c["hole_id"] and r[1] < d_ < r[2]]
        assert abs(float(c["Au"]) - sum(got) / len(got)) < 1e-4, c
    ore = [float(c["from"]) for c in comps if c["domain"] == "ORE"]
    # restarts at the contact, runs through the join at 20 m; 0.7 m of ore in A2 is too short
    assert ore == [round(12.3 + 2 * k, 1) for k in range(10)], ore
    assert rep["by_domain"]["ORE"]["composites"] == 10
    assert abs(rep["by_domain"]["ORE"]["Au"]["sampled_length_kept_pct"] - 100 * 19.4 / 20.1) < 0.06
    assert rep["assay_length_without_domain_m"] == 10
    server.surpac_composite_drillholes(comp_str, length=2, geology_path=geo_path, overwrite=True, **paths)
    assert sstr.read_str(comp_str)["segments"][0]["points"][0]["desc"][:4] == ["A1", "0.000", "2.000", "WASTE"]

    # the same domains as an assay column; noted but unused until mapped
    whole = [["A1", 0, 30, "WASTE"], ["A1", 30, 60, "ORE"], ["A2", 0, 90, "ORE"]]
    fine = [[h, k, k + 1, k % 7, "WASTE" if h == "A1" and k < 30 else "ORE"]
            for h, n in (("A1", 60), ("A2", 90)) for k in range(n)]
    table("geology", ["HoleID", "From", "To", "Lith"], *whole)
    table("assay", ["HoleID", "From", "To", "Au", "Zone"], *fine)
    results = []
    for kw in (dict(geology_path=geo_path), dict(columns={"assay": {"domain": "Zone"}})):
        server.surpac_composite_drillholes(comp_path, length=4, overwrite=True, **paths, **kw)
        with open(comp_path, encoding="utf-8") as fh:
            results.append(list(csv.DictReader(fh)))
    assert results[0] == results[1] and {c["domain"] for c in results[0]} == {"ORE", "WASTE"}
    assert "Zone" in str(json.loads(server.surpac_validate_drillholes(**paths))["notes"])

    table("geology", ["HoleID", "From", "To", "Lith"], ["A1", 0, 30, "Ore"], ["A1", 29, 60, "ORE"], ["A2", 5, 5, "ORE"],
          ["A9", 0, 5, "ORE"])
    rep = json.loads(server.surpac_validate_drillholes(geology_path=geo_path, **paths))
    assert {e["issue"] for e in rep["errors"]} == {
        "overlapping geology intervals", "geology interval missing or from not smaller than to",
        "geology for a hole without collar"}, rep["errors"]
    assert "domain written in several ways, kept as separate domains" in {e["issue"] for e in rep["warnings"]}

    # variogram: experimental values against a plain double loop
    import surpac_vario as vario
    vpath = os.path.join(ddir, "vario.csv")
    spots = [(i * 10 + rng.uniform(-3, 3), rng.uniform(-20, 20)) for i in range(12)]
    pts = [[f"H{i}", *spots[i], -k * 2.0, round(rng.lognormvariate(0, 0.5), 3)]
           for i in range(12) for k in range(10)]
    with open(vpath, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["hole_id", "x", "y", "z", "Au"], *pts])
    plot = os.path.join(ddir, "v.svg")
    rep = json.loads(server.surpac_variogram(vpath, "Au", directions=[[90, 0], [30, -40]], lag=12, lags=5,
                                             bandwidth=15, plot_path=plot))
    vec = lambda az, dip: (math.cos(math.radians(dip)) * math.sin(math.radians(az)),  # noqa: E731
                           math.cos(math.radians(dip)) * math.cos(math.radians(az)), math.sin(math.radians(dip)))
    for name, lag_, n_lags, unit in (("downhole", 2, None, None), ("omnidirectional", 12, 5, None),
                                     ("azimuth 90 dip 0", 12, 5, vec(90, 0)), ("azimuth 30 dip -40", 12, 5, vec(30, -40))):
        bins = {}
        for i, p in enumerate(pts):
            for q in pts[i + 1:]:
                delta = [p[k] - q[k] for k in (1, 2, 3)]
                dist = math.hypot(*delta)
                if name == "downhole" and p[0] != q[0]:
                    continue
                if unit:
                    along = abs(sum(u * v for u, v in zip(unit, delta)))
                    if along < dist * math.cos(math.radians(22.5)) or dist ** 2 - along ** 2 > 225:
                        continue
                bins.setdefault(round(dist / lag_), []).append((dist, (p[4] - q[4]) ** 2 / 2))
        got = rep["experimental"][name]["points"]
        want = [bins[k] for k in sorted(bins) if n_lags is None or k <= n_lags]
        want = want[:len(got)] if n_lags is None else want
        assert len(got) >= 3 and [p["pairs"] for p in got] == [len(b) for b in want], (name, got)
        for p, b in zip(got, want):
            assert abs(p["gamma"] / (sum(v[1] for v in b) / len(b)) - 1) < 1e-4, (name, p)
            assert abs(p["distance"] / (sum(v[0] for v in b) / len(b)) - 1) < 1e-4, (name, p)
    import xml.dom.minidom
    xml.dom.minidom.parse(plot)
    assert "File exists" in server.surpac_variogram(vpath, "Au", plot_path=plot)

    # the fit recovers a model from its own values
    exact = [{"name": n, "points": [{"distance": h, "gamma": 0.6 + 1.4 * float(vario.spherical(h, a)), "pairs": 100}
                                    for h in np.arange(1, 16) * s]} for n, s, a in (("d", 2, 18), ("e", 10, 80), ("n", 10, 45))]
    m = vario.fit(exact, 2.0)
    assert abs(m["nugget"] - 0.6) < 0.06 and abs(m["total_sill"] - 2) < 0.05, m
    assert all(abs(m["ranges_m"][n] / a - 1) < 0.06 for n, a in (("d", 18), ("e", 80), ("n", 45))), m
    assert not m["unreliable"]

    # simulated grades, ranges 100 (east), 60 (north), 20 (down): a narrow tolerance finds them
    grid = np.array([(i * 25, j * 25, k * -2.0) for i in range(9) for j in range(7) for k in range(12)])
    cov = np.array([0.8 * (1 - vario.spherical(np.sqrt((((grid - q) / (100, 60, 20)) ** 2).sum(axis=1)), 1)) for q in grid])
    chol = np.linalg.cholesky(cov + 0.2 * np.eye(len(grid)))
    gen, found = np.random.default_rng(5), []
    for _ in range(9):
        _, m, notes = vario.analyse(grid, 5 + chol @ gen.standard_normal(len(grid)), np.repeat(np.arange(63), 12),
                                    [[90, 0], [0, 0]], angle_tolerance=5)
        assert not any("tolerance mixes" in w for w in notes)
        found.append([m["ranges_m"]["azimuth 90 dip 0"], m["ranges_m"]["azimuth 0 dip 0"]])
    east, north = np.median(found, axis=0)
    assert 80 < east < 125 and 48 < north < 75, (east, north)

    # several domains: statistics only, until one is chosen; capping
    with open(vpath, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["hole_id", "x", "y", "z", "domain", "Au"],
                                  *[[*p[:4], "ORE" if p[3] > -9 else "WASTE", p[4]] for p in pts]])
    rep = json.loads(server.surpac_variogram(vpath, "Au"))
    assert set(rep["domains"]) == {"ORE", "WASTE"} and "proposed_model" not in rep
    rep = json.loads(server.surpac_variogram(vpath, "Au", domain="ORE", top_cut=1.0))
    ore = [p[4] for p in pts if p[3] > -9]
    assert rep["statistics"]["count"] == len(ore) == 60 and abs(rep["statistics"]["mean"] - sum(ore) / 60) < 1e-4
    assert rep["top_cut_applied"]["composites_cut"] == sum(v > 1 for v in ore)
    for kw in (dict(domain="X"), dict(domain="ORE", lag=-1), dict(domain="ORE", directions=[[0, 95]]), dict(domain="ORE", top_cut=0)):
        try:
            server.surpac_variogram(vpath, "Au", **kw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {kw}")

    # block kriging against a plain solution, in a rotated and dipping ellipsoid
    import surpac_estimate as est
    major, semi = [30, -20], [120, 0]
    ax1, ax2 = vec(*major), vec(*semi)
    ax3 = np.cross(ax1, ax2)
    nug, sil, rg = 0.2, 0.9, [70, 40, 15]
    ns = np.random.default_rng(11)
    P = np.column_stack([ns.uniform(0, 60, 40), ns.uniform(0, 60, 40), ns.uniform(-20, 0, 40)])
    V = ns.lognormal(size=40)

    def cov(p, q):
        delta = np.subtract(p, q)
        r = min(1, math.sqrt(sum((float(np.dot(delta, a)) / g) ** 2 for a, g in zip((ax1, ax2, ax3), rg))))
        return sil * (1 - 1.5 * r + 0.5 * r ** 3)

    disc = [(x, y, z) for x in (-2.5, 2.5) for y in (-2.5, 2.5) for z in (-1, 1)]
    blocks, _, _, _ = est.estimate({"xyz": P, "value": V, "hole": np.arange(40)}, est.Model(nug, sil, rg, major, semi),
                                   [10, 10, 4], [1.0], 3, 8, 8, [2, 2, 2], 2)
    assert len(blocks["ok"]) > 100
    for i in range(0, len(blocks["ok"]), 17):
        c = blocks["xyz"][i]
        near = sorted((1.5 if cov(c, p) <= 0 else -cov(c, p), k) for k, p in enumerate(P))
        ks = [k for v, k in near if v < 0][:8]
        A = np.array([[cov(P[a], P[b]) + nug * (a == b) for b in ks] + [1] for a in ks] + [[1] * len(ks) + [0]])
        rhs = [np.mean([cov(P[a], c + np.array(o)) for o in disc]) for a in ks] + [1]
        w = np.linalg.solve(A, rhs)
        assert blocks["samples"][i] == len(ks)
        assert abs(blocks["ok"][i] - max(0, w[:-1] @ V[ks])) < 1e-6
        own = np.mean([[cov(a, b) for a in disc] for b in disc])
        assert abs(blocks["variance"][i] - (own - w @ rhs)) < 1e-6
        dv = np.array([[cov(P[a], P[b]) + nug * (a == b) for b in ks] for a in ks])
        assert abs(blocks["slope"][i] - (w[:-1] @ rhs[:-1]) / (w[:-1] @ dv @ w[:-1])) < 1e-5
        assert blocks["nn"][i] == V[ks[0]]

    # equal grades stay equal; samples per hole are limited; limits and domains are respected
    epath, bpath = os.path.join(ddir, "blocks.csv"), os.path.join(ddir, "limit.str")
    cpath = os.path.join(ddir, "est.csv")
    with open(cpath, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["hole_id", "x", "y", "z", "domain", "Au"],
                                  *[[f"H{i}{j}", i * 25, j * 25, -k * 2 - 1, d, g] for i in range(4) for j in range(4)
                                    for k in range(20) for d, g in [("ORE", 3) if k < 10 else ("WASTE", 0.1)]]])
    sstr.write_str(bpath, [{"string": 1, "points": [{"x": x, "y": y, "z": 0} for x, y in
                                                   ((0, 0), (50, 0), (50, 75), (0, 75), (0, 0))]}])
    eargs = dict(composites_path=cpath, grade="Au", block_size=[12.5, 12.5, 4], nugget=0.2, partial_sill=0.8,
                 ranges=[60, 60, 20], major_direction=[90, 0], semi_direction=[0, 0], domain="ORE")
    rep = json.loads(server.surpac_estimate_blocks(epath, boundary_path=bpath, z_min=-12, plot_path=plot,
                                                   overwrite=True, **eargs))
    xml.dom.minidom.parse(plot)
    with open(epath, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == rep["blocks_estimated"] == 4 * 6 * 3, rep
    for r in rows:
        assert abs(float(r["Au_ok"]) - 3) < 1e-4 and float(r["Au_idw"]) == float(r["Au_nn"]) == 3, r
        assert 0 < float(r["x"]) < 50 and float(r["z"]) >= -12 and r["domain"] == "ORE"
        assert int(r["samples"]) <= 4 * int(r["holes"])
    assert "File exists" in server.surpac_estimate_blocks(epath, **eargs)
    for kw in (dict(domain=None), dict(semi_direction=[60, 0]), dict(ranges=[60, 0, 20]), dict(block_size=[0, 5, 5]),
               dict(block_size=[0.1, 0.1, 0.1]), dict(min_samples=20), dict(search_passes=[0.01]),
               dict(origin=[0, 0, 0]), dict(top_cut=-1)):
        try:
            server.surpac_estimate_blocks(epath, overwrite=True, **{**eargs, **kw})
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {kw}")

    # docs
    if docs.docs_root():
        hits = docs.search("SclFunction", section="scl", limit=3)
        assert hits and hits[0]["topic"].startswith("scl/"), hits
        assert "SclFunction" in docs.read("function")
    else:
        print("SKIPPED docs tests: Surpac manual not found")

    print("ALL OFFLINE TESTS PASSED")


if __name__ == "__main__":
    main()
