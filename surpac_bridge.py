"""Low-level bridge to a running GEOVIA Surpac via its built-in Remote Control socket.

Surpac (see refman: scl/remoteControl_guide.htm) listens on a TCP port and accepts
one Tcl/SCL script per connection:

    RCTL\n
    TCLSCRIPTBEGIN\n
    <script>
    TCLSCRIPTEND

and replies with the script's result. The port is published in a named shared
memory block "GemcomSharedMemory<pid>".

To stay independent of Surpac's socket encoding, the user script is sent
hex-encoded (UTF-8) and the reply comes back hex-encoded too.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import socket
import struct
import subprocess
from dataclasses import dataclass, field

SURPAC_EXE_NAMES = ("surpac2.exe",)
DEFAULT_TIMEOUT = 120.0

_SEP = "\x1f"  # unit separator between reply fields


@dataclass
class SurpacInstance:
    pid: int
    port: int | None = None
    version: str | None = None
    home: str | None = None  # install dir, e.g. ...\Surpac\792_x64
    source: str = ""  # how the port was found
    candidate_ports: list[int] = field(default_factory=list)


# --------------------------------------------------------------------------- discovery

def list_surpac_pids() -> list[int]:
    pids: list[int] = []
    for exe in SURPAC_EXE_NAMES:
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="oem", errors="replace", timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except Exception:
            continue
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == exe:
                try:
                    pids.append(int(parts[1]))
                except ValueError:
                    pass
    return pids


def _read_shared_memory(pid: int, size: int = 1024) -> bytes | None:
    if os.name != "nt":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wt.HANDLE
    k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    FILE_MAP_READ = 0x0004
    h = k32.OpenFileMappingW(FILE_MAP_READ, False, f"GemcomSharedMemory{pid}")
    if not h:
        return None
    try:
        addr = k32.MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0)
        if not addr:
            return None
        try:
            return ctypes.string_at(addr, size)
        finally:
            k32.UnmapViewOfFile(addr)
    finally:
        k32.CloseHandle(h)


def _parse_shared_memory(buf: bytes) -> tuple[int | None, str | None]:
    """Return (port, version). Field widths are documented ambiguously
    ("int, 8 byte aligned"), so try both 4- and 8-byte layouts after the name."""
    for name in (b"Surpac", b"Quarry", b"MineSched", b"Xplorpac"):
        off = buf.find(name)
        if off < 0:
            continue
        base = off + 64
        for width, fmt in ((8, "<q"), (4, "<i")):
            try:
                vals = [struct.unpack_from(fmt, buf, base + i * width)[0] for i in range(4)]
            except struct.error:
                continue
            major, minor, maint, port = vals
            if 1 <= port <= 65535 and 0 <= major < 10000 and 0 <= minor < 1000:
                return port, f"{major}.{minor}.{maint}"
    return None, None


def _listening_ports(pid: int) -> list[int]:
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, encoding="oem", errors="replace", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:
        return []
    ports = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 5 and cols[-1] == str(pid) and cols[3].upper() in ("LISTENING", "ПРОСЛУШИВАНИЕ"):
            m = re.search(r":(\d+)$", cols[1])
            if m:
                ports.append(int(m.group(1)))
    return sorted(set(ports))


def process_path(pid: int) -> str | None:
    if os.name != "nt":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return None
    finally:
        k32.CloseHandle(h)


def install_dir(pid: int) -> str | None:
    """...\\Surpac\\792_x64\\x64\\bin\\surpac2.exe -> ...\\Surpac\\792_x64"""
    p = process_path(pid)
    if not p:
        return None
    return os.path.dirname(os.path.dirname(os.path.dirname(p)))


def discover(pid: int | None = None) -> list[SurpacInstance]:
    pids = [pid] if pid else list_surpac_pids()
    found = []
    for p in pids:
        inst = SurpacInstance(pid=p, home=install_dir(p))
        buf = _read_shared_memory(p)
        if buf:
            port, ver = _parse_shared_memory(buf)
            if port:
                inst.port, inst.version, inst.source = port, ver, "shared-memory"
        if inst.port is None:
            inst.candidate_ports = _listening_ports(p)
            inst.source = "netstat" if inst.candidate_ports else "not-found"
        found.append(inst)
    return found


# --------------------------------------------------------------------------- transport

def _send_raw(port: int, script: str, timeout: float, host: str = "127.0.0.1") -> str:
    msg = "RCTL\nTCLSCRIPTBEGIN\n" + script + "\nTCLSCRIPTEND\n"
    with socket.create_connection((host, port), timeout=10) as s:
        s.settimeout(timeout)
        s.sendall(msg.encode("ascii"))
        chunks = []
        while True:
            try:
                data = s.recv(65536)
            except socket.timeout:
                raise TimeoutError(f"Surpac did not answer within {timeout:.0f}s")
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks).decode("utf-8", errors="replace")


def _wrap(user_script: str, capture_puts: bool) -> str:
    hexscript = user_script.encode("utf-8").hex()
    capture = "1" if capture_puts else "0"
    # Pure-ASCII wrapper; Tcl 8.5 compatible.
    return f"""
set ::__mcp_out ""
set ::__mcp_cap {capture}
set ::__mcp_src [encoding convertfrom utf-8 [binary format H* {hexscript}]]
if {{$::__mcp_cap && [llength [info commands ::__mcp_orig_puts]] == 0}} {{
  rename ::puts ::__mcp_orig_puts
  proc ::puts {{args}} {{
    set a $args
    set nl 1
    if {{[lindex $a 0] eq "-nonewline"}} {{ set nl 0; set a [lrange $a 1 end] }}
    if {{[llength $a] == 1}} {{
      append ::__mcp_out [lindex $a 0]
      if {{$nl}} {{ append ::__mcp_out "\\n" }}
    }} elseif {{[llength $a] == 2 && [lindex $a 0] in {{stdout stderr}}}} {{
      append ::__mcp_out [lindex $a 1]
      if {{$nl}} {{ append ::__mcp_out "\\n" }}
    }}
    uplevel 1 [linsert $args 0 ::__mcp_orig_puts]
  }}
}}
set ::__mcp_code [catch {{uplevel #0 $::__mcp_src}} ::__mcp_res]
if {{$::__mcp_code == 1}} {{ set ::__mcp_res "$::__mcp_res\\n\\n--- errorInfo:\\n$::errorInfo" }}
if {{[llength [info commands ::__mcp_orig_puts]]}} {{
  rename ::puts {{}}
  rename ::__mcp_orig_puts ::puts
}}
binary scan [encoding convertto utf-8 "MCPv1{_SEP}$::__mcp_code{_SEP}$::__mcp_res{_SEP}$::__mcp_out"] H* ::__mcp_hex
set ::__mcp_reply "MCPHEX:$::__mcp_hex:END"
"""


@dataclass
class TclResult:
    code: int          # 0 ok, 1 error, 2 return, 3 break, 4 continue
    result: str
    output: str        # captured puts output
    raw: str = ""

    @property
    def ok(self) -> bool:
        return self.code in (0, 2)


def run_tcl(port: int, script: str, timeout: float = DEFAULT_TIMEOUT, capture_puts: bool = True) -> TclResult:
    raw = _send_raw(port, _wrap(script, capture_puts), timeout)
    m = re.search(r"MCPHEX:([0-9a-fA-F]*):END", raw)
    if not m:
        # Surpac answered but not with our envelope: strip its own TCLRESULT markers.
        body = raw
        rm = re.search(r"TCLRESULTBEGIN\n?(.*?)TCLRESULTEND", raw, re.S)
        if rm:
            body = rm.group(1)
        return TclResult(code=0 if body.strip() else 1, result=body.strip(), output="", raw=raw)
    text = bytes.fromhex(m.group(1)).decode("utf-8", errors="replace")
    parts = text.split(_SEP, 3)
    if len(parts) != 4 or parts[0] != "MCPv1":
        return TclResult(code=1, result=text, output="", raw=raw)
    _, code, res, out = parts
    return TclResult(code=int(code) if code.isdigit() else 1, result=res, output=out, raw=raw)


def ping(port: int, timeout: float = 10.0) -> bool:
    try:
        r = run_tcl(port, "expr {6*7}", timeout=timeout, capture_puts=False)
        return r.result.strip() == "42"
    except Exception:
        return False
