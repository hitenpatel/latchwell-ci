"""Stage an explicit subset of standalone Maestro flows for a simulator rerun."""
import os
from pathlib import Path
import re
import shutil
import tempfile


def select():
    source = Path("maestro")
    requested = os.environ["MAESTRO_FLOWS"]
    if not requested:
        return source

    names = requested.split(",")
    if len(names) != len(set(names)) or any(not re.fullmatch(r"[0-9]{2}_[a-z0-9_]+", n) for n in names):
        raise SystemExit("Expected unique comma-separated Maestro flow names without extensions")
    files = [source / (name + ".yaml") for name in names]
    if source.is_symlink() or any(p.is_symlink() or not p.is_file() for p in files):
        raise SystemExit("Unknown or linked Maestro flow")
    target = Path(tempfile.mkdtemp(prefix="selected-flows-", dir=os.environ["RUNNER_TEMP"]))
    for path in files:
        shutil.copyfile(path, target / path.name)
    return target


if __name__ == "__main__":
    print(select())
