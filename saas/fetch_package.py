#!/usr/bin/env python3
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""Fetch one catalog API package (python folder) from the drive via the
JAVA1KIND Bridge into the VM hosted store. Read-only on the drive."""
import json
import subprocess
import sys
from pathlib import Path

BRIDGE = str(Path.home() / "workspace/custom-connectors/custom.java1kind-bridge/bin/bridge_api.py")
DRIVE_ROOT = "/Volumes/INTELLECTUAL-PROPERTY/API-mini"
STORE = Path.home() / "workspace/api-mini-platform/hosted"


def call(path: str) -> dict:
    out = subprocess.run(["python3", BRIDGE, "GET", path], capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"bridge failed {path}: {out.stderr[-300:]}")
    return json.loads(out.stdout)


def walk(remote: str, local: Path) -> list:
    data = call(f"/files/list?path={remote}")
    files = []
    for e in data["entries"]:
        if e["dir"]:
            files += walk(e["path"], local / e["name"])
        else:
            if e["size"] > 300_000:
                print(f"skip large {e['path']}", flush=True)
                continue
            r = call(f"/files/read?path={e['path']}")
            local.mkdir(parents=True, exist_ok=True)
            (local / e["name"]).write_text(r["content"], encoding="utf-8")
            files.append(str((local / e["name"]).relative_to(STORE)))
            print(f"fetched {e['path']} ({e['size']}b)", flush=True)
    return files


def main() -> int:
    folder, source = sys.argv[1], sys.argv[2]
    base = "generated_apis" if source == "generated" else "archived_apis"
    remote = f"{DRIVE_ROOT}/{base}/{folder}/python"
    dest = STORE / folder
    files = walk(remote, dest / "python")
    lang = "python" if (dest / "python/app/main.py").exists() else "unknown"
    manifest = {"folder": folder, "source": source, "language": lang, "files": files}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "folder": folder, "language": lang, "file_count": len(files)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
