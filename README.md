# CorelDRAW Live MCP

**Let your AI draw in the CorelDRAW you have open**

**English** · [中文](README.zh-CN.md)

![A geological section with a fault, drawn by the AI as native CorelDRAW objects](docs/images/overview.en.png)

[![Install test](https://github.com/Nolanlaw/coreldraw-live-mcp/actions/workflows/install.yml/badge.svg)](https://github.com/Nolanlaw/coreldraw-live-mcp/actions/workflows/install.yml) [![Licence](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE) ![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)

Describe the drawing and watch it appear in your document: shapes, curves, text and layers that you can go on editing. It also draws geological diagrams from your data, fills a template from a list and checks the page before export.

## Things you can ask

- “Draw a section with three beds offset by a fault. Keep everything editable.”
- “Make a flow chart of these six steps and line it up neatly.”
- “Draw a rose diagram from these strike directions.”
- “Trace this logo into curves.”
- “Make a certificate for everyone in `names.csv`.”
- “Check the page for missing characters and low-resolution pictures, then export a PDF.”

## Install

You need Windows 10 or 11 and CorelDRAW. Only tested with CorelDRAW 2019 (64-bit), other versions may behave differently.

**The easy way: let your AI install it.** Send this to Claude Code, Codex or any other AI that can run commands:

```text
Install coreldraw-live-mcp for me and connect it to yourself. Instructions:
https://github.com/Nolanlaw/coreldraw-live-mcp#install
```

**Doing it yourself takes a few steps.** Press the `Win` key, type `cmd` and press Enter to open the Command Prompt.

**1.** Install [uv](https://docs.astral.sh/uv/). It takes care of Python for you. Then close the window and open a new one.

```bat
winget install astral-sh.uv
```

**2.** Install coreldraw-live-mcp. Again, open a new window afterwards.

```bat
uv tool install --python 3.12 https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip
uv tool update-shell
```

**3.** Run it once. It says that it is installed and prints the line for your AI app.

```bat
coreldraw-live-mcp
```

**4.** Connect your AI app:

| AI app | How |
| --- | --- |
| Claude Code | Run the printed `claude mcp add …` line |
| Codex | Run the printed `codex mcp add …` line |
| Claude Desktop | Settings → Developer → Edit Config, paste the printed JSON, save, then quit from the tray and open it again |
| Cursor | Paste the JSON into `%USERPROFILE%\.cursor\mcp.json` |
| VS Code | `Ctrl+Shift+P` → **MCP: Add Server** → **Command (stdio)**, enter the full path of the `.exe` that was printed |

If the file already lists other servers, add only the inner entry to `mcpServers`. The JSON looks like this:

```json
{
  "mcpServers": {
    "coreldraw": {
      "command": "C:\\Users\\you\\.local\\bin\\coreldraw-live-mcp.exe"
    }
  }
}
```

Start a new chat and ask: **“Check the status of the CorelDRAW tool”** If you get an answer, you are ready.

<details>
<summary>For an AI doing the installation</summary>

Outside an interactive window `coreldraw-live-mcp` starts as an MCP server and prints nothing, so connect it directly. Use the folder shown by `uv tool dir --bin` and write the full path:

```bat
claude mcp add --scope user coreldraw -- "C:\Users\you\.local\bin\coreldraw-live-mcp.exe"
codex mcp add coreldraw -- "C:\Users\you\.local\bin\coreldraw-live-mcp.exe"
```

winget asks about its terms on first use, `--accept-source-agreements --accept-package-agreements` answers that. `coreldraw-live-mcp --version` confirms the installation.

</details>

## What it can do

| Area | Details |
| --- | --- |
| **Drawing** | Shapes, curves, text, layers, connectors, tables, several pages, welding, intersecting and trimming |
| **Geological diagrams** | Rose diagrams, stratigraphic columns, REE patterns, spider diagrams, stereonets |
| **Working from a picture** | Analyses a reference image, traces bitmaps with PowerTRACE. With an [optional component](docs/TROUBLESHOOTING.md#reading-text-in-pictures) it also reads text in pictures |
| **Series from a list** | Creates a CDR file for each row of a CSV file |
| **Checking and export** | Page size, overflowing text, missing characters, image resolution, export as PDF, DXF, SVG, PNG and JPEG |
| **Following along** | Previews, undo and redo, checkpoints, a web page that replays how the drawing was made |

## Good to know

- Open CorelDRAW first. The tool connects to the window you already have and does not start a second one.
- Only one chat can control CorelDRAW at a time. To let several AI apps share it, see [this page](docs/INTEGRATION.md#several-apps-or-chats-at-the-same-time).
- You can undo every step, pause the AI at any time and go back to an earlier checkpoint.
- CorelDRAW 2019 cannot save some rare characters. The tool tells you so and does not write broken text.
- Text, numbers and previews that the AI reads become part of the chat and go to your AI provider. The tool itself runs on your computer and uploads nothing on its own. Check whether that is allowed before you use it with confidential files.

## Troubleshooting

<details>
<summary>“'coreldraw-live-mcp' is not recognized as an internal or external command”</summary>

Close the Command Prompt and open a new one. If that does not help, run `uv tool update-shell` and open another new window, or restart the computer.

</details>

<details>
<summary>Smart App Control blocks the program</summary>

Install and start it through Python itself:

```bat
winget install Python.Python.3.12
```

Open a new window, then run:

```bat
py -3.12 -m pip install https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip
py -3.12 -m coreldraw_live_mcp_app
```

The last line prints how to connect your AI app.

</details>

<details>
<summary>The AI cannot find the tool</summary>

Restart the AI app after changing its settings, then start a new chat. In Claude Code, `/mcp` shows the connection.

</details>

Still stuck? [Open an issue](https://github.com/Nolanlaw/coreldraw-live-mcp/issues) with the error message and the output of `coreldraw-live-mcp --version`.

## Update and remove

```bat
uv tool upgrade coreldraw-live-mcp
uv tool uninstall coreldraw-live-mcp
```

The first line updates, the second removes. Quit your AI app first, otherwise Windows reports that a file is in use.

When you remove it, delete its entry from the AI app too, for example with `claude mcp remove --scope user coreldraw`. Settings and records are in `%LOCALAPPDATA%\coreldraw-live-mcp`, delete that folder if you no longer need them.

## More

How it works: your AI app calls this tool through [MCP](https://modelcontextprotocol.io), and a Python program on your computer draws through CorelDRAW’s own automation interface.

Documentation: [More AI apps](docs/INTEGRATION.md) · [Geological diagrams](docs/GEOLOGY.md) · [Browser workspace](docs/WORKSPACE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Validation](docs/RELEASE_VALIDATION.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

Based on [corel-mcp](https://github.com/CubicDev1/corel-mcp) by CubicDev1 (Apache 2.0).

Released under the [Apache 2.0](LICENSE) licence. This is an independent project, not affiliated with or endorsed by Corel. Product names belong to their owners.
