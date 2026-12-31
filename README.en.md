<div align="center">

# ⛏️ GEOVIA Surpac MCP

**Control GEOVIA Surpac in plain language with Claude**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)
[![MCP](https://img.shields.io/badge/MCP-server-purple.svg)](https://modelcontextprotocol.io)

**English** · [Bahasa Indonesia](README.md)

</div>

## What is it?

An [MCP](https://modelcontextprotocol.io) server that connects Claude to **GEOVIA Surpac**. You describe a task in plain words and Claude carries it out in your running Surpac.

> **You:** Open `C:/data/pit1.str`, compute the area of every closed string and show it on screen.

## Features

- Open and save `.str` strings and `.dtm` surfaces
- Measure areas, lengths and extents
- Run Surpac menu functions: DTMs, volumes, string edits and more
- Create a conceptual pit (toes and crests per bench) with volumes, with or without a spiral ramp and topography
- Create a conceptual waste dump with volume and capacity
- Validate drillhole data (CSV) and make composites
- Compute statistics and variograms per domain, with a proposed model
- Estimate block grades by ordinary kriging, with validation
- Run Python inside Surpac
- Search the Surpac reference manual installed on your machine
- Switch between several running Surpac instances

## How it works

```mermaid
flowchart LR
    U["You"] --> C["Claude"]
    C -- "MCP (stdio)" --> S["server.py"]
    S -- "SCL/Tcl via TCP 127.0.0.1" --> P["GEOVIA Surpac"]
    P --> S --> C --> U
```

Surpac has a built-in **Remote Control** feature that accepts scripts on a local TCP port (see the *Remote Control Guide* in the Surpac manual). This server finds the running Surpac automatically. Nothing needs to be installed inside Surpac.

## Requirements

- Windows 10 / 11
- GEOVIA Surpac (the original project reports testing on 7.9.2 and 8.0 / 2027)
- Python 3.10+ with Tcl/Tk (included in the python.org installer, used by the tests)
- Claude Desktop, Claude Code, or [another AI agent](#using-ai-agents-other-than-claude) that supports stdio MCP
- Surpac Python Runtime, only for running Python inside Surpac

## Installation, step by step

Do every step on the **Windows PC that runs Surpac**. The server connects over `127.0.0.1`, so Claude and Surpac must be on the same machine.

### Step 1: Prerequisites

1. **GEOVIA Surpac** installed and able to start. To run Python inside Surpac, also install the **Surpac Python Runtime**.
2. **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). Tick **Add python.exe to PATH** and keep **tcl/tk** enabled.
3. **[Claude Desktop](https://claude.ai/download)** or **Claude Code**, installed and signed in.

Check Python in PowerShell:

```powershell
python --version
```

If it opens the Microsoft Store or says "command not found", reinstall Python with the PATH option.

### Step 2: Download the project

With git:

```powershell
git clone https://github.com/novskidev/geovia-surpac-mcp.git C:\geovia-surpac-mcp
```

Without git: click **Code → Download ZIP** on GitHub and extract to `C:\geovia-surpac-mcp`.

Keep it in a permanent folder. If you move it, run the installer again because Claude stores the path to `server.py`.

### Step 3: Run the installer

```powershell
cd C:\geovia-surpac-mcp
powershell -ExecutionPolicy Bypass -File install.ps1
```

The installer:

1. checks the Python version,
2. installs the `mcp` and `shapely` packages,
3. runs the tests (no Surpac needed),
4. registers the `geovia-surpac` server in Claude Desktop (the old config is copied to `.bak`),
5. registers it in Claude Code, if installed.

Its messages are partly in Indonesian; **"Selesai!"** at the end means it is done.

### Step 4: Restart Claude

Quit Claude Desktop completely (right-click the tray icon → **Quit**) and open it again. For Claude Code, start a new session and check:

```powershell
claude mcp list
```

`geovia-surpac` should be listed.

### Step 5: Check the connection

1. Start **Surpac**.
2. Ask Claude: *"Check the connection to Surpac"*.
3. Allow the `surpac_status` tool when prompted.

On success Claude reports the Surpac version and the responding port.

### Manual installation (if the installer fails)

```powershell
cd C:\geovia-surpac-mcp
python -m pip install -r requirements.txt
```

**Claude Code:**

```powershell
claude mcp add geovia-surpac --scope user -e PYTHONUTF8=1 -- python "C:\geovia-surpac-mcp\server.py"
```

**Claude Desktop:** open **Settings → Developer → Edit Config**, add the following, save and restart Claude. If `mcpServers` already exists, add only the `geovia-surpac` entry inside it.

```json
{
  "mcpServers": {
    "geovia-surpac": {
      "command": "python",
      "args": ["C:\\geovia-surpac-mcp\\server.py"],
      "env": { "PYTHONUTF8": "1" }
    }
  }
}
```

## Using AI agents other than Claude

This is a standard MCP server over stdio, so it can be used by other agents that support **local (stdio) MCP servers**. The agent must run on the same Windows PC as Surpac; agents running in the cloud cannot reach it.

### 1. Install the server

Follow Step 1 (without Claude) and Step 2 above, then:

```powershell
cd C:\geovia-surpac-mcp
python -m pip install -r requirements.txt
python tests\test_offline.py
```

**Skip `install.ps1`**: it only registers the server with Claude.

### 2. Register it with your agent

If the config file already lists other servers, add only the `geovia-surpac` entry. `~` means `C:\Users\YOUR_NAME`. If `python` is not found, use the full path from `(Get-Command python).Source`.

**OpenAI Codex** (`~/.codex/config.toml`; shared by the CLI, IDE extension and ChatGPT desktop app):

```toml
[mcp_servers.geovia-surpac]
command = "python"
args = ['C:\geovia-surpac-mcp\server.py']
env = { PYTHONUTF8 = "1" }
tool_timeout_sec = 600
```

Codex stops tools after 60 seconds by default, too short for some Surpac operations, so `tool_timeout_sec` is raised.

**GitHub Copilot in VS Code and Copilot CLI** (`~/.copilot/mcp-config.json`):

```json
{
  "mcpServers": {
    "geovia-surpac": {
      "type": "stdio",
      "command": "python",
      "args": ["C:\\geovia-surpac-mcp\\server.py"],
      "env": { "PYTHONUTF8": "1" },
      "tools": ["*"]
    }
  }
}
```

**Cursor / Grok Build** (`~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "geovia-surpac": {
      "command": "python",
      "args": ["C:\\geovia-surpac-mcp\\server.py"],
      "env": { "PYTHONUTF8": "1" }
    }
  }
}
```

**Google Antigravity** (saved in `~/.gemini/config/mcp_config.json`):

```powershell
agy mcp add -e PYTHONUTF8=1 geovia-surpac -- python "C:\geovia-surpac-mcp\server.py"
```

**OpenCode** (`~/.config/opencode/opencode.json`):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "geovia-surpac": {
        "type": "local",
        "command": ["python", "C:\\geovia-surpac-mcp\\server.py"],
        "environment": { "PYTHONUTF8": "1" },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

**Other agents:** look for an "MCP server" setting of type `stdio` or `local` and enter:

| Field | Value |
|---|---|
| Name | `geovia-surpac` |
| Command | `python` |
| Arguments | `C:\geovia-surpac-mcp\server.py` |
| Environment | `PYTHONUTF8=1` |
| Tool timeout | 600 seconds, if adjustable |

Many agents accept the `mcpServers` format of the Cursor example above. Config formats change often; these examples follow the official documentation as of December 2026.

### 3. Check

1. Restart the agent and open its MCP list (for example `codex mcp list`, `agy mcp list` or `opencode mcp list`).
2. Start Surpac and ask: *"Call `surpac_status` and report the result"*.

The prompts under [Usage](#usage) work with any agent; read "Claude" as your agent.

### 4. Give the agent working rules

The server sends instructions to the agent, but not every agent shows them to the model. Copy these rules into the agent's instruction file, for example `AGENTS.md` in your working folder:

```markdown
# Rules for the geovia-surpac tools

- Call surpac_status before any tool that controls Surpac. If it is not found, ask the user to start Surpac.
- Never guess SCL commands or form parameters. Use surpac_docs_search or ask for a recorded macro.
- Ask for approval before overwriting or deleting files, closing layers, or using overwrite=true or a "!" suffix.
- Ask for design parameters (slope angles, berms, ramps, swell, density). Never make them up.
- Drillholes: run surpac_validate_drillholes before compositing. Confirm the dip sign and geological domains.
- The user must approve the variogram model and top-cut before surpac_estimate_blocks.
- Pass on all warnings in tool results. Never call an estimate a classified resource.
- Coordinates: x = easting, y = northing. Use "/" in Tcl paths, e.g. C:/data/pit1.str.
- Report failures as they are. Never claim success without checking the result.
```

**Security:** keep tool approval on, especially for `surpac_run_tcl`, `surpac_run_python` and `surpac_run_function`. Do not use modes that approve everything automatically.

**Update:** run `git pull`, then `python -m pip install -r requirements.txt`, and restart the agent.

## Usage

### Basic workflow

1. Start Surpac, then Claude.
2. Ask Claude to check the connection.
3. Describe the task in plain words. Give **full file paths**, units and string numbers where relevant.
4. Read permission prompts before approving, especially for writing or deleting files.
5. Check the result in Surpac.

### Example prompts

| Need | Ask Claude |
|---|---|
| Open data | "Open `C:/data/topo.str` in Surpac and zoom all" |
| Measure | "Compute the area and length of every closed string in `C:/data/pit1.str`" |
| Create a string | "Create `C:/data/box.str` with a 100 x 80 m rectangle, lower-left corner X=1000 Y=5000 Z=100" |
| Build a DTM | "Build a DTM from `C:/data/topo.str`; look up how in the Surpac manual first" |
| Python in Surpac | "Using Python in Surpac, get min, max and mean Z of `C:/data/topo.str`" |
| Manual | "Search the Surpac manual for how to use SclSwaOpenFile" |
| Several instances | "List the running Surpac instances and switch to version 7.9" |

`surpac_read_string_file` and `surpac_write_string_file` work without Surpac running.

### Creating a conceptual pit

Example: *"Create a pit in `C:/data/pit.str` from the base polygon `C:/data/base.str`, 5 benches of 10 m, 70 degree batter, 5 m berm, density 2.5"*.

The result is crest strings (number 1) and toe strings (number 2), volume per bench and the overall slope angle.

To add a ramp, give its width, grade, starting point on the pit base and direction: *"...add a 25 m wide ramp at 10%, starting at X=1000 Y=5000, climbing clockwise"*. The ramp inner edge is string 3 and the outer edge string 4. Each bench has a flat landing (automatic length by default, at least the ramp width). Ramps need a **convex** pit base. Grade is measured on the centreline, so the inside of a bend is steeper. Truck turning radius, safety bunds and drainage are not checked.

To use a topography, name a `.str` file with contours or spot heights: *"...use the topography `C:/data/topo.str`"*. Volume, strings and ramp then stop at the ground surface, and the daylight line is string 5. Use enough benches to get above the highest ground, and a survey that covers the whole pit. The surface is a plain triangulation **without breaklines**, so it can differ from a Surpac DTM. `.dtm` files cannot be read yet.

This tool does **not** cover ore/waste split or slope stability. Without a topography, volume assumes flat ground at the top crest elevation. Slope parameters must come from a geotechnical study and a mine engineer should review the design.

### Creating a conceptual waste dump

Example: *"Create a dump in `C:/data/dump.str` from the top platform `C:/data/top.str`, 4 lifts of 10 m, 37 degree faces, 8 m berm, 30% swell, topography `C:/data/topo.str`. Does 2 million bcm of waste fit?"*.

The dump is built from the **top platform down** to the ground surface. Lifts are counted from the top. The result is crests (string 1), toes (string 2), the dump limit on the ground (string 5), volume per lift and capacity in bcm. Swell is the net value after compaction. A ramp is optional: give its width, grade and the point on the platform edge where it arrives (strings 3 and 4, convex platform only). Without a topography the ground is assumed flat at the toe of the lowest lift. Stability, foundation, drainage and rehabilitation are **not checked**.

### Drillhole validation and composites

Example: *"Validate the drillholes in `C:/data/collar.csv`, `C:/data/survey.csv`, `C:/data/assay.csv`"*, then *"Make 2 m composites in `C:/data/composites.csv`"*.

- **Columns:** common names are recognised (such as `HoleID`, `Easting`, `Northing`, `RL`, `EOH`, `Depth`, `Azimuth`, `Dip`, `From`, `To`). Tell Claude about other names. Check `columns_used` in the validation result.
- **Dip:** `-90` is straight down by default. Say so if your data uses `90`.
- **Below detection:** `<0.01` and `-0.01` count as half by default; zero or missing are options. `-99`, `-999` and the like are missing.
- **Composites:** fixed length from the collar, length weighted, with minimum curvature coordinates. Parts sampled for less than 50% are dropped (adjustable).
- **Bad data:** compositing stops until errors are fixed, or the bad holes are skipped with your approval.
- **`.str` output:** string 1, D1 hole, D2 from, D3 to, then the domain (if used) and the grades.

**Geological domains (recommended):** name a geology file with hole, from, to and domain (*"...use the geology in `C:/data/geology.csv`"*), or a domain column in the assay file. Composites then restart at every contact and never mix domains. Zones thinner than half the composite length are dropped; check `sampled_length_kept_pct` per domain in the report. Without domains, composites can mix ore and waste.

No top-cut or density weighting is applied. Azimuths are taken as grid north.

### Statistics, top-cuts and variograms

Example: *"Show Au statistics per domain from `C:/data/composites.csv`"*, then *"Make an Au variogram for domain ORE in azimuths 90 and 0 and save the plot in `C:/data/vario.svg`"*.

1. Without a domain you get statistics and top-cut candidates per domain.
2. With one domain you get downhole, omnidirectional and directional variograms plus a **proposed** spherical model (nugget, sill, range per direction).
3. Start with the default directions, then repeat with directions that follow the geology (strike, dip, normal).
4. If ranges differ a lot by direction, repeat with an angle tolerance of 5 to 10 degrees. The default of 22.5 tends to understate the longest range (by about 25% in simulation tests).
5. Open the `.svg` in a browser to check the fit. Hollow points have fewer than 30 pairs.

The model comes from an automatic fit and **must be approved by a geologist or geostatistician** before estimation. It has one spherical structure, with the same nugget and sill in all directions. Statistics are not declustered.

### Block grade estimation

Example: *"Estimate Au in domain ORE from `C:/data/composites.csv` to `C:/data/blocks.csv`, blocks 12.5 x 12.5 x 4 m, nugget 0.25, partial sill 0.75, ranges 100/60/20 m, major azimuth 90 dip 0, semi azimuth 0 dip 0, boundary `C:/data/limit.str`, swath plot in `C:/data/swath.svg`"*.

- **Method:** ordinary block kriging. Inverse distance and nearest neighbour use the same samples as a check.
- **The variogram model** must be approved by you first. Major and semi directions must be perpendicular.
- **Validation in the report:** mean against nearest neighbour, slope of regression, cross-validation (each composite estimated without its own hole) and a swath plot.
- **Limits:** closed plan strings (`.str`) and minimum and maximum elevation. 3D solids are not supported yet.
- **Output:** one row per block centre with grades, kriging variance, slope, number of samples and holes, and search pass.

Blocks are not rotated and there are no sub-blocks. The result is **not a classified resource** and no tonnage is calculated. Classification and reporting (KCMI, JORC) need a Competent Person.

### Running menu functions from a macro

When Claude does not know a menu function's parameters:

1. In Surpac, start recording: **MACRO RECORD START**, with a file name such as `C:/data/rec.tcl`.
2. Perform the operation as usual and fill in the form.
3. Stop: **MACRO RECORD END**.
4. Ask Claude: *"Read `C:/data/rec.tcl` and repeat that operation for `C:/data/pit2.str`"*.

### Things to watch

- **Back up your data** before asking Claude to change it.
- The `.str` writer refuses to overwrite an existing file until Claude calls it again with a `!` suffix. Make sure Claude asks you first.
- Python inside Surpac cannot call SCL directly; data is exchanged through files.
- Use `/` in Tcl paths, e.g. `C:/data/pit1.str`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Surpac tools missing in Claude | Quit Claude completely and reopen; rerun the installer |
| "Python 3.10+ not found" | Install Python from python.org with *Add python.exe to PATH* |
| `running scripts is disabled` | Run the installer with `-ExecutionPolicy Bypass` as in Step 3 |
| "self-test failed" | Run `python tests\test_offline.py` to see the full error |
| Surpac not found | Make sure `surpac2.exe` runs on the same PC and Windows account |
| Surpac found but not responding | Close open dialogs or forms in Surpac; if it still fails, set `SURPAC_PORT` |
| Manual not found | Set `SURPAC_HOME` to the Surpac version folder |
| `UnicodeEncodeError` writing `.str` | Set `SURPAC_STR_ENCODING` to your Windows codepage, e.g. `cp1252` |

Add environment variables (see [Configuration](#configuration)) to the `"env"` block of the Claude Desktop config, or with `-e NAME=value` on `claude mcp add`. Rerunning the installer overwrites that `"env"` block.

## Update and uninstall

**Update** (git installs):

```powershell
cd C:\geovia-surpac-mcp
git pull
powershell -ExecutionPolicy Bypass -File install.ps1
```

**Uninstall:**

1. Claude Code: `claude mcp remove geovia-surpac -s user`
2. Claude Desktop: remove the `geovia-surpac` entry from the config file and restart.
3. Delete `C:\geovia-surpac-mcp`.

## Tools

| Tool | What it does |
|---|---|
| `surpac_status` | finds running Surpac instances and checks the connection |
| `surpac_select` | selects a Surpac instance |
| `surpac_run_tcl` | runs an SCL/Tcl script |
| `surpac_run_function` | runs a menu function (`SclFunction`) |
| `surpac_run_python` | runs Python inside Surpac |
| `surpac_docs_search` / `surpac_docs_read` | searches and reads the Surpac manual |
| `surpac_design_pit` | creates conceptual pit strings and a volume report, without Surpac |
| `surpac_design_dump` | creates conceptual waste dump strings, volume and capacity, without Surpac |
| `surpac_validate_drillholes` | checks collar, survey and assay CSV files, without Surpac |
| `surpac_composite_drillholes` | writes composites with XYZ to `.csv` or `.str`, without Surpac |
| `surpac_variogram` | statistics, top-cut candidates, variograms and a proposed model from composite CSV, without Surpac |
| `surpac_estimate_blocks` | block grades (kriging, inverse distance, nearest neighbour) with validation, without Surpac |
| `surpac_read_string_file` / `surpac_write_string_file` | reads and writes `.str` without Surpac |

**Tip:** for a menu function with unknown parameters, record it once with `MACRO RECORD START` ... `END` and give Claude the `.tcl` file.

## Configuration

| Variable | Purpose |
|---|---|
| `SURPAC_PORT` | set the Remote Control port manually |
| `SURPAC_PID` | connect to a specific Surpac process |
| `SURPAC_HOME` | Surpac version folder for the manual, e.g. `C:\Program Files\GEOVIA\Surpac\80_x64` |
| `SURPAC_ROOT` | Surpac install root if not the default |
| `SURPAC_STR_ENCODING` | `.str` file encoding; default `cp1251` (Cyrillic). Use `cp1252` on Latin-script Windows |

Commas and line breaks are rejected in `.str` fields (descriptions, name, purpose) because the format has no quoting.

## Security

The server connects to Surpac over `127.0.0.1` only. Claude can still run any script in Surpac, including ones that delete files. The instruction to ask before destructive actions is not a technical safeguard, so set permissions in your Claude app and read before approving.

## Tests

```powershell
python tests\test_offline.py
```

Surpac is not needed: the protocol is tested against an emulator backed by a real Tcl interpreter. Manual search tests are skipped when the Surpac manual is absent.

## License and credits

[MIT](LICENSE). Based on [surpac-mcp](https://github.com/Nurmuhammad0808/surpac-mcp) by Nurmuhammad Ermatov.

<sub>Not affiliated with Dassault Systèmes. GEOVIA and Surpac are trademarks of Dassault Systèmes.</sub>
