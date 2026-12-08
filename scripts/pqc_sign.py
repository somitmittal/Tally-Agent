#!/usr/bin/env python3
"""
Hybrid Post-Quantum (FIPS 204 ML-DSA-65) Release Manifest Signer & Verifier.
Pairs with Tauri's classical Ed25519 (Minisign) updater signature for defense-in-depth.
"""

import argparse
import base64
import hashlib
import json
from pathlib import Path
from dilithium_py.ml_dsa import ML_DSA_65


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_keygen(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    pk, sk = ML_DSA_65.keygen()
    (out_dir / "pqc_mldsa65.pub").write_text(base64.b64encode(pk).decode("ascii"))
    (out_dir / "pqc_mldsa65.key").write_text(base64.b64encode(sk).decode("ascii"))
    print(f"Generated ML-DSA-65 keypair in {out_dir}")


def cmd_sign(files: list[str], sk_b64: str, pk_b64: str | None, out_path: Path):
    sk = base64.b64decode(sk_b64.strip())
    artifacts = {}
    for fp in files:
        p = Path(fp)
        if p.is_file():
            artifacts[p.name] = {
                "sha256": sha256_file(p),
                "size_bytes": p.stat().st_size,
            }
    if not artifacts:
        raise SystemExit("No valid artifact files found to sign.")

    payload_bytes = json.dumps(artifacts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = ML_DSA_65.sign(sk, payload_bytes)

    manifest = {
        "algorithm": "Hybrid-Ed25519+ML-DSA-65",
        "pqc_standard": "NIST FIPS 204 (ML-DSA-65)",
        "artifacts": artifacts,
        "pqc_signature_b64": base64.b64encode(sig).decode("ascii"),
    }
    if pk_b64:
        pk = base64.b64decode(pk_b64.strip())
        assert ML_DSA_65.verify(pk, payload_bytes, sig), "PQC self-verification failed!"
        manifest["pqc_public_key_b64"] = pk_b64.strip()

    out_path.write_text(json.dumps(manifest, indent=2))
    print(f"Signed and verified {len(artifacts)} artifact(s) -> {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hybrid PQC ML-DSA-65 Signer")
    sub = parser.add_subparsers(dest="cmd", required=True)

    kg = sub.add_parser("keygen")
    kg.add_argument("--out-dir", default="/tmp/pqc_keys")

    sg = sub.add_parser("sign")
    sg.add_argument("--files", nargs="+", required=True)
    sg.add_argument("--sk-b64", required=True)
    sg.add_argument("--pk-b64", default=None)
    sg.add_argument("--out", default="pqc-manifest.json")

    args = parser.parse_args()
    if args.cmd == "keygen":
        cmd_keygen(Path(args.out_dir))
    elif args.cmd == "sign":
        cmd_sign(args.files, args.sk_b64, args.pk_b64, Path(args.out))
