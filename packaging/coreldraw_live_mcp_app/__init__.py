"""Command line entry point for coreldraw-live-mcp.

The server runs from its own folder under %LOCALAPPDATA%\\coreldraw-live-mcp, so logs,
checkpoints and settings survive when the package cache is cleaned.
"""

import hashlib
import os
import runpy
import shutil
import sys
import tempfile
from importlib.metadata import distribution

NAME = "coreldraw-live-mcp"
CLIENT_KEY = "coreldraw"
PACKAGE = os.path.dirname(os.path.abspath(__file__))


def data_home():
    configured = os.environ.get("COREL_MCP_HOME")
    return configured or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), NAME)


def installed_root():
    """Unpack this release once. Clients that start at the same moment share the result."""
    package = distribution(NAME)
    files = sorted(line for line in (package.read_text("RECORD") or "").splitlines() if "/app/" in line)
    digest = hashlib.sha256("\n".join(files).encode()).hexdigest()[:8]
    target = os.path.join(data_home(), f"{package.version}-{digest}")
    if not os.path.isdir(target):
        os.makedirs(data_home(), exist_ok=True)
        staging = tempfile.mkdtemp(prefix=".installing-", dir=data_home())
        shutil.copytree(os.path.join(PACKAGE, "app"), staging, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        try:
            os.rename(staging, target)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            if not os.path.isdir(target):
                raise
    return target


def prepare():
    root = installed_root()
    sys.path[:0] = [os.path.join(root, "server")]
    shared = data_home()
    os.environ.setdefault("COREL_DATA_ROOT", os.path.join(shared, "output"))
    os.environ.setdefault("COREL_JOURNAL", os.path.join(shared, "output", "events.sqlite3"))
    os.environ.setdefault("COREL_LOGS_DIR", os.path.join(shared, "logs"))
    if not any(arg == "--transport" or arg.startswith("--transport=") for arg in sys.argv):
        sys.argv[1:1] = ["--transport", "stdio"]
    return root


def _welcome(version):
    """Started by hand in a terminal: confirm the install and show how to connect an AI app."""
    import json

    command = [sys.argv[0] + ("" if sys.argv[0].lower().endswith(".exe") else ".exe")]
    if not os.path.isfile(command[0]):
        command = [sys.executable, "-m", __package__]
    server = {"command": command[0]} | ({"args": command[1:]} if command[1:] else {})
    line = " ".join([f'"{command[0]}"', *command[1:]])
    sys.stdout.reconfigure(errors="replace")
    print(f"{NAME} {version} is installed and working. / 安装成功。")
    print("\nConnect your AI app: run the line for it, or paste the JSON into its MCP settings.")
    print("连接 AI 软件：运行对应的一行，或者把 JSON 粘贴到它的 MCP 设置里。\n")
    print(f"Claude Code:  claude mcp add --scope user {CLIENT_KEY} -- {line}")
    print(f"Codex:        codex mcp add {CLIENT_KEY} -- {line}\n")
    print(json.dumps({"mcpServers": {CLIENT_KEY: server}}, indent=2, ensure_ascii=False))
    print(f"\nhttps://github.com/Nolanlaw/{NAME}#install")


def main():
    args = sys.argv[1:]
    if args in (["--version"], ["-V"]):
        print(NAME, distribution(NAME).version)
        return
    if not args and sys.stdin is not None and sys.stdin.isatty():
        prepare()
        _welcome(distribution(NAME).version)
        return
    root = prepare()
    script = os.path.join(root, *"server/server.py".split("/"))
    sys.argv[0] = script
    runpy.run_path(script, run_name="__main__")
