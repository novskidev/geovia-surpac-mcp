"""Offline tests: a fake Surpac Remote Control server backed by a real Tcl interpreter."""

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
