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
