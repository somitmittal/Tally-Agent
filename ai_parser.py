"""
Universal AI Document Parser with Dynamic Provider Support:
- Local LLMs (Ollama, LM Studio, vLLM, LocalAI)
- OpenRouter
- OpenAI
Extracts double-entry accounting vouchers from PDF, Excel, CSV, TSV, Images, and Text files.
"""

import base64
import difflib
from io import BytesIO
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from PIL import Image
from pydantic import BaseModel, Field, field_validator

# Practical image size limit: ~300 MP (high-res 600 DPI multi-page bill scans)
Image.MAX_IMAGE_PIXELS = 300_000_000

def load_dotenv(env_path: Optional[Path] = None) -> None:
    """Loads environment variables from .env file if present and not already in os.environ."""
    if env_path is None:
        env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("\"'")
                    if key and key not in os.environ:
                        os.environ[key] = val
    except Exception:
        pass

load_dotenv()

try:
    from thefuzz import process as fuzzy_process
    HAS_THEFUZZ = True
except ImportError:
    HAS_THEFUZZ = False

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

try:
    import pypdf
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False


class LedgerEntry(BaseModel):
    raw_ledger_name: str
    amount: float  # Negative = Debit, Positive = Credit

    @field_validator("amount", mode="before")
    @classmethod
    def parse_amount(cls, v: Any) -> float:
        if isinstance(v, str):
            v = v.replace(",", "").replace("$", "").replace("₹", "").strip()
        return float(v)


class ParsedVoucher(BaseModel):
    voucher_type: str
    date: str  # YYYYMMDD
    party_ledger: str
    narration: str = "Imported via AI Bridge"
    entries: List[LedgerEntry]

    @field_validator("date", mode="before")
    @classmethod
    def sanitize_date(cls, v: Any) -> str:
        s = str(v).strip()
        digits = re.sub(r"[^\d]", "", s)
        if len(digits) == 8:
            return digits
        return s


class ExtractionResult(BaseModel):
    vouchers: List[ParsedVoucher]


class UniversalAIParser:
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """
        Dynamically detects provider via parameters or environment variables:
        - LLM_BASE_URL: Defaults to OpenAI, or OpenRouter / Ollama / LM Studio
        - LLM_API_KEY: Provider's API key
        - LLM_MODEL: Model identifier
        """
        load_dotenv()
        self.base_url = (
            base_url
            or os.getenv("LLM_BASE_URL")
            or os.getenv("OPENROUTER_BASE_URL")
        )
        self.api_key = (
            api_key
            or os.getenv("LLM_API_KEY")
            or os.getenv("OPENROUTER_API_KEY")
            or os.getenv("OPENAI_API_KEY")
        )
        if not self.api_key:
            if self.base_url and any(
                loc in self.base_url
                for loc in ["localhost", "127.0.0.1", ":11434", ":1234"]
            ):
                self.api_key = "local-dummy-key"
            else:
                raise ValueError(
                    "No LLM API key found. Please set LLM_API_KEY or OPENAI_API_KEY in .env or your environment."
                )

        self.model = (
            model
            or os.getenv("LLM_MODEL")
            or ("gpt-4o" if not self.base_url else "meta-llama/llama-3.3-70b-instruct")
        )
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import openai

            self._client = openai.OpenAI(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._client

    @staticmethod
    def _encode_image(image_bytes: bytes) -> str:
        return base64.b64encode(image_bytes).decode("utf-8")

    def _extract_from_tabular(self, file_path: Path, ext: str) -> str:
        if ext in [".xlsx", ".xls"]:
            df = pd.read_excel(file_path, sheet_name=0)
        elif ext == ".csv":
            df = pd.read_csv(file_path)
        elif ext == ".tsv":
            df = pd.read_csv(file_path, sep="\t")
        else:
            raise ValueError(f"Unsupported tabular format: {ext}")
        return df.dropna(how="all").to_json(orient="records", date_format="iso")

    def _extract_from_pdf(self, file_path: Path, max_pages: int = 150) -> Tuple[str, List[bytes]]:
        full_text = ""
        rendered_images = []
        if HAS_FITZ:
            doc = fitz.open(file_path)
            for i in range(min(len(doc), max_pages)):
                text = doc[i].get_text().strip()
                if text:
                    full_text += f"\n--- Page {i + 1} ---\n{text}"
                else:
                    pix = doc[i].get_pixmap(dpi=200)
                    rendered_images.append(pix.tobytes("png"))
            doc.close()
        elif HAS_PYPDF:
            reader = pypdf.PdfReader(str(file_path))
            for i in range(min(len(reader.pages), max_pages)):
                t = reader.pages[i].extract_text()
                if t:
                    full_text += f"\n--- Page {i + 1} ---\n{t.strip()}"
        return full_text.strip(), rendered_images

    def _extract_from_image(self, file_path: Path) -> bytes:
        with Image.open(file_path) as img:
            buf = BytesIO()
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            img.save(buf, format="JPEG", quality=85)
            return buf.getvalue()

    def parse_file(
        self,
        file_path: str,
        mock_data: Optional[List[Dict[str, Any]]] = None,
        max_pdf_pages: int = 150,
    ) -> List[Dict[str, Any]]:
        if mock_data is not None:
            res = ExtractionResult(vouchers=[ParsedVoucher(**v) for v in mock_data])
            return [v.model_dump() for v in res.vouchers]

        path = Path(file_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        ext = path.suffix.lower()
        system_instruction = (
            "You are a Senior Chartered Accountant for TallyPrime and Tally.ERP 9.\n"
            "Analyze the document and convert every accounting transaction into standard double-entry format.\n"
            "Return a strictly valid JSON object matching this schema:\n"
            "{\n"
            '  "vouchers": [\n'
            "    {\n"
            '      "voucher_type": "Purchase | Sales | Payment | Receipt | Journal",\n'
            '      "date": "YYYYMMDD",\n'
            '      "party_ledger": "Vendor, Customer, or Bank Name",\n'
            '      "narration": "Brief narration including invoice/bill number",\n'
            '      "entries": [\n'
            '        {"raw_ledger_name": "Ledger Account Name", "amount": -100.0}\n'
            "      ]\n"
            "    }\n"
            "  ]\n"
            "}\n\n"
            "STRICT RULES FOR TALLY DOUBLE ENTRY:\n"
            "1. IN TALLY XML: ALL DEBITS ARE NEGATIVE NUMBERS, ALL CREDITS ARE POSITIVE NUMBERS.\n"
            "2. FOR PURCHASE INVOICES:\n"
            "   - Vendor/Creditor Party Account is CREDIT -> POSITIVE AMOUNT (e.g. +59000.0)\n"
            "   - Purchase/Expense Account is DEBIT -> NEGATIVE AMOUNT (e.g. -50000.0)\n"
            "   - Input Tax/GST is DEBIT -> NEGATIVE AMOUNT (e.g. -9000.0, or -4500.0 CGST and -4500.0 SGST)\n"
            "3. FOR SALES INVOICES:\n"
            "   - Customer/Debtor Party Account is DEBIT -> NEGATIVE AMOUNT (e.g. -59000.0)\n"
            "   - Sales Account is CREDIT -> POSITIVE AMOUNT (e.g. +50000.0)\n"
            "   - Output Tax/GST is CREDIT -> POSITIVE AMOUNT (e.g. +9000.0)\n"
            "4. NET BALANCE: The sum of all amounts across all entries in a voucher MUST EQUAL 0.00.\n"
            "5. Always include the party ledger entry inside the 'entries' list."
        )

        content_payload: List[Dict[str, Any]] = []

        if ext in [".xlsx", ".xls", ".csv", ".tsv"]:
            raw_data = self._extract_from_tabular(path, ext)
            content_payload.append({"type": "text", "text": f"Tabular data to extract:\n{raw_data}"})
        elif ext in [".txt", ".log", ".json"]:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content_payload.append({"type": "text", "text": f"Text content to extract:\n{f.read()}"})
        elif ext == ".pdf":
            text, images = self._extract_from_pdf(path, max_pages=max_pdf_pages)
            if text:
                content_payload.append({"type": "text", "text": f"PDF Text:\n{text}"})
            for b in images:
                b64 = self._encode_image(b)
                content_payload.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
            b64 = self._encode_image(self._extract_from_image(path))
            content_payload.append({"type": "text", "text": "Extract all accounting transactions from this invoice/receipt image."})
            content_payload.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
        else:
            raise ValueError(f"Unsupported file format: {ext}")

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": content_payload},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
            )
        except Exception as e:
            if "response_format" in str(e).lower() or "400" in str(e):
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": content_payload},
                    ],
                    temperature=0.0,
                )
            else:
                raise

        content = response.choices[0].message.content or "{}"
        clean_json = re.sub(
            r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.MULTILINE
        )
        try:
            data = json.loads(clean_json)
        except json.JSONDecodeError:
            match = re.search(r"(\{.*\})", clean_json, re.DOTALL)
            if match:
                data = json.loads(match.group(1))
            else:
                raise ValueError(f"Could not parse valid JSON from LLM: {content}")

        if isinstance(data, list):
            data = {"vouchers": data}

        parsed_result = ExtractionResult.model_validate(data)
        vouchers = [v.model_dump() for v in parsed_result.vouchers]
        return [self._auto_balance_voucher(v) for v in vouchers]

    @staticmethod
    def _auto_balance_voucher(voucher: Dict[str, Any]) -> Dict[str, Any]:
        """Ensures debits and credits sum to 0.00 by correcting common LLM sign errors."""
        entries = voucher.get("entries", [])
        if not entries:
            return voucher
        total = sum(float(e["amount"]) for e in entries)
        if abs(total) < 0.05:
            return voucher

        v_type = voucher.get("voucher_type", "").lower()
        party_name = voucher.get("party_ledger", "").lower().strip()

        # In Purchase/Payment: Party is positive (credit), expenses/taxes are negative (debits)
        if v_type in ["purchase", "payment"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                if name != party_name and amt > 0:
                    e["amount"] = -amt

        # In Sales/Receipt: Party is negative (debit), revenue/taxes are positive (credits)
        elif v_type in ["sales", "sale", "receipt"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                if name != party_name and amt < 0:
                    e["amount"] = -amt

        # Check if small rounding difference remains (<= 0.50)
        new_total = sum(float(e["amount"]) for e in entries)
        if 0 < abs(new_total) <= 0.50:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                if name != party_name:
                    e["amount"] = round(float(e["amount"]) - new_total, 2)
                    break

        return voucher

    @staticmethod
    def _fuzzy_match_single(target: str, candidates: List[str]) -> Tuple[str, int]:
        if not candidates:
            return target, 0
        if HAS_THEFUZZ:
            res = fuzzy_process.extractOne(target, candidates)
            if res:
                return res[0], int(res[1])
            return target, 0

        target_lower = target.lower().strip()
        best_cand, best_ratio = candidates[0], 0.0
        for cand in candidates:
            if target_lower == cand.lower().strip():
                return cand, 100
            ratio = difflib.SequenceMatcher(None, target_lower, cand.lower().strip()).ratio()
            if ratio > best_ratio:
                best_ratio, best_cand = ratio, cand
        return best_cand, int(best_ratio * 100)

    @classmethod
    def match_ledgers(
        cls, vouchers: List[Dict], tally_masters: List[str], threshold: int = 70
    ) -> List[Dict]:
        for v in vouchers:
            if tally_masters:
                party_match, p_score = cls._fuzzy_match_single(
                    v["party_ledger"], tally_masters
                )
                v["matched_party_ledger"] = (
                    party_match if p_score >= threshold else v["party_ledger"]
                )
                v["party_confidence"] = p_score
            else:
                v["matched_party_ledger"] = v["party_ledger"]
                v["party_confidence"] = 100

            for entry in v["entries"]:
                raw_name = entry.get("raw_ledger_name") or entry.get("ledger", "")
                if tally_masters:
                    matched_ledger, score = cls._fuzzy_match_single(
                        raw_name, tally_masters
                    )
                    entry["ledger"] = (
                        matched_ledger if score >= threshold else raw_name
                    )
                    entry["confidence"] = score
                    entry["needs_review"] = score < threshold
                else:
                    entry["ledger"] = raw_name
                    entry["confidence"] = 100
                    entry["needs_review"] = False
        return vouchers
