# Publish this clean source package

This directory is suitable as a new GitHub repository's content. The distribution
does not include the original developer's Git history, private host configuration,
customer artwork or local execution logs. No repository was created or uploaded
by preparing the ZIP.

1. Review README, LICENSE, NOTICE and server/ui/licenses. Keep upstream attribution.
2. Run the documented unit checks, then test the native workflow in the supported
   Windows/Corel environment. Record other versions separately.
3. Create your own empty repository and add these extracted files. Keep .gitignore;
   do not add .venv, logs, output, local profiles or private examples.
4. GitHub Actions will then run the included Windows unit/build workflow. Local
   validation does not mean that hosted workflow has already run.
5. For a release, run scripts/build_release.py. Attach its ZIP and SHA-256 sidecar,
   summarize support scope and known limitations, and keep a matching version tag.

The ZIP is a source-based Windows distribution with command entries. It is not
an EXE installer, a CorelDRAW license, a Python redistribution, or a PyPI wheel.
Users install Python/CorelDRAW themselves, then use Install.cmd and Start.cmd.

The generated technical demo is schematic, licensed with the original project
contributions under Apache-2.0. No public map derivatives or third-party fonts
are bundled. GitHub repository settings, authorship and a security contact are
chosen by the eventual owner; this package does not invent an account or URL.
