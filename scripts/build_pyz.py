"""Pack marooned into one file that runs wherever Python does.

    python3 scripts/build_pyz.py [dist/marooned.pyz]

The same source always gives the same bytes, so anyone can check a release.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import zipfile

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START = '"""Start marooned."""\n\nimport sys\n\nfrom marooned.cli import main\n\nsys.exit(main())\n'
OLDEST = (1980, 1, 1, 0, 0, 0)  # the first moment that a zip file can express


def build(target: str) -> str:
    """Write the file and return its SHA-256."""
    package = os.path.join(TOP, "src", "marooned")
    files = {"__main__.py": START.encode()}
    for name in os.listdir(package):
        if name.endswith(".py"):
            with open(os.path.join(package, name), "rb") as file:
                files[f"marooned/{name}"] = file.read().replace(b"\r\n", b"\n")
    with open(os.path.join(TOP, "LICENSE"), "rb") as file:
        files["marooned/LICENSE"] = file.read().replace(b"\r\n", b"\n")

    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, "wb") as out:
        out.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
            for name in sorted(files):
                info = zipfile.ZipInfo(name, OLDEST)
                info.create_system = 3  # Unix, also when this runs on Windows
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, files[name])
    os.chmod(target, 0o755)
    with open(target, "rb") as file:
        return hashlib.sha256(file.read()).hexdigest()


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(TOP, "dist", "marooned.pyz")
    print(f"{build(path)}  {os.path.basename(path)}")
