#!/usr/bin/env python3
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""Rebuild the generator-v2 download bundles so each embeds its signed
qualification attestation.

For every slug in the platform's v2-apis.json:
  1. locate the newest signed qualification attestation in the toolchain
     store (.factory_state/attestations/*-qual-<slug>.json) and stage a
     byte-identical copy into the bundle source at
     hosted/<slug>/attestation/<file>;
  2. refresh hosted/<slug>/qualification.json from the current
     qualification record (the staged copy predates the step-9 probe fix
     and still showed the superseded QUARANTINED run);
  3. update hosted/<slug>/manifest.json: qualification_state, an
     "attestation" block (file, sha256, algorithm), and the files list;
  4. rebuild packages/<slug>.tar.gz through customers.build_package()
     (the platform's own code path, which records the new SHA-256 in
     product_packages) and assert the recorded checksum matches.
"""
import hashlib
import json
import shutil
import sys
from pathlib import Path

SAAS = Path(__file__).resolve().parent
PLATFORM = SAAS.parent
sys.path.insert(0, str(SAAS))
import customers  # noqa: E402  (platform code path: build_package/package_checksum)

ATTEST_DIR = PLATFORM / "api-mini" / ".factory_state" / "attestations"
QUAL_DIR = PLATFORM / "api-mini" / ".factory_state" / "qualification"
EXCLUDE_PARTS = ("__pycache__", ".pytest_cache")
EXCLUDE_NAMES = ("runner.log", "data.db")


def newest_signed_attestation(slug: str) -> Path:
    candidates = sorted(ATTEST_DIR.glob(f"*-qual-{slug}.json"))
    if not candidates:
        raise SystemExit(f"{slug}: no qualification attestation in store")
    path = candidates[-1]
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("signature_status") != "signed":
        raise SystemExit(f"{slug}: newest attestation is not signed: {path.name}")
    return path


def bundle_files(src: Path) -> list:
    files = []
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        if any(part in EXCLUDE_PARTS for part in rel.split("/")):
            continue
        if rel.endswith(EXCLUDE_NAMES):
            continue
        if rel == "manifest.json":
            continue
        files.append(rel)
    return files


def main() -> int:
    slugs = json.loads((PLATFORM / "v2-apis.json").read_text(encoding="utf-8"))
    results = []
    for slug in slugs:
        src = customers.HOSTED_DIR / slug
        if not src.exists():
            raise SystemExit(f"{slug}: hosted source missing at {src}")
        # 1. Stage the signed attestation (byte-identical copy).
        att_path = newest_signed_attestation(slug)
        att_bytes = att_path.read_bytes()
        att_sha = hashlib.sha256(att_bytes).hexdigest()
        att_record = json.loads(att_bytes)
        att_dest_dir = src / "attestation"
        att_dest_dir.mkdir(exist_ok=True)
        att_dest = att_dest_dir / att_path.name
        if att_dest.exists():
            att_dest.unlink()
        shutil.copyfile(att_path, att_dest)
        # 2. Refresh the qualification record copy (must be QUALIFIED).
        qrec = json.loads((QUAL_DIR / f"{slug}.json").read_text(encoding="utf-8"))
        if qrec.get("state") != "QUALIFIED":
            raise SystemExit(f"{slug}: qualification record state is {qrec.get('state')}, not QUALIFIED")
        (src / "qualification.json").write_text(json.dumps(qrec, indent=2) + "\n", encoding="utf-8")
        # 3. Manifest: state + attestation block + files list.
        manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        manifest["qualification_state"] = qrec["state"]
        manifest["attestation"] = {
            "file": f"attestation/{att_path.name}",
            "sha256": att_sha,
            "algorithm": att_record.get("signature_algorithm"),
            "signature_status": att_record.get("signature_status"),
        }
        manifest["files"] = bundle_files(src)
        (src / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        # 4. Rebuild via the platform's own build_package + DB recording.
        archive = customers.package_path_for(slug)
        if archive.exists():
            archive.unlink()
        built = customers.build_package(slug)
        if built is None or not built.exists():
            raise SystemExit(f"{slug}: build_package failed")
        data = built.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        recorded = customers.package_checksum(slug)
        if recorded != digest:
            raise SystemExit(f"{slug}: product_packages checksum {recorded} != archive {digest}")
        results.append({
            "slug": slug,
            "attestation_file": att_path.name,
            "attestation_sha256": att_sha,
            "bundle_sha256": digest,
            "bundle_bytes": len(data),
            "product_packages_match": True,
        })
        print(f"OK {slug}: bundle {digest[:12]}… ({len(data)} bytes), attestation {att_path.name}")
    print(json.dumps({"rebuilt": len(results)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
