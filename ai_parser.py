"""
Universal AI Document Parser for Tally Voucher Ingestion
Extracts accounting vouchers from PDF, Excel, CSV, TSV, Images, and Text files.
Includes robust fallback fuzzy-matching against active Tally masters.
"""

import base64
import difflib
from io import BytesIO
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from PIL import Image
from pydantic import BaseModel, Field

# Practical limit: ~300 Megapixels
# Accommodates high-res 600+ DPI multi-bill scans and long receipt rolls without memory exhaustion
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
    raw_ledger_name: str = Field(description="Name of the account/ledger found in the document")
    amount: float = Field(description="Negative for Debits, positive for Credits")


class ParsedVoucher(BaseModel):
    voucher_type: str = Field(description="Purchase, Sales, Payment, Receipt, or Journal")
    date: str = Field(description="Date in YYYYMMDD format")
    party_ledger: str = Field(description="Main party/vendor/customer account name")
    narration: str = Field(description="Brief narration with invoice/reference numbers if available")
    entries: List[LedgerEntry] = Field(description="All debit and credit line items including taxes")


class ExtractionResult(BaseModel):
    vouchers: List[ParsedVoucher]


class UniversalAIParser:
    def __init__(self, api_key: Optional[str] = None, model: str = "gpt-4o"):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import openai
            if not self.api_key:
                raise ValueError("OPENAI_API_KEY is not configured.")
            self._client = openai.OpenAI(api_key=self.api_key)
        return self._client

    @staticmethod
    def _encode_image(image_bytes: bytes) -> str:
        return base64.b64encode(image_bytes).decode("utf-8")

    def _extract_from_tabular(self, file_path: Path, ext: str) -> str:
        """Parses Excel, CSV, and TSV files into normalized JSON."""
        if ext in [".xlsx", ".xls"]:
            df = pd.read_excel(file_path, sheet_name=0)
        elif ext == ".csv":
            df = pd.read_csv(file_path)
        elif ext == ".tsv":
            df = pd.read_csv(file_path, sep="\t")
        else:
            raise ValueError(f"Unsupported tabular format: {ext}")

        df = df.dropna(how="all")
        return df.to_json(orient="records", date_format="iso")

    def _extract_from_pdf(self, file_path: Path, max_pages: int = 150) -> Tuple[str, List[bytes]]:
        """
        Extracts digital text and renders scanned pages from PDF.
        max_pages default is set to 150 pages to accommodate large bank statements and annual ledgers.
        """
        full_text = ""
        rendered_images = []

        if HAS_FITZ:
            doc = fitz.open(file_path)
            num_pages = min(len(doc), max_pages)
            for i in range(num_pages):
                page = doc[i]
                page_text = page.get_text().strip()
                if page_text:
                    full_text += f"\n--- Page {i + 1} ---\n{page_text}"
                else:
                    pix = page.get_pixmap(dpi=200)
                    rendered_images.append(pix.tobytes("png"))
            doc.close()
        elif HAS_PYPDF:
            reader = pypdf.PdfReader(str(file_path))
            num_pages = min(len(reader.pages), max_pages)
            for i in range(num_pages):
                page = reader.pages[i]
                t = page.extract_text()
                if t:
                    full_text += f"\n--- Page {i + 1} ---\n{t.strip()}"
        else:
            raise RuntimeError("Neither PyMuPDF (fitz) nor pypdf is installed to process PDF files.")

        return full_text.strip(), rendered_images

    def _extract_from_image(self, file_path: Path) -> bytes:
        """Loads and optimizes raw image formats (PNG, JPG, WEBP)."""
        with Image.open(file_path) as img:
            buffer = BytesIO()
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            # Quality 85 gives great compression while keeping text sharp for OCR/LLM
            img.save(buffer, format="JPEG", quality=85)
            return buffer.getvalue()

    def parse_file(self, file_path: str, mock_data: Optional[List[Dict[str, Any]]] = None, max_pdf_pages: int = 150) -> List[Dict[str, Any]]:
        """Universal entry point to extract accounting vouchers from any supported format."""
        if mock_data is not None:
            result = ExtractionResult(vouchers=[ParsedVoucher(**v) for v in mock_data])
            return [v.model_dump() for v in result.vouchers]

        path = Path(file_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"File not found or invalid path: {path}")

        ext = path.suffix.lower()
        system_instruction = (
            "You are a Senior Tally Chartered Accountant and automated voucher conversion engine.\n"
            "Rules:\n"
            "1. Output all extracted accounting vouchers adhering to double-entry standards.\n"
            "2. Date must strictly be in YYYYMMDD format.\n"
            "3. Voucher types must strictly be: Purchase, Sales, Receipt, Payment, or Journal.\n"
            "4. Total Debits must equal Total Credits. Tally convention: DEBITS ARE NEGATIVE, CREDITS ARE POSITIVE.\n"
            "5. Extract line items, items, GST heads (CGST, SGST, IGST), and round-offs."
        )

        content_payload: List[Dict[str, Any]] = []

        if ext in [".xlsx", ".xls", ".csv", ".tsv"]:
            raw_data = self._extract_from_tabular(path, ext)
            content_payload.append({
                "type": "text",
                "text": f"Extract accounting vouchers from this tabular data:\n{raw_data}"
            })
        elif ext in [".txt", ".log", ".json"]:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content_payload.append({
                    "type": "text",
                    "text": f"Extract accounting vouchers from this text:\n{f.read()}"
                })
        elif ext == ".pdf":
            digital_text, page_images = self._extract_from_pdf(path, max_pages=max_pdf_pages)
            if digital_text:
                content_payload.append({
                    "type": "text",
                    "text": f"Extract accounting vouchers from this PDF:\n{digital_text}"
                })
            for img_bytes in page_images:
                b64 = self._encode_image(img_bytes)
                content_payload.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"}
                })
        elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
            img_bytes = self._extract_from_image(path)
            b64 = self._encode_image(img_bytes)
            content_payload.append({
                "type": "text",
                "text": "Extract all accounting transactions from this invoice/receipt image."
            })
            content_payload.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
            })
        else:
            raise ValueError(f"Unsupported file format: {ext}")

        response = self.client.beta.chat.completions.parse(
            model=self.model,
            messages=[
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": content_payload},
            ],
            response_format=ExtractionResult,
        )

        extracted = response.choices[0].message.parsed
        return [v.model_dump() for v in extracted.vouchers]

    @staticmethod
    def _fuzzy_match_single(target: str, candidates: List[str]) -> Tuple[str, int]:
        if not candidates:
            return target, 0

        if HAS_THEFUZZ:
            match, score = fuzzy_process.extractOne(target, candidates)
            return match, score
        else:
            target_lower = target.lower().strip()
            best_match = candidates[0]
            best_ratio = 0.0

            for cand in candidates:
                cand_lower = cand.lower().strip()
                if target_lower == cand_lower:
                    return cand, 100
                ratio = difflib.SequenceMatcher(None, target_lower, cand_lower).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_match = cand

            return best_match, int(best_ratio * 100)

    @classmethod
    def match_ledgers(cls, vouchers: List[Dict], tally_masters: List[str], threshold: int = 70) -> List[Dict]:
        """Fuzzy matches extracted party and line item ledgers against active Tally masters."""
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
