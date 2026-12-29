"""Rewrite requirements.txt with the SHA-256 of every published wheel of each pinned version (PyPI JSON API).

Usage: python hash_requirements.py [requirements-file]   (edit the NAME==VERSION pins first; hashes are re-read
from PyPI). Default file: requirements.txt.
"""
import json
import pathlib
import re
import sys
import urllib.request

path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).with_name("requirements.txt")
pins = re.findall(r"^([A-Za-z0-9_.-]+)==([0-9][^ \\\n]*)", path.read_text(), flags=re.M)
head = [line for line in path.read_text().splitlines() if line.startswith("#")]
out = head or ["# Exact versions with the SHA-256 of every published wheel. Regenerate with server/hash_requirements.py."]
for name, ver in pins:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{ver}/json", timeout=20) as resp:
        data = json.load(resp)
    hashes = sorted({f["digests"]["sha256"] for f in data["urls"] if f["packagetype"] == "bdist_wheel"})
    if not hashes:
        raise SystemExit(f"{name}=={ver} has no published wheels; pick another version")
    out.append(f"{name}=={ver} \\")
    out += [f"    --hash=sha256:{h} \\" for h in hashes[:-1]] + [f"    --hash=sha256:{hashes[-1]}"]
path.write_text("\n".join(out) + "\n", newline="\n")
