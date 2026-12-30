#!/usr/bin/env python3
"""Launch-readiness report: configured vs missing, never secret values.

Usage: python3 scripts/check_launch_readiness.py [--json]
Exit 0 = everything needed for paid launch is configured;
exit 1 = gaps remain (listed). See docs/launch-checklist.md.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Load .env if present (names/values into process env only).
env_file = ROOT / ".env"
if env_file.is_file():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

from platform import capture, payments  # noqa: E402
from platform.billing import operator_contact, support_contact  # noqa: E402
from platform.mailer import Mailer  # noqa: E402


def report() -> dict:
    pay, cap = payments.status(), capture.status()
    mail = Mailer().status()
    support, operator = support_contact(), operator_contact()
    checks = {
        "hosting_secrets": all(
            len(os.environ.get(n, "").strip()) >= 24
            and "change-me" not in os.environ.get(n, "")
            and "example" not in os.environ.get(n, "")
            for n in ("PLATFORM_ADMIN_TOKEN",
                      "PLATFORM_JOB_SIGNING_SECRET",
                      "PLATFORM_SETTINGS_KEY")),
        "payments_live": pay["payments_live"],
        "smtp_delivery": bool(mail["configured"] and mail["from_set"]),
        "support_published": bool(support["published"]),
        "operator_published": bool(operator["published"]),
        "whatsapp_capture": bool(
            cap["whatsapp"]["verify_token_set"]
            and cap["whatsapp"]["app_secret_set"]
            and cap["whatsapp"]["access_token_set"]
            and cap["whatsapp"]["phone_number_id_set"]
            and cap["whatsapp"]["routed"]),
        "email_capture": bool(cap["email_imap"]["configured"]),
    }
    # Paid launch needs the first five; capture slots are optional.
    paid_ready = all(checks[k] for k in (
        "hosting_secrets", "payments_live", "smtp_delivery",
        "support_published", "operator_published"))
    return {"paid_launch_ready": paid_ready, "checks": checks,
            "payments": pay, "mail": mail, "capture": cap,
            "support_published": support["published"],
            "operator_missing": operator["missing"]}


def main() -> int:
    data = report()
    if "--json" in sys.argv:
        print(json.dumps(data, indent=2))
    else:
        print("Launch readiness (docs/launch-checklist.md)")
        for name, ok in data["checks"].items():
            print(f"  {'OK  ' if ok else 'GAP '} {name}")
        if data["operator_missing"]:
            print("  operator still to publish:",
                  ", ".join(data["operator_missing"]))
        print("Paid launch ready:", "YES" if data["paid_launch_ready"]
              else "NO — gaps above need keys/registration/operator "
                   "steps; the app stays honest about each one.")
    return 0 if data["paid_launch_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
