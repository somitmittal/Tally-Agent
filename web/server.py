#!/usr/bin/env python3
"""
Tally AI Web Server
Zero-dependency, multi-threaded HTTP server powering the frontend.
Provides REST APIs for document upload, AI parsing, review staging, and Tally voucher ingestion.
"""

import base64
from http import HTTPStatus
from http.server import HTTPServer, BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
import threading
import traceback
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from ai_parser import UniversalAIParser
from mock_tally_server import MockTallyServer, install_in_process_mock, uninstall_in_process_mock, _mock_masters
from pipeline import (
    adjust_edu_mode_date,
    ensure_masters_exist,
    infer_parent_group,
    normalize_date,
    resolve_ledger_name,
    validate_voucher_balance,
    SUPPORTED_EXTENSIONS,
)
from tally_client import TallyClient

UPLOAD_DIR = WORKSPACE_ROOT / ".web_uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_DIR = WORKSPACE_ROOT / "sample_data"

# Global state for server
_mock_server_instance: Optional[MockTallyServer] = None
_tally_host: str = "http://127.0.0.1"
_tally_port: int = 9000
_use_in_process_mock: bool = True

# Install in-process mock by default so testing is instantaneous out-of-the-box
install_in_process_mock()


def get_tally_client(company: Optional[str] = None) -> TallyClient:
    return TallyClient(host=_tally_host, port=_tally_port, company=company)


def check_tally_status() -> Dict[str, Any]:
    global _mock_server_instance, _use_in_process_mock
    client = get_tally_client()
    online = client.is_connected(timeout=1)
    company_info = {}
    masters = []

    if online:
        try:
            company_info = client.get_company_info()
            masters = client.fetch_master_ledgers()
        except Exception:
            pass

    return {
        "online": online,
        "is_mock": _use_in_process_mock or (_mock_server_instance is not None),
        "endpoint": f"{_tally_host}:{_tally_port}",
        "company": company_info.get("name") or "Primary Company",
        "financial_year": company_info.get("year") or "",
        "masters_count": len(masters),
        "masters": sorted(masters) if masters else sorted(list(_mock_masters)),
    }


class TallyApiHandler(BaseHTTPRequestHandler):
    server_version = "TallyAI-Server/1.0"

    def log_message(self, format, *args):
        # Concise logging to stdout
        sys.stdout.write(f"[WebUI] {self.address_string()} - {args[0]} {args[1]} {args[2]}\n")
        sys.stdout.flush()

    def _send_json(self, data: Any, status: int = 200):
        body = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, message: str, status: int = 400):
        self._send_json({"success": False, "error": message}, status=status)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # Static assets
        if path == "/" or path == "/index.html":
            return self._serve_file(WORKSPACE_ROOT / "web" / "static" / "index.html", "text/html; charset=utf-8")

        if path.startswith("/static/"):
            rel_path = path[len("/static/"):]
            local_file = WORKSPACE_ROOT / "web" / "static" / rel_path
            if local_file.is_file():
                mime, _ = mimetypes.guess_type(str(local_file))
                return self._serve_file(local_file, mime or "application/octet-stream")

        # API Endpoints
        if path == "/api/status":
            return self._send_json({"success": True, "data": check_tally_status()})

        if path == "/api/samples":
            return self._handle_get_samples()

        if path == "/api/masters":
            client = get_tally_client()
            masters = client.fetch_master_ledgers() or sorted(list(_mock_masters))
            return self._send_json({"success": True, "masters": masters})

        # Fallback 404
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length)

        try:
            body = json.loads(post_data.decode("utf-8")) if post_data else {}
        except Exception:
            return self._send_error("Invalid JSON body", status=400)

        if path == "/api/mock/toggle":
            return self._handle_toggle_mock(body)

        if path == "/api/sample/load":
            return self._handle_load_sample(body)

        if path == "/api/parse":
            return self._handle_parse_file(body)

        if path == "/api/validate":
            return self._handle_validate(body)

        if path == "/api/push":
            return self._handle_push_to_tally(body)

        if path == "/api/create_ledger":
            return self._handle_create_ledger(body)

        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"Unknown API endpoint")

    def _serve_file(self, filepath: Path, content_type: str):
        if not filepath.is_file():
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"File not found")
            return

        with open(filepath, "rb") as f:
            content = f.read()

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _handle_get_samples(self):
        samples = []
        if SAMPLE_DIR.is_dir():
            for f in sorted(SAMPLE_DIR.iterdir()):
                if f.suffix.lower() in SUPPORTED_EXTENSIONS and not f.name.startswith("mock_"):
                    samples.append({
                        "name": f.name,
                        "size": f.stat().st_size,
                        "ext": f.suffix.lower(),
                        "category": "statement" if "statement" in f.name or "bank" in f.name else "invoice",
                    })
        return self._send_json({"success": True, "samples": samples})

    def _handle_toggle_mock(self, body: Dict):
        global _use_in_process_mock
        enable = body.get("enable")
        if enable is None:
            _use_in_process_mock = not _use_in_process_mock
        else:
            _use_in_process_mock = bool(enable)

        if _use_in_process_mock:
            install_in_process_mock()
        else:
            uninstall_in_process_mock()

        return self._send_json({"success": True, "mock_active": _use_in_process_mock, "status": check_tally_status()})

    def _handle_load_sample(self, body: Dict):
        sample_name = body.get("sample_name", "").strip()
        ocr_engine = body.get("ocr_engine", "auto")
        sample_path = SAMPLE_DIR / sample_name
        if not sample_path.is_file():
            return self._send_error(f"Sample file not found: {sample_name}")

        return self._process_file_path(sample_path, ocr_engine=ocr_engine)

    def _handle_parse_file(self, body: Dict):
        filename = body.get("filename", "uploaded_doc").strip()
        b64_data = body.get("file_data", "")
        pdf_password = body.get("pdf_password") or None
        ocr_engine = body.get("ocr_engine", "auto")

        if not b64_data:
            return self._send_error("No file data received.")

        # Strip data URL header if present (e.g. data:application/pdf;base64,...)
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]

        try:
            file_bytes = base64.b64decode(b64_data)
        except Exception as e:
            return self._send_error(f"Failed to decode base64 file data: {e}")

        # Sanitize filename
        safe_name = re.sub(r"[^\w\.\-]", "_", filename)
        saved_path = UPLOAD_DIR / safe_name
        with open(saved_path, "wb") as f:
            f.write(file_bytes)

        return self._process_file_path(saved_path, pdf_password=pdf_password, ocr_engine=ocr_engine)

    def _process_file_path(self, file_path: Path, pdf_password: Optional[str] = None, ocr_engine: str = "auto"):
        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return self._send_error(
                f"Unsupported format '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )

        try:
            # 1. Fetch current Tally master ledgers
            client = get_tally_client()
            tally_ledgers = client.fetch_master_ledgers() or list(_mock_masters)
        except Exception:
            tally_ledgers = list(_mock_masters)

        # 2. Extract with AI Parser
        try:
            parser = UniversalAIParser()
            raw_vouchers = parser.parse_file(
                str(file_path),
                pdf_password=pdf_password,
                ocr_engine=ocr_engine,
            )
        except Exception as e:
            traceback.print_exc()
            return self._send_error(f"Document parsing failed: {e}")

        if not raw_vouchers:
            return self._send_error("No financial transactions or vouchers could be extracted from this document.")

        # 3. Match against Tally Masters
        matched_vouchers = UniversalAIParser.match_ledgers(raw_vouchers, tally_ledgers)

        # Sort chronologically
        try:
            matched_vouchers.sort(key=lambda v: normalize_date(v.get("date", "")))
        except Exception:
            pass

        # Calculate statistics
        total_dr = 0.0
        total_cr = 0.0
        all_balanced = True
        needs_review_count = 0

        for idx, v in enumerate(matched_vouchers, 1):
            v["id"] = f"vch_{idx}"
            if not v.get("reference"):
                v["reference"] = f"REF-{idx:04d}"

            v_dr = sum(abs(float(e["amount"])) for e in v["entries"] if float(e["amount"]) < 0)
            v_cr = sum(float(e["amount"]) for e in v["entries"] if float(e["amount"]) > 0)
            v["total_debit"] = round(v_dr, 2)
            v["total_credit"] = round(v_cr, 2)
            is_bal = validate_voucher_balance(v)
            v["is_balanced"] = is_bal
            if not is_bal:
                all_balanced = False

            # Check if any entry needs review
            for entry in v["entries"]:
                if entry.get("needs_review"):
                    needs_review_count += 1
                # Ensure entry has parent group suggestion
                if "parent_group" not in entry:
                    entry["parent_group"] = infer_parent_group(
                        entry.get("ledger", ""), v.get("voucher_type", "Journal")
                    )

            total_dr += v_dr
            total_cr += v_cr

        master_set = {m.lower().strip() for m in tally_ledgers}
        matched_ledgers_seen = set()
        new_ledgers_seen = set()

        for v in matched_vouchers:
            for entry in v.get("entries", []):
                led = (entry.get("ledger") or "").strip()
                if led:
                    if led.lower() in master_set:
                        matched_ledgers_seen.add(led)
                    else:
                        new_ledgers_seen.add(led)

        return self._send_json({
            "success": True,
            "filename": file_path.name,
            "file_size": file_path.stat().st_size,
            "engine_used": "Baidu PP-OCRv4 (Offline)" if ocr_engine.lower() in ["baidu", "rapidocr", "offline"] else "Universal AI",
            "vouchers_count": len(matched_vouchers),
            "stats": {
                "total_debit": round(total_dr, 2),
                "total_credit": round(total_cr, 2),
                "all_balanced": all_balanced,
                "needs_review_count": needs_review_count,
                "masters_matched_count": len(matched_ledgers_seen),
                "new_ledgers_count": len(new_ledgers_seen),
            },
            "vouchers": matched_vouchers,
            "known_masters": sorted(tally_ledgers),
        })

    def _handle_validate(self, body: Dict):
        vouchers = body.get("vouchers", [])
        validated = []
        all_balanced = True
        total_dr = 0.0
        total_cr = 0.0

        for idx, v in enumerate(vouchers, 1):
            is_bal = validate_voucher_balance(v)
            if not is_bal:
                all_balanced = False

            v_dr = sum(abs(float(e["amount"])) for e in v.get("entries", []) if float(e.get("amount", 0)) < 0)
            v_cr = sum(float(e.get("amount", 0)) for e in v.get("entries", []) if float(e.get("amount", 0)) > 0)

            v_copy = dict(v)
            v_copy["is_balanced"] = is_bal
            v_copy["total_debit"] = round(v_dr, 2)
            v_copy["total_credit"] = round(v_cr, 2)
            v_copy["diff"] = round(abs(v_dr - v_cr), 2)
            validated.append(v_copy)

            total_dr += v_dr
            total_cr += v_cr

        return self._send_json({
            "success": True,
            "all_balanced": all_balanced,
            "total_debit": round(total_dr, 2),
            "total_credit": round(total_cr, 2),
            "vouchers": validated,
        })

    def _handle_push_to_tally(self, body: Dict):
        vouchers = body.get("vouchers", [])
        if not vouchers:
            return self._send_error("No vouchers provided for ingestion.")

        push_as_optional = body.get("is_optional", True)
        auto_create = body.get("auto_create_masters", True)
        edu_mode = body.get("edu_mode", False)
        company_name = body.get("company_name", "").strip() or None

        client = get_tally_client(company=company_name)

        # Pre-check connectivity
        if not client.is_connected(timeout=2):
            if not _use_in_process_mock:
                return self._send_error(
                    f"Tally XML Gateway unreachable at {client.endpoint}. Start Tally or enable Mock Tally Server."
                )

        company_info = {}
        try:
            company_info = client.get_company_info()
            active_masters = set(client.fetch_master_ledgers())
        except Exception:
            active_masters = set(_mock_masters)

        company_year = company_info.get("year")

        # Step A: Provision masters if enabled
        registered_masters = []
        if auto_create:
            for v in vouchers:
                p_ledger = v.get("matched_party_ledger") or v.get("party_ledger", "")
                if p_ledger and p_ledger not in active_masters:
                    parent = infer_parent_group(p_ledger, v.get("voucher_type", "Journal"), is_party=True)
                    c_res = client.create_ledger(p_ledger, parent_group=parent)
                    if c_res.get("status") == "SUCCESS":
                        active_masters.add(p_ledger)
                        registered_masters.append({"name": p_ledger, "parent": parent})

                for entry in v.get("entries", []):
                    e_ledger = (entry.get("ledger") or "").strip()
                    if e_ledger and e_ledger not in active_masters:
                        parent = entry.get("parent_group") or infer_parent_group(e_ledger, v.get("voucher_type", "Journal"), is_party=False)
                        c_res = client.create_ledger(e_ledger, parent_group=parent)
                        if c_res.get("status") == "SUCCESS":
                            active_masters.add(e_ledger)
                            registered_masters.append({"name": e_ledger, "parent": parent})

        # Step B: Push vouchers
        results = []
        success_count = 0
        failure_count = 0

        for idx, v in enumerate(vouchers, 1):
            raw_date = v.get("date", "")
            if edu_mode:
                v_date = adjust_edu_mode_date(raw_date, target_year=company_year)
            else:
                v_date = normalize_date(raw_date)

            ref_no = v.get("reference") or f"TXN-{idx:04d}"

            entry_ledger_names = [(e.get("ledger") or "").strip() for e in v.get("entries", []) if (e.get("ledger") or "").strip()]
            p_ledger = (v.get("matched_party_ledger") or v.get("party_ledger") or "").strip()
            if not p_ledger or p_ledger not in entry_ledger_names:
                non_bank = [
                    l for l in entry_ledger_names
                    if not any(b in l.lower() for b in ["bank", "cash", "hdfc", "sbi", "icici", "axis"])
                ]
                p_ledger = non_bank[0] if non_bank else (entry_ledger_names[0] if entry_ledger_names else "")

            payload = {
                "date": v_date,
                "voucher_type": v.get("voucher_type", "Journal"),
                "party_ledger": p_ledger,
                "narration": v.get("narration", "Imported via Tally AI Bridge"),
                "voucher_number": str(idx),
                "reference": str(ref_no),
                "entries": [
                    {"ledger": e.get("ledger", ""), "amount": float(e.get("amount", 0.0))}
                    for e in v.get("entries", [])
                ],
            }

            res = client.post_voucher(payload, is_optional=push_as_optional)

            # Auto fallback for educational mode if date fails
            if res.get("status") != "SUCCESS":
                err_text = res.get("message", "").lower()
                if any(k in err_text for k in ["date", "educational", "bounds", "out of range"]):
                    fallback_date = adjust_edu_mode_date(v_date, target_year=company_year)
                    if fallback_date != v_date:
                        payload["date"] = fallback_date
                        retry_res = client.post_voucher(payload, is_optional=push_as_optional)
                        if retry_res.get("status") == "SUCCESS":
                            res = retry_res
                            v_date = fallback_date

            is_ok = res.get("status") == "SUCCESS"
            if is_ok:
                success_count += 1
            else:
                failure_count += 1

            results.append({
                "index": idx,
                "reference": ref_no,
                "voucher_type": payload["voucher_type"],
                "party_ledger": payload["party_ledger"],
                "date": v_date,
                "amount": sum(float(e["amount"]) for e in payload["entries"] if float(e["amount"]) > 0),
                "status": "SUCCESS" if is_ok else "FAILED",
                "message": res.get("message", ""),
                "is_optional": push_as_optional,
            })

        return self._send_json({
            "success": failure_count == 0,
            "total": len(vouchers),
            "success_count": success_count,
            "failure_count": failure_count,
            "is_optional": push_as_optional,
            "new_masters_created": len(registered_masters),
            "registered_masters": registered_masters,
            "results": results,
        })

    def _handle_create_ledger(self, body: Dict):
        name = body.get("name", "").strip()
        parent = body.get("parent_group", "Sundry Creditors").strip()
        if not name:
            return self._send_error("Ledger name cannot be blank.")

        client = get_tally_client()
        res = client.create_ledger(name, parent_group=parent)
        return self._send_json({"success": res.get("status") == "SUCCESS", "result": res})


def run_web_server(port: int = 8080, host: str = "0.0.0.0"):
    server_address = (host, port)
    httpd = ThreadingHTTPServer(server_address, TallyApiHandler)
    url = f"http://localhost:{port}"
    print(f"\n=======================================================")
    print(f"🚀 Tally AI Bridge Web UI is running at:")
    print(f"👉 {url}")
    print(f"=======================================================\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        httpd.server_close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Tally AI Web UI")
    parser.add_argument("--port", type=int, default=8080, help="Web port (default: 8080)")
    parser.add_argument("--host", type=str, default="0.0.0.0", help="Listen host (default: 0.0.0.0)")
    args = parser.parse_args()
    run_web_server(port=args.port, host=args.host)
