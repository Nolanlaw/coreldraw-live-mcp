"""Lightweight entry points for compact CorelDRAW stdio."""


def load_env(path):
    """Load simple KEY=value settings without overriding the process environment."""
    import os

    with open(path, encoding="utf-8-sig") as stream:
        for line in stream:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.removeprefix("export ").partition("=")
            key, value = key.strip(), value.strip()
            if not sep or not key.isidentifier() or key in os.environ:
                continue
            if value.startswith(("'", '"')):
                value = value[1:].partition(value[0])[0]
            else:
                value = value.partition(" #")[0].rstrip()
            os.environ[key] = value
