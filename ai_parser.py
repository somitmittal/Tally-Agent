"""
Universal AI Document Parser with Dynamic Provider Support:
- Local LLMs (Ollama, LM Studio, vLLM)
- OpenRouter
- OpenAI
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
from pydantic import BaseModel, Field

# Practical image size limit: ~300 MP
Image.MAX_IMAGE_PIXELS = 300_000_000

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


class ParsedVoucher(BaseModel):
    voucher_type: str
    date: str  # YYYYMMDD
    party_ledger: str
    narration: str
    entries: List[LedgerEntry]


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
            or "local-dummy-key"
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
            "You are a Chartered Accountant assistant for Tally.\n"
            "Extract all financial transactions and return a pure JSON object matching this schema:\n"
            '{\n  "vouchers": [\n    {\n      "voucher_type": "Purchase | Sales | Payment | Receipt | Journal",\n'
            '      "date": "YYYYMMDD",\n      "party_ledger": "Main Account Name",\n      "narration": "Narration text",\n'
            '      "entries": [\n        {"raw_ledger_name": "Account Title", "amount": -100.0} // DEBITS: NEGATIVE, CREDITS: POSITIVE\n      ]\n    }\n  ]\n}\n'
            "Strict Accounting Requirement: Debits and Credits must sum to zero (net sum 0.00)."
        )

        content_payload: List[Dict[str, Any]] = []

        if ext in [".xlsx", ".xls", ".csv", ".tsv"]:
            raw_data = self._extract_from_tabular(path, ext)
            content_payload.append({"type": "text", "text": f"Tabular data:\n{raw_data}"})
        elif ext in [".txt", ".log", ".json"]:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content_payload.append({"type": "text", "text": f.read()})
        elif ext == ".pdf":
            text, images = self._extract_from_pdf(path, max_pages=max_pdf_pages)
            if text:
                content_payload.append({"type": "text", "text": text})
            for b in images:
                b64 = self._encode_image(b)
                content_payload.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
            b64 = self._encode_image(self._extract_from_image(path))
            content_payload.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

        # Works with OpenRouter, Ollama, LM Studio, vLLM, and OpenAI
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": content_payload},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
        )

        content = response.choices[0].message.content or "{}"

        # Strip potential markdown fences returned by some local models (e.g. ```json ... ```)
        clean_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.MULTILINE)
        data = json.loads(clean_json)

        # Handle models returning a root list vs a root object
        if isinstance(data, list):
            data = {"vouchers": data}

        parsed_result = ExtractionResult.model_validate(data)
        return [v.model_dump() for v in parsed_result.vouchers]

    @staticmethod
    def _fuzzy_match_single(target: str, candidates: List[str]) -> Tuple[str, int]:
        if not candidates:
            return target, 0
        if HAS_THEFUZZ:
            return fuzzy_process.extractOne(target, candidates)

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
    def match_ledgers(cls, vouchers: List[Dict], tally_masters: List[str], threshold: int = 70) -> List[Dict]:
        for v in vouchers:
            if tally_masters:
                party_match, p_score = cls._fuzzy_match_single(v["party_ledger"], tally_masters)
                v["matched_party_ledger"] = party_match if p_score >= threshold else v["party_ledger"]
                v["party_confidence"] = p_score
            else:
                v["matched_party_ledger"] = v["party_ledger"]
                v["party_confidence"] = 100

            for entry in v["entries"]:
                if tally_masters:
                    matched_ledger, score = cls._fuzzy_match_single(entry["raw_ledger_name"], tally_masters)
                    entry["ledger"] = matched_ledger if score >= threshold else entry["raw_ledger_name"]
                    entry["confidence"] = score
                    entry["needs_review"] = score < threshold
                else:
                    entry["ledger"] = entry["raw_ledger_name"]
                    entry["confidence"] = 100
                    entry["needs_review"] = False
        return vouchers
