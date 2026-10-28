# CorelDRAW Live MCP

**Create and edit native CorelDRAW figures from an MCP-enabled AI client.**

[简体中文](README.zh-CN.md) · [Quick start](#quick-start) ·
[Client integration](docs/INTEGRATION.md) · [Workspace](docs/WORKSPACE.md) ·
[Troubleshooting](docs/TROUBLESHOOTING.md)

![Windows x64](https://img.shields.io/badge/Windows-x64-0078D4)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)
![CorelDRAW 2019](https://img.shields.io/badge/CorelDRAW-2019-00A651)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

CorelDRAW Live MCP connects Codex, DSH, and other compatible clients to the
CorelDRAW object model on the same Windows computer. Ask an agent to build a
diagram from a description or concept sketch, inspect an existing CDR, or make a
focused change while keeping text, curves, layers, and connectors editable.

> [!IMPORTANT]
> This is a source preview tested on Windows x64, Python 3.12 x64 and
> CorelDRAW 2019 x64 (21.0.0.593). Other CorelDRAW versions need separate
> compatibility testing. The client supplies the AI model and image understanding.

![An editable geological schematic created in CorelDRAW](examples/section-preview.svg)

*Example: a schematic, not measured geological data. The demo creates native
objects and saves an editable CDR, checkpoint, SVG, PDF and process replay.*

## What you can do

- **Create and edit native objects:** shapes, Bézier curves, artistic text,
  layers, groups and bound connectors remain in the CDR.
- **Use a bitmap reference:** import a local image and invoke CorelDRAW's
  native PowerTRACE to produce editable curves while retaining the bitmap.
- **Organize and combine:** move top-level objects or groups between layers and
  create union, intersection or subtraction results while keeping the inputs.
- **Inspect before changing:** bind an exact document and page, then read objects
  by ID, text, selection or a page-relative region. Open an existing CDR by its
  absolute path, or reuse an already-open document without discarding its edits.
- **Review and recover:** receive native previews, pause for a human edit,
  undo/redo verified batches, and restore a checked checkpoint to a new working copy.
- **Watch the process:** use the optional workspace for quick, object-by-object or
  saved-order stroke playback; export an offline replay.
- **Share one writer:** multiple MCP clients can use the same local bridge and
  serialized CorelDRAW queue.

## Quick start

### 1. Prepare

- Windows x64 and a working **CorelDRAW 2019 x64** installation.
- [Python 3.12 x64](https://www.python.org/downloads/windows/).
- An AI client supporting a custom Streamable HTTP MCP server. Codex and DSH
  have been exercised; the model and credentials are supplied by the client.

Download the repository or clone it with an account that has access, then open
the folder on the CorelDRAW computer. The repository contains source and bundled
workspace assets; dependencies are installed into its own `.venv`.

### 2. Install and start

Double-click **Install.cmd**, then **Start.cmd**. Wait for **Ready**.

Or run in PowerShell from the project folder:

```powershell
.\Run.cmd install
.\Run.cmd start
.\Run.cmd config
```

### 3. Connect a client

Run **Config.cmd** and merge the appropriate fragment into the active client
configuration; then reload MCP or open a new client session. Installation does
not overwrite existing models, providers or credentials.

The default endpoint is `http://127.0.0.1:18765/mcp`. For the exact Codex and
DSH configuration paths and timeout settings, see [client integration](docs/INTEGRATION.md).
If you choose another port, pass the same `--port` to start, config, open and demo.

### 4. Try it

In your connected client:

> Inspect the open CorelDRAW documents. Attach to the intended document and page,
> then show me a preview before making any changes.

For a new figure, attach a concept sketch to an image-capable client and describe
the desired layout, labels, colors and editable output. For an existing drawing:

> Change only the selected label to F2, preserve the other objects and styles,
> show a native preview, and save the CDR.

For a protected source, ask the agent to save a working copy to a new path before
editing. Bitmap tracing produces curves; it does not recognize editable text or
infer geological meaning. Inspect complex drawings and labels against the source.
Moving an object between layers can change its stacking order.

Or run **Demo.cmd** to create a fresh output folder and the editable schematic
shown above. Generated files are stored under `output/`.

## How it works

```mermaid
flowchart LR
    Client["Codex · DSH · other MCP client"] -->|Streamable HTTP on localhost| Bridge["Python / FastMCP<br/>single native writer"]
    Bridge -->|COM object API| Corel["CorelDRAW 2019"]
    Bridge --> Workspace["Optional browser workspace"]
    Corel --> Files["Editable CDR · SVG · PDF · PNG"]
```

The optional workspace at `http://127.0.0.1:18765/studio` can be closed while
the bridge keeps running. CorelDRAW and the bridge must be available for live
editing. The interface animation is based on saved geometry and command order;
it does not reconstruct an artist's original hand motion.

## Commands

| Entry | Purpose |
| --- | --- |
| `Install.cmd` | Install the tested dependencies into the project environment |
| `Start.cmd` | Start the loopback service and wait for readiness |
| `Config.cmd` | Print client configuration fragments |
| `Doctor.cmd` | Check Python, environment and CorelDRAW registration |
| `Workspace.cmd` | Open the optional workspace |
| `Demo.cmd` | Create an editable schematic in a new output folder |
| `Stop.cmd` | Stop the owned bridge after checking unfinished writes |

After reboot, run **Start.cmd** again. Stop leaves CorelDRAW and its documents
open. The normal installer creates no startup task. See
[troubleshooting](docs/TROUBLESHOOTING.md) for ports, fonts and timeouts.

## Scope and validation

Version **0.4.2+local2019** exposes 26 MCP tools. Local CorelDRAW 2019 checks
covered mixed-style text edits, moving a group, PNG/JPEG import, line-art tracing,
and vector union/intersection/subtraction. A fresh Codex session opened an existing
CDR; an isolated DSH session edited and saved a native test document. The source
tests passed 81 tests and 7 subtests. BMP/TIFF import and other trace presets were
not separately exercised in this increment.

Earlier acceptance also covered a complete 33-object native demo, a 2,637-object
public complex figure, real Codex and DSH sessions, and a fresh source install in
a path containing Chinese, spaces and an apostrophe. Those earlier results are
historical and are not a substitute for validating other environments.
[Validation details](docs/RELEASE_VALIDATION.md)

The bridge applies typed operations against a bound document and checks the
result. Unknown outcomes must be reconciled using the same request ID before
retrying. Complex illustrations, arbitrary CDR/SVG round trips, all fonts,
other Corel versions and print certification are outside the tested scope.
Full-document protection can take about a minute on the tested complex map.
The loopback endpoint is intended for a trusted local computer. Client permissions
and sandbox settings are configured by the client; loopback alone does not prevent
other local processes from calling the service.

One early isolated test service exited unexpectedly without a confirmed cause;
subsequent full-demo and detached-close checks passed. If a service exits,
inspect `logs/shared-stderr.log` and reconcile unfinished requests before restarting.

## Development and attribution

Run the local tests and build the allowlisted source release:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\python.exe -X utf8 scripts\build_release.py
```

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) ·
[Changelog](CHANGELOG.md) · [Release process](docs/PUBLISHING.md)

This project builds on [CubicDev1/corel-mcp](https://github.com/CubicDev1/corel-mcp)
under [Apache-2.0](LICENSE); original notices are retained in [NOTICE](NOTICE).
Inline image feedback adapts the Apache-2.0 approach of
[Anhfurev/coreldraw-mcp](https://github.com/Anhfurev/coreldraw-mcp). The
workspace includes the official MCP SDK, Vivus and DOMPurify; their notices
and the exact JavaScript lock are in [server/ui](server/ui/).
CorelDRAW, Python, fonts and AI credentials are supplied separately.
