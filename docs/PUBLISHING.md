# Making a release

Users install straight from the `main` branch, so `main` must always work.

1. Update the version in `pyproject.toml` and add an entry to CHANGELOG.md.
2. Run the unit tests, then try the changed functions in CorelDRAW 2019. Note other versions separately.
3. Push to a branch. The workflow `ci.yml` runs the tests and builds the source archive.
4. Merge into `main`. The workflow `install.yml` installs the package on a clean Windows machine with the command from the README and connects to it. Both have to be green.
5. Create a GitHub release with a matching version tag and describe the changes in plain words.

`scripts/build_release.py` builds an optional source archive with command entries for people who work from a folder. It uses an explicit file list and refuses private paths, account names and secrets. It is not an EXE installer and contains neither Python nor CorelDRAW.

Keep `.venv`, logs, output, local profiles and private drawings out of Git. Keep LICENSE, NOTICE and server/ui/licenses with every copy.
