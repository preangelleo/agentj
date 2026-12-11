"""R-0101: pin every file cf's install may hold (agentj/cloudflare_tree.json), one digest per lockfile package.

    python3 tests/cf_tree_gen.py fetch <cache>          every lockfile tarball (all platforms), SHA-512 checked
    python3 tests/cf_tree_gen.py write <cache>          → agentj/cloudflare_tree.json
    python3 tests/cf_tree_gen.py compare <cache> <dir>  installed node_modules vs the tarballs (proves npm keeps the bytes)

A package's digest = cloudflare.tree_digest over its regular files (npm drops the tarball's first path part)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import sys
import tarfile
import urllib.request

HOST = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))
from agentj import cloudflare as cfm  # noqa: E402

OUT = HOST / "agentj/cloudflare_tree.json"


def packages() -> dict:
    return {k.split("node_modules/", 1)[1]: v for k, v in json.loads(cfm.LOCK.read_text())["packages"].items() if k}


def tgz(cache: pathlib.Path, name: str) -> pathlib.Path:
    return cache / (name.replace("/", "__") + ".tgz")


def fetch(cache: pathlib.Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    for name, meta in packages().items():
        algo, _, want = meta["integrity"].partition("-")
        dest = tgz(cache, name)
        if not dest.exists():
            req = urllib.request.Request(meta["resolved"], headers={"User-Agent": "agentj"})
            with urllib.request.urlopen(req, timeout=300) as r:       # noqa: S310 — lockfile URLs
                dest.write_bytes(r.read())
        if base64.b64encode(hashlib.new(algo, dest.read_bytes()).digest()).decode() != want:
            dest.unlink()
            raise SystemExit(f"{name}: integrity mismatch")
        print("ok", name)


def of_tarball(path: pathlib.Path) -> str:
    rows = {}
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            rel = m.name.lstrip("./").split("/", 1)
            if len(rel) == 2 and rel[1]:
                rows[os.path.normpath(rel[1])] = hashlib.sha256(t.extractfile(m).read()).hexdigest()
    return cfm.tree_digest(rows.items())


def table(cache: pathlib.Path) -> dict:
    return {name: of_tarball(tgz(cache, name)) for name in sorted(packages())}


def main(argv) -> int:
    cmd, cache = argv[0], pathlib.Path(argv[1])
    if cmd == "fetch":
        fetch(cache)
    elif cmd == "write":
        OUT.write_text(json.dumps({"cf": cfm.VERSION, "packages": table(cache)}, indent=0, sort_keys=True) + "\n")
        print(OUT)
    elif cmd == "compare":
        want, nm, bad = table(cache), pathlib.Path(argv[2]), 0
        for name in sorted(want):
            if (nm / name).is_dir():
                got = cfm.dir_digest(nm / name)
                bad += got != want[name]
                print("same" if got == want[name] else "DIFF", name)
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
