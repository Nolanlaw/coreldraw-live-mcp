# Contributing

Use Windows x64 and Python 3.12 for the tested environment. The default native
target is CorelDRAW 2019 x64. Normal unit tests do not require a running CorelDRAW.

```powershell
.\Run.cmd install
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\python.exe -X utf8 scripts\build_release.py
```

`Run.cmd install` creates a local environment with the exact tested requirements.
It does not install the project globally, change AI apps, or add Git hooks. To try
the package the way users get it, run `uv tool install --python 3.12 .` in this folder.
The GitHub workflow `install.yml` does that on a clean Windows machine for every
change on `main`.

Native acceptance scripts create real task-owned documents. Run them only in a
known test scope; preserve existing user documents and close only your own test
documents after saving and verification. Use one native writer per Corel instance.
Keep typed schemas, document/page identity, request deduplication and preservation
checks intact. Do not use arbitrary COM scripts to bypass a rejected compact tool.

For browser edits, the pinned package lock, upstream assets and licenses are in
server/ui/. See scripts/build_ui.mjs. Node/npm is needed only for rebuilding UI,
not normal operation. Keep SVG sanitization, iframe isolation and offline playback.

The release builder uses an explicit file list, checks privacy markers and secrets,
records hashes and verifies ZIP contents. Never replace it with a whole-tree ZIP.
Runtime outputs, credentials, user artwork, local evidence and expanded test
environments stay out of Git. Preserve original copyright and third-party notices.

Bug reports should state Windows/Corel/Python versions, the exact command, the
tool's error code and a small redacted reproduction. Do not attach private CDRs,
raw host conversations, API keys or complete client configuration files.
