"""Limit PATH changes to the nested checkout action and a fresh destination."""
import os
from pathlib import Path
import sys

if sys.version_info < (3, 9):
    sys.exit(0)

env = os.environ
workspace = Path(env["GITHUB_WORKSPACE"]).resolve()
dest = (workspace / env["DEST"].strip()).resolve()
path = env["SHIM"] + ":" + env["PATH"]
if (dest.is_relative_to(workspace) and not (dest / ".git").is_symlink()
        and (not dest.exists() or (dest.is_dir() and not any(dest.iterdir())))
        and "\n" not in path and "\r" not in path):
    with open(env["GITHUB_OUTPUT"], "a") as output:
        output.write(f"path={path}\n")
