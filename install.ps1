# GEOVIA Surpac MCP installer: installs the Python package and registers the server in Claude.
# Usage (from the geovia-surpac-mcp folder):
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"
$here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$server = Join-Path $here "server.py"

function Write-Step($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "    OK  $t" -ForegroundColor Green }
function Write-Warn2($t){ Write-Host "    !!  $t" -ForegroundColor Yellow }

# 1. Python ---------------------------------------------------------------
Write-Step "Python"
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py -or $py -like "*WindowsApps*") {
    Write-Warn2 "Python 3.10+ not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this script again."
    exit 1
}
$ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]"3.10") { Write-Warn2 "Python $ver is too old, need 3.10+"; exit 1 }
Write-Ok "$py ($ver)"

# 2. Dependencies ---------------------------------------------------------
Write-Step "Installing dependencies (mcp, shapely)"
& $py -m pip install --quiet --upgrade -r (Join-Path $here "requirements.txt")
if ($LASTEXITCODE -ne 0) { Write-Warn2 "pip install failed"; exit 1 }
Write-Ok "dependencies installed"

# 3. Self-test ------------------------------------------------------------
Write-Step "Self-test (no Surpac needed)"
& $py -X utf8 (Join-Path $here "tests\test_offline.py") | Select-Object -Last 1
if ($LASTEXITCODE -ne 0) { Write-Warn2 "self-test failed"; exit 1 }

# 4. Register in Claude Desktop ------------------------------------------
Write-Step "Registering in Claude Desktop"
$configs = @("$env:APPDATA\Claude\claude_desktop_config.json")
$configs += Get-ChildItem "$env:LOCALAPPDATA\Claude-Data" -Filter claude_desktop_config.json -Recurse -Depth 2 -ErrorAction SilentlyContinue |
            ForEach-Object { $_.FullName }
$configs += Get-ChildItem "$env:LOCALAPPDATA\Packages" -Filter "Claude_*" -Directory -ErrorAction SilentlyContinue |
            ForEach-Object { Join-Path $_.FullName "LocalCache\Roaming\Claude\claude_desktop_config.json" }
$existing = $configs | Where-Object { Test-Path $_ } | Select-Object -Unique
if (-not $existing) { $existing = @("$env:APPDATA\Claude\claude_desktop_config.json") }

$merge = @'
import json, os, shutil, sys
path, py, server = sys.argv[1:4]
data = {}
if os.path.exists(path):
    shutil.copy2(path, path + ".bak")
    with open(path, encoding="utf-8") as f:
        txt = f.read().strip()
        data = json.loads(txt) if txt else {}
data.setdefault("mcpServers", {})["geovia-surpac"] = {
    "command": py, "args": [server], "env": {"PYTHONUTF8": "1"}}
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
'@
$mergeFile = Join-Path $env:TEMP "geovia_surpac_mcp_merge.py"
[IO.File]::WriteAllText($mergeFile, $merge, (New-Object Text.UTF8Encoding $false))
foreach ($cfg in $existing) {
    & $py $mergeFile $cfg $py $server
    if ($LASTEXITCODE -eq 0) { Write-Ok "$cfg  (backup: .bak)" } else { Write-Warn2 "could not update $cfg" }
}

# 5. Register in Claude Code (if installed) ------------------------------
Write-Step "Registering in Claude Code"
$claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $claude) {
    $claude = Get-ChildItem "$env:LOCALAPPDATA\Claude-Data" -Filter claude.exe -Recurse -Depth 6 -ErrorAction SilentlyContinue |
              Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if ($claude) {
    & $claude mcp remove geovia-surpac -s user 2>$null | Out-Null
    & $claude mcp add geovia-surpac --scope user -e PYTHONUTF8=1 -- $py $server
    Write-Ok "Claude Code"
} else {
    Write-Warn2 "Claude Code not found - skipped (Claude Desktop is enough)"
}

Write-Host "`nDone! Restart Claude Desktop, start Surpac and ask Claude: 'check the connection to Surpac'." -ForegroundColor Green
Write-Host "Selesai! Restart Claude Desktop, jalankan Surpac, lalu minta Claude: 'cek koneksi ke Surpac'." -ForegroundColor Green
