"""What a save may touch.

A save may only write files of the allowed kinds into the vault folders the workbench uses,
plus a short list of named files. It can never delete a file, and never reach scripts, tools,
settings or the .github folder: those change only through GitHub, by a person.
"""

from __future__ import annotations

import re

from workbench_server.config import Settings

_SAFE = re.compile(r"^[A-Za-z0-9 _.,()'&+-]+$")


def path_problem(path: str, settings: Settings) -> str | None:
    """Why `path` may not be written, or None if it may."""
    if not isinstance(path, str) or not path:
        return "no path given"
    if "\\" in path or path.startswith("/") or "//" in path:
        return "a path must be relative, with forward slashes"
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "a path may not contain '.' or '..'"
    if any(p.startswith(".") for p in parts):
        return "hidden files and folders cannot be written"
    if not all(_SAFE.match(p) for p in parts):
        return "the path contains characters that are not allowed"
    if path in settings.write_files:
        return None
    if not path.lower().endswith(tuple(settings.write_extensions)):
        return f"only {', '.join(settings.write_extensions)} files can be saved"
    if not any(path.startswith(folder + "/") for folder in settings.write_folders):
        return "the workbench cannot save into this folder"
    return None


def readable(path: str) -> bool:
    """Reads are open across the vault except hidden paths."""
    if not path or "\\" in path or path.startswith("/"):
        return False
    return not any(p in ("", ".", "..") or p.startswith(".") for p in path.strip("/").split("/"))
