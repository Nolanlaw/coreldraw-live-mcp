"""Print a relocated Codex MCP config; write only a new project file on request."""
import argparse
import json
import sys
from pathlib import Path


def render_config(root, python):
    root, python = Path(root).resolve(), Path(python).resolve()
    quote = lambda value: json.dumps(str(value), ensure_ascii=False)
    args = ["-X", "utf8", str(root / "server" / "server.py"), "--transport", "stdio"]
    return "\n".join([
        "[mcp_servers.coreldraw_local]",
        "command = " + quote(python),
        "args = " + json.dumps(args, ensure_ascii=False),
        "cwd = " + quote(root),
        "startup_timeout_sec = 30", "tool_timeout_sec = 1830", "",
        "[mcp_servers.coreldraw_local.env]",
        'PYTHONIOENCODING = "utf-8"',
        'COREL_CORELDRAW_APP_NAME = "CorelDRAW.Application.21"',
        'COREL_ATTACH_POLICY = "attach_or_launch"',
        'COREL_TOOL_PROFILE = "compact"',
        "COREL_JOURNAL = " + quote(root / "output" / "events.sqlite3"), ""])


def write_project_config(root, content):
    destination = Path(root).resolve() / ".codex" / "config.toml"
    destination.parent.mkdir(exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-project", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if not (root / "server" / "server.py").is_file():
        raise FileNotFoundError("Run from the extracted source preview")
    content = render_config(root, sys.executable)
    if args.write_project:
        print(write_project_config(root, content))
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
