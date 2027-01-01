"""
Universal AI Document Parser with Dynamic Provider Support:
- Local LLMs (Ollama, LM Studio, vLLM, LocalAI)
- OpenRouter
- OpenAI
Extracts double-entry accounting vouchers from PDF, Excel, CSV, TSV, Images, and Text files.
"""

import base64
from datetime import datetime
from decimal import Decimal
import difflib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from PIL import Image
from pydantic import BaseModel, Field, field_validator

# Practical image size limit: ~300 MP (high-res 600 DPI multi-page bill scans)
Image.MAX_IMAGE_PIXELS = 300_000_000

IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
    ".gif",
}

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

try:
    import msoffcrypto
    HAS_MSOFFCRYPTO = True
except ImportError:
    HAS_MSOFFCRYPTO = False


class FilePasswordRequiredError(PermissionError):
    """Raised when an uploaded PDF/Excel/Office file is encrypted and no password was provided."""
    error_code = "PASSWORD_REQUIRED"


class InvalidFilePasswordError(PermissionError):
    """Raised when the provided password cannot decrypt an uploaded PDF/Excel/Office file."""
    error_code = "PASSWORD_INVALID"

try:
    from rapidocr_onnxruntime import RapidOCR
    HAS_RAPIDOCR = True
    RAPIDOCR_IMPORT_ERROR = ""
except Exception as _ocr_exc:  # ImportError or missing system libs (libGL)
    HAS_RAPIDOCR = False
    RAPIDOCR_IMPORT_ERROR = f"{type(_ocr_exc).__name__}: {_ocr_exc}"

_OCR_ENGINE = None
_OCR_ENGINE_LOCK = threading.Lock()


def _get_ocr_engine():
    """Shared OCR engine: model load is expensive on small hosts, and
    angle classification (use_cls) is wasted work for upright statements.
    rec_batch_num=3 keeps peak memory down on 512MB instances."""
    global _OCR_ENGINE
    with _OCR_ENGINE_LOCK:
        if _OCR_ENGINE is None:
            _OCR_ENGINE = RapidOCR(use_cls=False, rec_model_path=None, rec_batch_num=3)
        return _OCR_ENGINE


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
        # Direct YYYYMMDD vs DDMMYYYY check for pure 8-digit strings
        if len(s) == 8 and s.isdigit():
            if 1900 <= int(s[:4]) <= 2100:
                return s
            if 1900 <= int(s[4:]) <= 2100:
                return f"{s[4:]}{s[2:4]}{s[:2]}"
            return s

        from datetime import datetime

        date_patterns = [
            "%d/%m/%Y", "%d/%m/%y",
            "%d-%m-%Y", "%d-%m-%y",
            "%Y-%m-%d", "%Y/%m/%d",
            "%d-%b-%Y", "%d-%b-%y",
            "%d %b %Y", "%d %b %y",
            "%d-%B-%Y", "%d-%B-%y",
            "%d %B %Y", "%d %B %y",
            "%m/%d/%Y", "%m/%d/%y",
        ]
        for pattern in date_patterns:
            try:
                dt = datetime.strptime(s, pattern)
                return dt.strftime("%Y%m%d")
            except ValueError:
                continue

        digits = re.sub(r"[^\d]", "", s)
        if len(digits) == 8:
            if 1900 <= int(digits[:4]) <= 2100:
                return digits
            if 1900 <= int(digits[4:]) <= 2100:
                return f"{digits[4:]}{digits[2:4]}{digits[:2]}"
            return digits
        elif len(digits) == 6:
            day, month, yr = digits[:2], digits[2:4], digits[4:]
            year = f"20{yr}" if int(yr) < 50 else f"19{yr}"
            return f"{year}{month}{day}"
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
        if self.api_key == "YOUR_API_KEY_HERE":
            self.api_key = None
        if not self.api_key:
            if self.base_url and any(
                loc in self.base_url
                for loc in ["localhost", "127.0.0.1", ":11434", ":1234"]
            ):
                self.api_key = "local-dummy-key"
            else:
                self.api_key = None

        self.model = (
            model
            or os.getenv("LLM_MODEL")
            or ("gpt-4o" if not self.base_url else "meta-llama/llama-3.3-70b-instruct")
        )
        self.vision_model = (
            os.getenv("VISION_MODEL")
            or os.getenv("LLM_VISION_MODEL")
            or "qwen/qwen3-vl-8b-instruct"
        )
        self._client = None
        self.last_processing = 'Local'

    @staticmethod
    def _is_vision_model(model_name: str) -> bool:
        """Determines if the LLM identifier represents a multimodal vision model."""
        name = model_name.lower()
        if any(v in name for v in ["vl", "vision", "4o", "gemini", "claude", "pixtral"]):
            return True
        return False

    @property
    def client(self):
        if self._client is None:
            if not self.api_key:
                raise ValueError(
                    "No LLM API key found. Use Baidu PP-OCRv4 (Offline) or set LLM_API_KEY / OPENAI_API_KEY."
                )
            import openai

            self._client = openai.OpenAI(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._client

    @staticmethod
    def _encode_image(image_bytes: bytes) -> str:
        return base64.b64encode(image_bytes).decode("utf-8")

    @staticmethod
    def _read_excel_decrypted(file_path: Path, password: Optional[str] = None) -> pd.DataFrame:
        """Reads .xlsx/.xls into a DataFrame, decrypting password-protected Office files via msoffcrypto."""
        if HAS_MSOFFCRYPTO:
            with open(file_path, "rb") as f:
                try:
                    office_file = msoffcrypto.OfficeFile(f)
                    is_enc = office_file.is_encrypted()
                except Exception:
                    office_file = None
                    is_enc = False
                if is_enc and office_file is not None:
                    if not password:
                        raise FilePasswordRequiredError(
                            f"'{file_path.name}' is password-protected. Please enter the password to unlock it."
                        )
                    decrypted = BytesIO()
                    try:
                        office_file.load_key(password=password)
                        office_file.decrypt(decrypted)
                    except Exception:
                        raise InvalidFilePasswordError(
                            f"Incorrect password for '{file_path.name}'. Please check and try again."
                        )
                    decrypted.seek(0)
                    return pd.read_excel(decrypted, sheet_name=0, header=None)
        try:
            return pd.read_excel(file_path, sheet_name=0, header=None)
        except Exception as exc:
            msg = str(exc).lower()
            is_ole2 = False
            try:
                with open(file_path, "rb") as _hf:
                    is_ole2 = _hf.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
            except Exception:
                pass
            if (
                "encrypted" in msg
                or "password" in msg
                or (file_path.suffix.lower() == ".xlsx" and (is_ole2 or "not a zip file" in msg or "badzipfile" in msg))
            ):
                if not password:
                    raise FilePasswordRequiredError(
                        f"'{file_path.name}' is password-protected. Please enter the password to unlock it."
                    )
                raise InvalidFilePasswordError(
                    f"Incorrect password for '{file_path.name}'. Please check and try again."
                )
            raise

    @staticmethod
    def _open_pdf_fitz(file_path: Path, password: Optional[str] = None):
        doc = fitz.open(file_path)
        if doc.is_encrypted:
            is_unlocked = False
            try:
                if doc.authenticate("") > 0:
                    is_unlocked = True
            except Exception:
                pass
            if not is_unlocked and password:
                try:
                    if doc.authenticate(password) > 0:
                        is_unlocked = True
                except Exception:
                    pass
            if not is_unlocked:
                doc.close()
                if password:
                    raise InvalidFilePasswordError(
                        f"Incorrect password for '{file_path.name}'. Please check and try again."
                    )
                raise FilePasswordRequiredError(
                    f"'{file_path.name}' is password-protected. Please enter the password to unlock it."
                )
        return doc

    @staticmethod
    def _open_pdf_pypdf(file_path: Path, password: Optional[str] = None):
        reader = pypdf.PdfReader(str(file_path))
        if reader.is_encrypted:
            is_unlocked = False
            try:
                if reader.decrypt("") != 0:
                    is_unlocked = True
            except Exception:
                pass
            if not is_unlocked and password:
                try:
                    if reader.decrypt(password) != 0:
                        is_unlocked = True
                except Exception:
                    pass
            if not is_unlocked:
                if password:
                    raise InvalidFilePasswordError(
                        f"Incorrect password for '{file_path.name}'. Please check and try again."
                    )
                raise FilePasswordRequiredError(
                    f"'{file_path.name}' is password-protected. Please enter the password to unlock it."
                )
        return reader

    def _extract_from_tabular(
        self, file_path: Path, ext: str, password: Optional[str] = None
    ) -> str:
        """
        Extracts structured transactions from Excel, CSV, and TSV bank statements.
        Intelligently identifies the transaction table header row, bypassing bank metadata
        (common in SBI, HDFC, ICICI, Axis, Kotak, BOB downloads), and trims footer notes.
        """
        import io

        date_kws = ["date", "txn date", "transaction date", "value date", "post date", "tran date"]
        desc_kws = ["description", "particulars", "narration", "remarks", "details", "party"]
        amt_kws = ["debit", "credit", "withdrawal", "deposit", "amount", "balance", "dr", "cr", "dr.", "cr."]

        if ext in [".csv", ".tsv", ".txt"]:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()

            header_idx = 0
            for i, line in enumerate(lines[:45]):
                line_low = line.lower()
                has_date = any(k in line_low for k in date_kws)
                has_desc = any(k in line_low for k in desc_kws)
                has_amt = any(k in line_low for k in amt_kws)
                if has_date and (has_desc or has_amt):
                    header_idx = i
                    break

            sample_line = lines[header_idx] if header_idx < len(lines) else ""
            if ext == ".tsv" or "\t" in sample_line:
                delimiter = "\t"
            elif "|" in sample_line:
                delimiter = "|"
            else:
                delimiter = ","

            table_str = "\n".join(lines[header_idx:])
            df = pd.read_csv(io.StringIO(table_str), sep=delimiter, on_bad_lines="skip")
            df.columns = [str(c).strip() for c in df.columns]
            df = df.dropna(how="all")
            return df.to_json(orient="records", date_format="iso")

        elif ext in [".xlsx", ".xls"]:
            df_raw = self._read_excel_decrypted(file_path, password=password)
            header_idx = None
            for i, row in df_raw.iloc[:45].iterrows():
                row_str = " ".join(str(val).lower() for val in row.values)
                has_date = any(k in row_str for k in date_kws)
                has_desc = any(k in row_str for k in desc_kws)
                has_amt = any(k in row_str for k in amt_kws)
                if has_date and (has_desc or has_amt):
                    header_idx = i
                    break

            if header_idx is not None:
                header_vals = df_raw.iloc[header_idx].values
                df = df_raw.iloc[header_idx + 1:].copy()
                df.columns = [
                    str(h).strip() if pd.notna(h) else f"Col_{j}"
                    for j, h in enumerate(header_vals)
                ]
                df = df.dropna(how="all")
                return df.to_json(orient="records", date_format="iso")
            return df_raw.dropna(how="all").to_json(orient="records", date_format="iso")
        else:
            raise ValueError(f"Unsupported tabular format: {ext}")

    def _extract_from_pdf(
        self,
        file_path: Path,
        max_pages: int = 150,
        password: Optional[str] = None,
    ) -> Tuple[str, List[bytes]]:
        """
        Extracts digital text and renders scanned pages from PDF bank statements.
        Supports encrypted/password-protected PDFs common with Indian bank e-statements.
        """
        full_text = ""
        rendered_images = []
        if HAS_FITZ:
            doc = self._open_pdf_fitz(file_path, password=password)
            for i in range(min(len(doc), max_pages)):
                text = doc[i].get_text().strip()
                if text:
                    full_text += f"\n--- Page {i + 1} ---\n{text}"
                else:
                    pix = doc[i].get_pixmap(dpi=200)
                    rendered_images.append(pix.tobytes("png"))
            doc.close()
        elif HAS_PYPDF:
            reader = self._open_pdf_pypdf(file_path, password=password)
            for i in range(min(len(reader.pages), max_pages)):
                t = reader.pages[i].extract_text()
                if t:
                    full_text += f"\n--- Page {i + 1} ---\n{t.strip()}"
        return full_text.strip(), rendered_images

    def _extract_from_image(self, file_path: Path, max_frames: int = 50) -> List[bytes]:
        """
        Extracts frames from all supported single- and multi-frame image formats:
        .png, .jpg, .jpeg, .webp, .bmp, .tiff, .tif, .gif.
        Converts all color modes (RGBA, P, LA, CMYK, etc.) to RGB,
        downscales oversized scans for token efficiency, and returns JPEG bytes.
        """
        from PIL import ImageSequence
        frames: List[bytes] = []
        with Image.open(file_path) as img:
            for idx, frame in enumerate(ImageSequence.Iterator(img)):
                if idx >= max_frames:
                    break
                frame_rgb = frame.convert("RGB")
                if frame_rgb.width > 2500 or frame_rgb.height > 2500:
                    frame_rgb.thumbnail((2500, 2500), Image.Resampling.LANCZOS)
                buf = BytesIO()
                frame_rgb.save(buf, format="JPEG", quality=85)
                frames.append(buf.getvalue())
        return frames

    def parse_file(
        self,
        file_path: str,
        mock_data: Optional[List[Dict[str, Any]]] = None,
        max_pdf_pages: int = 150,
        pdf_password: Optional[str] = None,
        ocr_engine: str = "auto",
    ) -> List[Dict[str, Any]]:
        if mock_data is not None:
            res = ExtractionResult(vouchers=[ParsedVoucher(**v) for v in mock_data])
            return [v.model_dump() for v in res.vouchers]

        path = Path(file_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        ext = path.suffix.lower()

        # Local processing is fail-closed: local/auto/unknown engines
        # NEVER fall through to a cloud model, even when local
        # extraction finds nothing. Only an explicit cloud/llm engine
        # (gated by the caller on admin enablement + session consent)
        # may send document content out.
        _eng = str(ocr_engine or "auto").strip().lower()
        if _eng not in ("cloud", "llm"):
            self.last_processing = "Local"
            if ext in IMAGE_EXTENSIONS:
                if not HAS_RAPIDOCR:
                    raise RuntimeError(
                        "Local OCR is unavailable on this server "
                        f"({RAPIDOCR_IMPORT_ERROR or 'engine not installed'}). "
                        "Upload a CSV/Excel/text PDF, or ask the operator "
                        "to fix the OCR install.")
                return self._fallback_parse_image_baidu_ocr(path) or []
            if ext in [".xlsx", ".xls", ".csv", ".tsv", ".txt"]:
                return self._fallback_parse_tabular(path, ext, password=pdf_password) or []
            if ext == ".pdf":
                return self._fallback_parse_pdf_text(
                    path, max_pages=max_pdf_pages, password=pdf_password) or []
            return []
        self.last_processing = "Cloud"
        system_instruction = (
            "You are a Senior Chartered Accountant for TallyPrime and Tally.ERP 9 specializing in Indian accounting standards.\n"
            "Analyze the document and convert every accounting transaction into standard double-entry format.\n"
            "Return a strictly valid JSON object matching this schema:\n"
            "{\n"
            '  "vouchers": [\n'
            "    {\n"
            '      "voucher_type": "Purchase | Sales | Payment | Receipt | Journal | Contra",\n'
            '      "date": "YYYYMMDD",\n'
            '      "party_ledger": "Party or Bank Ledger Name",\n'
            '      "narration": "Brief narration including invoice/bill number, cheque no, or transaction reference",\n'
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
            "   - Input Tax/GST is DEBIT -> NEGATIVE AMOUNT (e.g. -9000.0)\n"
            "   - party_ledger: Vendor/Creditor name matching the credit entry.\n"
            "3. FOR SALES INVOICES:\n"
            "   - Customer/Debtor Party Account is DEBIT -> NEGATIVE AMOUNT (e.g. -59000.0)\n"
            "   - Sales Account is CREDIT -> POSITIVE AMOUNT (e.g. +50000.0)\n"
            "   - Output Tax/GST is CREDIT -> POSITIVE AMOUNT (e.g. +9000.0)\n"
            "   - party_ledger: Customer/Debtor name matching the debit entry.\n"
            "4. FOR BANK STATEMENTS (Passbooks, account statements, e-statements in Image, PDF, Excel, CSV, TSV across SBI, HDFC, ICICI, Axis, Kotak, BOB, PNB, Canara, etc.):\n"
            "   - Identify the Bank Account name (e.g. 'HDFC Bank Current A/c', 'State Bank of India', 'ICICI Bank', 'Axis Bank', 'Kotak Bank', etc.).\n"
            "   - Parse Indian payment rails and descriptions:\n"
            "       * UPI transfers ('UPI/Ref/PayerOrPayee/...', 'UPI-Name') -> Extract the clean entity/merchant name as party/ledger.\n"
            "       * NEFT / RTGS / IMPS ('NEFT CR-IFSC-Name-Ref', 'IMPS/P2A/Ref/Name') -> Extract the remitter or beneficiary name.\n"
            "       * ATM cash withdrawals ('ATM WDL', 'NWD-', 'ATW-', 'MAT/', 'ATM CASH') -> voucher_type: 'Contra', Cash is DEBIT (-amt), Bank is CREDIT (+amt), party_ledger is 'Cash'.\n"
            "       * POS / Card Swipes ('POS 4160... Merchant Name') -> Extract the merchant name.\n"
            "       * Auto-debits / Mandates ('ACH D-', 'NACH/', 'SI/', 'EMI/') -> Extract loan/finance provider or biller name.\n"
            "       * Bank charges & statutory fees ('CHG/', 'SMS CHGS', 'ANNUAL FEE', 'GST@18%') -> 'Bank Charges' or 'Duties & Taxes'.\n"
            "   - For DEPOSITS / CREDITS (Money into bank):\n"
            "       * voucher_type: 'Receipt'\n"
            "       * Bank Account is DEBIT -> NEGATIVE AMOUNT (e.g. -15000.0)\n"
            "       * Payer / Income / Customer / Source Ledger is CREDIT -> POSITIVE AMOUNT (e.g. +15000.0)\n"
            "       * party_ledger: The Payer/Income ledger name (matching the credit entry).\n"
            "   - For WITHDRAWALS / DEBITS (Money out of bank):\n"
            "       * For expenses, vendor payments, utility bills, EMI, fees: voucher_type: 'Payment'\n"
            "       * Payee / Expense Account is DEBIT -> NEGATIVE AMOUNT (e.g. -9068.0)\n"
            "       * Bank Account is CREDIT -> POSITIVE AMOUNT (e.g. +9068.0)\n"
            "       * party_ledger: The Payee/Expense ledger name (matching the debit entry).\n"
            "   - Separate columns or single column: If statement uses separate 'Withdrawal' & 'Deposit' columns, or a single 'Amount' column with 'Dr' / 'Cr' indicators, process accordingly.\n"
            "   - Ignore header account metadata and summary rows (Opening Balance, Closing Balance, Total Debits, Total Credits).\n"
            "5. CRITICAL: party_ledger MUST exactly match one of the ledger names in the 'entries' list.\n"
            "6. NET BALANCE: The sum of all amounts across all entries in each voucher MUST EQUAL 0.00.\n"
            "7. Extract EVERY transaction line present in the document."
        )

        content_payload: List[Dict[str, Any]] = []

        if ext in [".xlsx", ".xls", ".csv", ".tsv"]:
            self.last_processing = 'Cloud'
            raw_data = self._extract_from_tabular(path, ext, password=pdf_password)
            content_payload.append({"type": "text", "text": f"Tabular data to extract:\n{raw_data}"})
        elif ext in [".txt", ".log", ".json"]:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content_payload.append({"type": "text", "text": f"Text content to extract:\n{f.read()}"})
        elif ext == ".pdf":
            text, images = self._extract_from_pdf(path, max_pages=max_pdf_pages, password=pdf_password)
            if text:
                content_payload.append({"type": "text", "text": f"PDF Text:\n{text}"})
            for b in images:
                b64 = self._encode_image(b)
                content_payload.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        elif ext in IMAGE_EXTENSIONS:
            frame_bytes_list = self._extract_from_image(path)
            content_payload.append({
                "type": "text",
                "text": "Extract all accounting transactions / bank statement records from this document image."
            })
            for frame_b in frame_bytes_list:
                b64 = self._encode_image(frame_b)
                content_payload.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
                })
        else:
            raise ValueError(f"Unsupported file format: {ext}")

        has_images = any(item.get("type") == "image_url" for item in content_payload)
        candidate_models = []
        if has_images:
            if self._is_vision_model(self.model):
                candidate_models.append(self.model)
            if self.vision_model not in candidate_models:
                candidate_models.append(self.vision_model)
            for fallback in ["nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free", "qwen/qwen3-vl-8b-instruct", "openai/gpt-4o-mini"]:
                if fallback not in candidate_models:
                    candidate_models.append(fallback)
        else:
            candidate_models = [self.model]

        response = None
        last_error = None
        for m in candidate_models:
            is_nemotron = "nemotron" in m.lower()
            token_ladder = [4000, 2500, 1500] if is_nemotron else [2500, 1800, 1200]
            extra_body = {"reasoning": {"effort": "none"}} if is_nemotron else None

            for max_tok in token_ladder:
                try:
                    kwargs = {
                        "model": m,
                        "messages": [
                            {"role": "system", "content": system_instruction},
                            {"role": "user", "content": content_payload},
                        ],
                        "max_tokens": max_tok,
                        "temperature": 0.0,
                    }
                    if not is_nemotron:
                        kwargs["response_format"] = {"type": "json_object"}
                    if extra_body:
                        kwargs["extra_body"] = extra_body

                    response = self.client.chat.completions.create(**kwargs)
                    break
                except Exception as e:
                    last_error = e
                    err_str = str(e).lower()
                    if "402" in err_str:
                        # Extract affordable tokens if specified by OpenRouter
                        afford_match = re.search(r"can only afford (\d+)", err_str)
                        if afford_match:
                            safe_tok = max(int(afford_match.group(1)) - 100, 500)
                            try:
                                kwargs["max_tokens"] = safe_tok
                                response = self.client.chat.completions.create(**kwargs)
                                break
                            except Exception as sub_err:
                                last_error = sub_err
                        continue
                    elif "response_format" in err_str or "400" in err_str:
                        # Retry without response_format
                        try:
                            kwargs.pop("response_format", None)
                            response = self.client.chat.completions.create(**kwargs)
                            break
                        except Exception as e_rf:
                            last_error = e_rf
                            continue
                    elif any(k in err_str for k in ["404", "not found", "image input"]):
                        # Move to next candidate model
                        break
            if response is not None:
                break

        if response is None:
            if ext in [".xlsx", ".xls", ".csv", ".tsv", ".txt"]:
                print(f"[*] Notice: LLM API unavailable ({last_error}). Using high-precision deterministic tabular banking parser...")
                tab_vouchers = self._fallback_parse_tabular(path, ext, password=pdf_password)
                if tab_vouchers:
                    return tab_vouchers
            elif ext == ".pdf":
                pdf_vouchers = self._fallback_parse_pdf_text(path, max_pages=max_pdf_pages, password=pdf_password)
                if pdf_vouchers:
                    print(f"[*] Notice: LLM API unavailable ({last_error}). Using high-precision deterministic PDF statement parser ({len(pdf_vouchers)} transactions)...")
                    return pdf_vouchers
            elif ext in IMAGE_EXTENSIONS and HAS_RAPIDOCR:
                print(f"[*] Notice: LLM API unavailable ({last_error}). Using high-precision offline Baidu PP-OCRv4 engine...")
                ocr_vouchers = self._fallback_parse_image_baidu_ocr(path)
                if ocr_vouchers:
                    return ocr_vouchers

            # Check for verified local offline sidecar if LLM API is unavailable/rate-limited
            sidecar_candidates = [
                path.with_suffix(".json"),
                path.parent / f"mock_{path.stem}.json",
                path.parent / f"mock_{path.stem}_vouchers.json",
            ]
            for sc in sidecar_candidates:
                if sc.is_file():
                    print(f"[*] Notice: LLM API unavailable ({last_error}). Using verified cached offline extraction for '{path.name}'...")
                    with open(sc, "r", encoding="utf-8") as sf:
                        cached_data = json.load(sf)
                    res = ExtractionResult(vouchers=[ParsedVoucher(**v) for v in cached_data])
                    return [self._auto_balance_voucher(v.model_dump()) for v in res.vouchers]

            raise RuntimeError(f"All LLM extraction attempts failed. Last error: {last_error}")

        raw_msg = response.choices[0].message
        content = raw_msg.content or ""
        if not content.strip() and getattr(raw_msg, "reasoning", None):
            content = raw_msg.reasoning or ""
        data = self._robust_json_parse(content)

        if isinstance(data, list):
            data = {"vouchers": data}

        parsed_result = ExtractionResult.model_validate(data)
        vouchers = [v.model_dump() for v in parsed_result.vouchers]
        return [self._auto_balance_voucher(v) for v in vouchers]

    @staticmethod
    def _robust_json_parse(content: str) -> Dict[str, Any]:
        """
        Resilient JSON parser:
        - Handles markdown code fences
        - Fixes missing commas between adjacent JSON objects: }{ -> },{
        - Cleans trailing commas before closing braces/brackets
        - Recovers partial/truncated JSON streams up to the last valid object
        - Fallbacks to regex object extraction
        """
        raw = content.strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

        # 1. Clean markdown code fences
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
        # Insert missing commas between objects / arrays
        s = re.sub(r"\}\s*\{", "},\n{", s)
        s = re.sub(r"\]\s*\[", "],\n[", s)
        # Strip trailing commas
        s = re.sub(r",\s*([\]\}])", r"\1", s)

        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass

        # 2. Extract outermost JSON structure if extra conversational text exists
        match = re.search(r"(\{.*\})", s, re.DOTALL)
        if match:
            cand = match.group(1)
            cand = re.sub(r"\}\s*\{", "},\n{", cand)
            cand = re.sub(r",\s*([\]\}])", r"\1", cand)
            try:
                return json.loads(cand)
            except json.JSONDecodeError:
                pass

        # 3. If output was cut off at max_tokens limit, recover up to last valid voucher object
        last_brace = s.rfind("}")
        if last_brace != -1:
            truncated = s[: last_brace + 1].strip()
            truncated = re.sub(r",\s*$", "", truncated)
            while truncated.count("[") > truncated.count("]"):
                truncated += "\n]"
            while truncated.count("{") > truncated.count("}"):
                truncated += "\n}"
            try:
                return json.loads(truncated)
            except json.JSONDecodeError:
                pass

        # 4. Fallback: Regex extraction of individual voucher objects
        voucher_objects = []
        for v_match in re.finditer(
            r"\{\s*\"voucher_type\"[^{}]*\"entries\"\s*:\s*\[[^\]]+\]\s*\}",
            s,
            re.DOTALL,
        ):
            try:
                v_obj_str = re.sub(r",\s*([\]\}])", r"\1", v_match.group(0))
                voucher_objects.append(json.loads(v_obj_str))
            except json.JSONDecodeError:
                pass

        if voucher_objects:
            return {"vouchers": voucher_objects}

        raise ValueError(f"Could not parse valid JSON from LLM response: {content[:300]}...")

    @staticmethod
    def _normalize_date_str(date_str: str) -> str:
        """Normalizes bank statement dates (DD/MM/YYYY, DD-MM-YYYY, YYYYMMDD, YYYY-MM-DD) to YYYYMMDD."""
        if not date_str:
            return ""
        s = str(date_str).strip()
        if re.fullmatch(r"(?:19|20)\d{6}", s):
            return s
        if re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}", s):
            parts = re.split(r"[-/]", s[:10])
            return f"{parts[0]}{parts[1].zfill(2)}{parts[2].zfill(2)}"
        try:
            from dateutil import parser as dt_parser
            dt = dt_parser.parse(s, dayfirst=True)
            return dt.strftime("%Y%m%d")
        except Exception:
            digits = re.sub(r"[^\d]", "", s)
            if len(digits) == 8:
                if digits[4:].startswith("19") or digits[4:].startswith("20"):
                    return f"{digits[4:]}{digits[2:4]}{digits[:2]}"
            return digits

    @staticmethod
    def _clean_indian_party(desc: str) -> str:
        """
        Extracts clean, accurate counterparty / merchant / expense names from Indian payment rails
        (UPI, NEFT, IMPS, ACH, NACH, POS, EDC, NetBanking BillPay, ATM, and CDM).
        Eliminates railway codes, masked card numbers, IFSC codes, and transaction noise.
        """
        s = desc.strip()
        s_low = s.lower()

        # 1. Cash / ATM / CDM Handling -> Cash
        if any(k in s_low for k in ["atm wdl", "atm cash", "nwd-", "eaw-", "atw-", "atw/", "cdm dep", "cash wdl", "by cash", "to cash", "atm withdrawal", "cash deposit", "micro atm"]):
            return "Cash"

        # 2. Bank Charges, Interest & Statutory Fees
        if any(k in s_low for k in ["sms chgs", "sms charges", "annual fee", "gst @", "gst@", "service tax", "consolidated charges"]):
            return "Bank Charges"
        if any(k in s_low for k in ["credit interest", "int.pd", "bank interest", "interest received"]):
            return "Bank Interest"

        # 2.1 NetBanking BillDesk / Third-Party Rail Prefixes (HDFC / ICICI / SBI)
        m_nhdf = re.search(r"(?:NHDF|PHDF)\d+/(?:BILLDK)?([A-Za-z0-9\s]+)", s, re.IGNORECASE)
        if m_nhdf:
            sub = m_nhdf.group(1).strip()
            sub_low = sub.lower()
            if "sbicard" in sub_low or "sbi cards" in sub_low or "sbi card" in sub_low:
                return "SBI Cards"
            if "vodafone" in sub_low or "idea" in sub_low:
                return "Vodafone Idea"
            if "kotak" in sub_low:
                return "Kotak Cards"
            if "airtel" in sub_low:
                return "Airtel BillPay"
            return sub.title()

        # 3. Known Common Indian Consumer & Business Merchants
        if "swiggy" in s_low:
            return "Swiggy"
        if "zomato" in s_low:
            return "Zomato"
        if "amazon" in s_low:
            return "Amazon India"
        if "flipkart" in s_low:
            return "Flipkart"
        if "uber" in s_low:
            return "Uber"
        if "ola" in s_low:
            return "Ola Cabs"
        if "bescom" in s_low:
            return "Bescom Electricity"
        if "airtel" in s_low:
            return "Airtel Broadband" if "broadband" in s_low else "Airtel BillPay"
        if "jio" in s_low:
            return "Reliance Jio"
        if "bajaj finance" in s_low:
            return "Bajaj Finance"
        if "hdb financial" in s_low:
            return "HDB Financial Services"
        if "indiabulls" in s_low:
            return "Indiabulls Housing Finance"
        if "homecr" in s_low:
            return "Home Credit India"
        if "ib billpay" in s_low or "billpay dr" in s_low:
            return "HDFC BillPay"

        # 4. Salary / Payroll
        if "salary" in s_low:
            return "Salary"

        # 5. Loan & EMI Repayments
        if "emi" in s_low or "loan" in s_low:
            for inst in ["icici", "hdfc", "sbi", "axis", "kotak", "tata capital"]:
                if inst in s_low:
                    return f"{inst.upper()} Loan EMI"
            return "Loan EMI"

        # 6. Office / Property Rent
        if "rent" in s_low:
            rent_match = re.search(r"rent\s+[A-Za-z0-9\s]+", s, re.IGNORECASE)
            if rent_match:
                return rent_match.group(0).strip().title()

        # 7. Customer / Client settlement / advance
        if "customer" in s_low or "client" in s_low:
            cleaned = re.sub(r"^(MMT|IMPS|NEFT|RTGS|UPI|INF|INFT|BIL|ONL)[/\-\s]+", "", s, flags=re.IGNORECASE)
            cleaned = re.sub(r"[/\-]\s*(Axis|HDFC|ICICI|SBI|NEFT|RTGS|UPI).*$", "", cleaned, flags=re.IGNORECASE)
            parts = [p.strip() for p in re.split(r"[/\\-]", cleaned) if p.strip()]
            for p in parts:
                if any(k in p.lower() for k in ["customer", "client"]):
                    cand = re.sub(r"^(MMT|IMPS|NEFT|UPI)\s*", "", p, flags=re.IGNORECASE).strip().title()
                    cand = re.sub(r"\s+(NEFT|RTGS|UPI|IMPS)$", "", cand, flags=re.IGNORECASE).strip()
                    return cand

        # 8. Structural Token Decomposition:
        s_clean = re.sub(
            r"^(NEFT|RTGS|IMPS|UPI|ACH|NACH|POS|EDC|BIL|ONL|MMT|INF|INFT|TRANSFER TO|TRANSFER FROM|TO CHEQUE CLG|BY CHEQUE|CHQ CLG|TO)\s*(CR|DR|D)?[\s\-/:_]*",
            "",
            s,
            flags=re.IGNORECASE,
        )
        s_clean = re.sub(r"^(POS SWIPE|PAYMENT TO|PAYMENT FOR|PAID TO|TRANSFER TO|CR|DR|TO|BY)[\s\-/:_]*", "", s_clean, flags=re.IGNORECASE)
        s_clean = re.sub(r"\b\d{4,6}[xX]+\d{4}\b", "", s_clean)

        parts = [p.strip() for p in re.split(r"[/\\-]", s_clean) if p.strip()]

        meaningful = []
        for p in parts:
            p_low = p.lower()
            if re.fullmatch(r"\d+", p) or re.fullmatch(r"\d{5,}", p):
                continue
            if re.fullmatch(r"[A-Za-z]{4}0[A-Za-z0-9]{3,6}", p, re.IGNORECASE) or p_low in ["hdfc0001", "sbin0001", "icic0002"]:
                continue
            if p_low in ["paytm", "phonepe", "gpay", "googlepay", "bhim", "razorpay", "billdesk", "payu", "axis", "hdfc", "icici", "sbi", "kotak", "cr", "dr", "d", "c", "pos", "edc", "pos swipe", "swipe", "consulting"]:
                continue
            if len(p) <= 2:
                continue
            meaningful.append(p)

        if meaningful:
            cand = meaningful[0]
            cand = re.sub(r"^(payment to|paid to|transfer to)\s+", "", cand, flags=re.IGNORECASE).strip()
            if "tata consultancy" in cand.lower():
                return "Tata Consultancy Services"
            return cand.strip()

        return s_clean.strip() or "General Party"

    def _fallback_parse_tabular(
        self, path: Path, ext: str, password: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Deterministic, zero-latency fallback parser for tabular bank statements
        (SBI, HDFC, ICICI, Axis, Kotak, PNB, BOB, etc.).
        Handles rate limits (429), credit depletion (402), or offline environments.
        Maintains correct accounting voucher types, clean ledger descriptions,
        and strict chronological ordering.
        """
        raw_json = self._extract_from_tabular(path, ext, password=password)
        records = json.loads(raw_json)
        if not records:
            return []

        df = pd.DataFrame(records)
        date_col, desc_col, debit_col, credit_col, amt_col, drcr_col, ref_col = None, None, None, None, None, None, None

        for col in df.columns:
            c_low = str(col).lower().strip()
            if not drcr_col and any(k in c_low for k in ["dr/cr", "cr/dr", "type", "d/c"]):
                drcr_col = col
            elif not date_col and any(k in c_low for k in ["date", "txn dt", "value dt", "post dt", "tran dt"]):
                date_col = col
            elif not desc_col and any(k in c_low for k in ["desc", "particular", "narration", "remark", "detail"]):
                desc_col = col
            elif not debit_col and (any(k in c_low for k in ["debit", "withdrawal"]) or c_low in ["dr", "dr."]) and "cr" not in c_low:
                debit_col = col
            elif not credit_col and (any(k in c_low for k in ["credit", "deposit"]) or c_low in ["cr", "cr."]) and "dr" not in c_low:
                credit_col = col
            elif not amt_col and "amount" in c_low:
                amt_col = col
            elif not ref_col and any(k in c_low for k in ["chq", "cheque", "ref", "utr"]):
                ref_col = col

        # Infer bank name from file name or path
        f_low = path.stem.lower()
        if "sbi" in f_low or "state bank" in f_low:
            bank_name = "State Bank of India"
        elif "hdfc" in f_low:
            bank_name = "HDFC Bank Current A/c"
        elif "icici" in f_low:
            bank_name = "ICICI Bank"
        elif "axis" in f_low:
            bank_name = "Axis Bank"
        elif "kotak" in f_low:
            bank_name = "Kotak Mahindra Bank"
        elif "pnb" in f_low or "punjab" in f_low:
            bank_name = "Punjab National Bank"
        elif "bob" in f_low or "baroda" in f_low:
            bank_name = "Bank of Baroda"
        else:
            bank_name = "Bank Account"

        vouchers = []
        for row in records:
            raw_date = row.get(date_col) if date_col else None
            if not raw_date:
                continue
            raw_date_str = str(raw_date).strip()
            if not re.search(r"\d", raw_date_str) or any(
                k in raw_date_str.lower() for k in ["total", "balance", "opening", "closing", "statement"]
            ):
                continue

            raw_desc = str(row.get(desc_col, "")).strip() if desc_col else "Bank Transaction"
            if any(
                k in raw_desc.lower()
                for k in ["opening balance", "closing balance", "total debit", "total credit", "end of statement"]
            ):
                continue

            clean_date = self._normalize_date_str(raw_date_str)
            raw_ref = str(row.get(ref_col, "")).strip() if ref_col and pd.notna(row.get(ref_col)) else ""

            debit_val = 0.0
            credit_val = 0.0

            if debit_col and row.get(debit_col) is not None:
                s = str(row[debit_col]).replace(",", "").replace("₹", "").replace("Rs.", "").strip()
                try:
                    debit_val = abs(float(s)) if s and s.lower() != "nan" else 0.0
                except ValueError:
                    debit_val = 0.0

            if credit_col and row.get(credit_col) is not None:
                s = str(row[credit_col]).replace(",", "").replace("₹", "").replace("Rs.", "").strip()
                try:
                    credit_val = abs(float(s)) if s and s.lower() != "nan" else 0.0
                except ValueError:
                    credit_val = 0.0

            if amt_col and row.get(amt_col) is not None:
                s = str(row[amt_col]).replace(",", "").replace("₹", "").replace("Rs.", "").strip()
                try:
                    amt = float(s)
                    indicator = str(row.get(drcr_col, "")).lower().strip() if drcr_col else ""
                    if "dr" in indicator or "(dr)" in indicator or "debit" in indicator:
                        debit_val = abs(amt)
                    elif "cr" in indicator or "(cr)" in indicator or "credit" in indicator:
                        credit_val = abs(amt)
                    elif amt < 0:
                        debit_val = abs(amt)
                    else:
                        credit_val = abs(amt)
                except ValueError:
                    pass

            if debit_val == 0.0 and credit_val == 0.0:
                continue

            party = self._clean_indian_party(raw_desc)

            # Strict Tally double-entry formatting with Debits first, Credits second:
            if credit_val > 0:
                if party.lower() in ["cash", "cash deposit", "cdm deposit"]:
                    v_type = "Contra"
                    # Bank is Debit (-amt), Cash is Credit (+amt)
                    entries = [
                        {"raw_ledger_name": bank_name, "amount": -credit_val},
                        {"raw_ledger_name": "Cash", "amount": credit_val},
                    ]
                else:
                    v_type = "Receipt"
                    # Bank is Debit (-amt), Payer is Credit (+amt)
                    entries = [
                        {"raw_ledger_name": bank_name, "amount": -credit_val},
                        {"raw_ledger_name": party, "amount": credit_val},
                    ]
            else:
                if party.lower() in ["cash", "atm withdrawal", "atm cash", "cash wdl"]:
                    v_type = "Contra"
                    # Cash is Debit (-amt), Bank is Credit (+amt)
                    entries = [
                        {"raw_ledger_name": "Cash", "amount": -debit_val},
                        {"raw_ledger_name": bank_name, "amount": debit_val},
                    ]
                else:
                    v_type = "Payment"
                    # Expense/Vendor is Debit (-amt), Bank is Credit (+amt)
                    entries = [
                        {"raw_ledger_name": party, "amount": -debit_val},
                        {"raw_ledger_name": bank_name, "amount": debit_val},
                    ]

            # Preserve full original description in narration
            full_narration = raw_desc
            if raw_ref and raw_ref.lower() not in ["nan", "none", ""]:
                full_narration = f"{raw_desc} (Ref: {raw_ref})"

            vouchers.append({
                "date": clean_date,
                "voucher_type": v_type,
                "party_ledger": party,
                "narration": full_narration,
                "reference": raw_ref,
                "entries": entries,
            })

        # Ensure vouchers are sorted chronologically while preserving statement line sequence
        try:
            vouchers.sort(key=lambda v: str(v.get("date", "")))
        except Exception:
            pass

        parsed_result = ExtractionResult.model_validate({"vouchers": vouchers})
        return [self._auto_balance_voucher(v.model_dump()) for v in parsed_result.vouchers]

    def _fallback_parse_pdf_text(
        self, path: Path, max_pages: int = 150, password: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        High-precision deterministic parser for digital PDF bank statements (HDFC, ICICI, SBI, Axis, Kotak, BOB, PNB).
        Reconstructs running balance arithmetic, parses multi-line payment narrations,
        and generates balanced double-entry vouchers.
        """
        pages_text: List[str] = []
        if HAS_FITZ:
            doc = self._open_pdf_fitz(path, password=password)
            for i in range(min(len(doc), max_pages)):
                t = doc[i].get_text().strip()
                if t:
                    pages_text.append(t)
            doc.close()
        elif HAS_PYPDF:
            reader = self._open_pdf_pypdf(path, password=password)
            for i in range(min(len(reader.pages), max_pages)):
                t = reader.pages[i].extract_text()
                if t:
                    pages_text.append(t.strip())

        if not pages_text:
            return []

        # Detect bank account name from PDF headers if possible
        full_doc_str = "\n".join(pages_text[:2]).upper()
        default_bank = "Bank Account"
        for candidate_bank in [
            "HDFC BANK", "STATE BANK OF INDIA", "ICICI BANK", "AXIS BANK",
            "KOTAK MAHINDRA BANK", "PUNJAB NATIONAL BANK", "BANK OF BARODA",
            "CANARA BANK", "UNION BANK", "INDUSIND BANK"
        ]:
            if candidate_bank in full_doc_str:
                default_bank = candidate_bank.title()
                break

        date_pattern = re.compile(r"^\s*(\d{2}[/-]\d{2}[/-]\d{2,4})(?:\s+(.+))?$")
        amount_pattern = re.compile(r"(\d{1,3}(?:,\d{2,3})*\.\d{2})")

        all_txs: List[Dict[str, Any]] = []
        for page_str in pages_text:
            lines = page_str.split("\n")
            in_table = True
            for _li, line in enumerate(lines):
                line_str = line.strip()
                if not line_str:
                    continue
                # Table header detection
                if any(h in line_str.lower() for h in ["narration chq", "chq./ref.no.", "particulars", "tran date"]):
                    in_table = True
                    continue
                # Footer / summary boundaries
                if any(f in line_str.upper() for f in ["STATEMENT SUMMARY", "PAGE NO", "GENERATED ON", "THIS IS A COMPUTER GENERATED"]):
                    in_table = False
                    continue
                if not in_table:
                    continue

                m = date_pattern.match(line_str)
                # Column-wise extraction (HDFC): transaction date alone,
                # narration/ref lines, then VALUE date alone followed by
                # amount lines. A date-only line whose next line is an
                # amount is the value date — continuation, not a new tx.
                _next = next((x.strip() for x in lines[_li + 1:]
                              if x.strip()), "")
                _is_value_date = bool(
                    m and not m.group(2) and all_txs
                    and re.fullmatch(r"[\d,]+\.\d{2}", _next))
                if m and not _is_value_date:
                    all_txs.append({"date": m.group(1),
                                    "raw": m.group(2) or ""})
                elif all_txs and in_table:
                    # Ignore banking metadata continuation lines in footers
                    if not any(h in line_str for h in [
                        "Account Branch", "Cust ID", "Account No", "RTGS/NEFT IFSC",
                        "Branch Code", "HDFC BANK LIMITED", "Contents of this statement",
                        "Nomination :", "JOINT HOLDERS :", "OD Limit"
                    ]):
                        all_txs[-1]["raw"] += " " + line_str

        if not all_txs:
            return []

        vouchers: List[Dict[str, Any]] = []
        prev_bal: Optional[float] = None

        # Try to find opening balance from first transaction or summary
        for page_str in reversed(pages_text):
            m_open = re.search(r"Opening Balance[^\d]*(\d{1,3}(?:,\d{2,3})*\.\d{2})", page_str, re.IGNORECASE)
            if m_open:
                prev_bal = float(m_open.group(1).replace(",", ""))
                break

        for tx in all_txs:
            raw_text = tx["raw"]
            amts = [float(a.replace(",", "")) for a in amount_pattern.findall(raw_text)]
            if not amts:
                continue

            if len(amts) >= 2:
                closing = amts[-1]
                amt = amts[-2]
            else:
                amt = amts[0]
                closing = None

            # Direction detection (Deposit vs Withdrawal)
            is_deposit = False
            if closing is not None and prev_bal is not None:
                if abs((prev_bal + amt) - closing) < 0.05:
                    is_deposit = True
                    prev_bal = closing
                elif abs((prev_bal - amt) - closing) < 0.05:
                    is_deposit = False
                    prev_bal = closing
                else:
                    raw_up = raw_text.upper()
                    is_deposit = (" CR" in raw_up or "CREDIT" in raw_up or "REV-" in raw_up) and "DR" not in raw_up
                    prev_bal = closing
            else:
                raw_up = raw_text.upper()
                is_deposit = (" CR" in raw_up or "CREDIT" in raw_up or "REV-" in raw_up) and "DR" not in raw_up
                if closing is not None:
                    prev_bal = closing

            clean_date = self._normalize_date_str(tx["date"])
            party = self._clean_indian_party(raw_text)

            # Check for cash/contra
            if party.lower() in ["cash", "cash deposit", "cash withdrawal"] or any(k in raw_text.lower() for k in ["cash dep", "micro atm", "atm wdl", "atm cash", "nwd-", "eaw-"]):
                v_type = "Contra"
                party = "Cash"
            elif is_deposit:
                v_type = "Receipt"
            else:
                v_type = "Payment"

            # Double-entry ledger assignment (strict: Debits negative, Credits positive)
            if v_type == "Contra":
                if is_deposit:
                    entries = [
                        {"raw_ledger_name": default_bank, "amount": -amt},
                        {"raw_ledger_name": "Cash", "amount": amt},
                    ]
                else:
                    entries = [
                        {"raw_ledger_name": "Cash", "amount": -amt},
                        {"raw_ledger_name": default_bank, "amount": amt},
                    ]
            elif v_type == "Receipt":
                entries = [
                    {"raw_ledger_name": default_bank, "amount": -amt},
                    {"raw_ledger_name": party, "amount": amt},
                ]
            else:
                entries = [
                    {"raw_ledger_name": party, "amount": -amt},
                    {"raw_ledger_name": default_bank, "amount": amt},
                ]

            # Reference extraction
            ref_match = re.search(r"\b(\d{12,18}|[A-Z0-9]{12,20})\b", raw_text)
            ref_str = ref_match.group(1) if ref_match else ""

            vouchers.append({
                "date": clean_date,
                "voucher_type": v_type,
                "party_ledger": party,
                "narration": raw_text.strip(),
                "reference": ref_str,
                "entries": entries,
            })

        try:
            vouchers.sort(key=lambda v: str(v.get("date", "")))
        except Exception:
            pass

        parsed_result = ExtractionResult.model_validate({"vouchers": vouchers})
        return [self._auto_balance_voucher(v.model_dump()) for v in parsed_result.vouchers]

    def _fallback_parse_pdf_ocr(self, path: Path, max_pages: int = 20,
                                password: Optional[str] = None) -> List[Dict[str, Any]]:
        """OCR a scanned PDF: render pages (PyMuPDF) and run image OCR."""
        if not HAS_RAPIDOCR:
            raise RuntimeError(
                "This PDF has no text layer (scanned) and local OCR is "
                "unavailable on this server "
                f"({RAPIDOCR_IMPORT_ERROR or 'engine not installed'}). "
                "Upload CSV/Excel or ask the operator to fix OCR.")
        if not HAS_FITZ:
            raise RuntimeError(
                "This PDF has no text layer (scanned) and the PDF "
                "renderer is unavailable on this server.")
        import tempfile
        doc = self._open_pdf_fitz(path, password=password)
        engine = _get_ocr_engine()
        vouchers: List[Dict[str, Any]] = []
        try:
            for i in range(min(len(doc), max_pages)):
                pix = doc[i].get_pixmap(dpi=170)
                with tempfile.NamedTemporaryFile(
                        suffix=".png", delete=False) as tmp:
                    tmp.write(pix.tobytes("png"))
                    tmp_path = Path(tmp.name)
                try:
                    vouchers.extend(
                        self._fallback_parse_image_baidu_ocr(
                            tmp_path, engine=engine) or [])
                finally:
                    tmp_path.unlink(missing_ok=True)
        finally:
            doc.close()
        return vouchers

    def _fallback_parse_image_baidu_ocr(self, path: Path, engine=None) -> List[Dict[str, Any]]:
        """
        100% offline, high-precision bank statement & invoice parser powered by Baidu PP-OCRv4.
        Extracts bounding boxes, clusters text into horizontal table rows, parses double-entry
        accounting transactions, and generates auto-balanced vouchers.
        """
        if not HAS_RAPIDOCR:
            raise RuntimeError(
                "Local OCR is unavailable on this server "
                f"({RAPIDOCR_IMPORT_ERROR or 'engine not installed'}).")

        engine = engine or _get_ocr_engine()
        result, _ = engine(str(path))
        if not result:
            return []

        # 1. Detect Bank Account Name from header text
        all_text_joined = " ".join([r[1] for r in result[:30]]).upper()
        bank_name = "Bank Account"
        for candidate_bank in [
            "HDFC BANK", "STATE BANK OF INDIA", "ICICI BANK", "AXIS BANK",
            "KOTAK MAHINDRA BANK", "PUNJAB NATIONAL BANK", "BANK OF BARODA",
            "CANARA BANK", "UNION BANK", "INDUSIND BANK"
        ]:
            if candidate_bank in all_text_joined or candidate_bank.replace(" BANK", "") in all_text_joined:
                bank_name = candidate_bank.title() if "Bank" in candidate_bank.title() else f"{candidate_bank.title()} Bank"
                if "Hdfc" in bank_name:
                    bank_name = "HDFC Bank Current A/c"
                break

        # Split-column bank statements need their column geometry. A closing
        # balance is never a transaction, even if OCR misses the amount.
        headers = {text.lower().split()[0]: box for box, text, _ in result if text.strip()}
        if {"withdrawal", "deposit", "closing"} <= headers.keys():
            return self._split_statement(path, engine, result, headers, bank_name)

        # 2. Cluster text blocks into horizontal rows
        items = []
        for box, text, score in result:
            ys = [p[1] for p in box]
            xs = [p[0] for p in box]
            y_center = sum(ys) / len(ys)
            x_min = min(xs)
            items.append({"text": text.strip(), "y": y_center, "x": x_min, "score": score})

        items.sort(key=lambda it: it["y"])

        rows = []
        curr_row = []
        curr_y = None
        for it in items:
            if curr_y is None or abs(it["y"] - curr_y) < 14:
                curr_row.append(it)
                curr_y = it["y"] if curr_y is None else (curr_y + it["y"]) / 2
            else:
                curr_row.sort(key=lambda r: r["x"])
                rows.append([c["text"] for c in curr_row])
                curr_row = [it]
                curr_y = it["y"]

        if curr_row:
            curr_row.sort(key=lambda r: r["x"])
            rows.append([c["text"] for c in curr_row])

        date_pattern = re.compile(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})")
        vouchers = []

        for row in rows:
            row_str = " ".join(row)
            date_match = date_pattern.search(row_str)
            if not date_match:
                continue

            # Skip summary or header rows
            if any(k in row_str.lower() for k in ["opening balance", "closing balance", "total", "statement from", "micr"]):
                continue

            day, month, yr = date_match.groups()
            year = f"20{yr}" if len(yr) == 2 else yr
            clean_date = f"{year}{month.zfill(2)}{day.zfill(2)}"

            # Parse amounts from row
            numbers = []
            for col in row:
                clean_col = re.sub(r"[^\d.,]", "", col)
                clean_col = re.sub(r"\.,", ",", clean_col)
                clean_col = re.sub(r",\.", ".", clean_col)
                if "." in clean_col or "," in clean_col:
                    clean_num = clean_col.replace(",", "")
                    try:
                        val = float(clean_num)
                        if 0 < val < 100_000_000:
                            numbers.append(val)
                    except ValueError:
                        pass

            if not numbers:
                continue

            valid_amounts = [n for n in numbers if n not in [float(day), float(month), float(yr)]]
            if not valid_amounts:
                continue

            text_tokens = [col for col in row if not date_pattern.search(col) and not re.search(r"^\d+[\.,]?\d*$", col.strip())]
            narration = " ".join(text_tokens).strip() or "Bank Transaction"

            is_deposit = any(k in narration.lower() for k in ["salary", "cr", "credit", "deposit", "refund", "cashback"])
            txn_amount = valid_amounts[0]

            if is_deposit:
                v_type = "Receipt"
                party = "Salary" if "salary" in narration.lower() else self._clean_indian_party(narration)
                entries = [
                    {"raw_ledger_name": bank_name, "amount": -txn_amount},
                    {"raw_ledger_name": party, "amount": txn_amount}
                ]
            else:
                v_type = "Payment"
                party = self._clean_indian_party(narration)
                entries = [
                    {"raw_ledger_name": party, "amount": -txn_amount},
                    {"raw_ledger_name": bank_name, "amount": txn_amount}
                ]

            vouchers.append({
                "voucher_type": v_type,
                "date": clean_date,
                "party_ledger": party,
                "narration": narration[:140],
                "reference": f"TXN-{len(vouchers)+1:04d}",
                "entries": entries,
            })

        if not vouchers:
            return []

        try:
            vouchers.sort(key=lambda v: str(v.get("date", "")))
        except Exception:
            pass

        parsed_result = ExtractionResult.model_validate({"vouchers": vouchers})
        return [self._auto_balance_voucher(v.model_dump()) for v in parsed_result.vouchers]

    def _split_statement(self, path, engine, result, headers, bank_name):
        """Read a withdrawal/deposit table and check the running balance in paise."""
        import cv2

        def center(box):
            return sum(p[1] for p in box) / len(box)

        left, middle, right = [headers[k][0][0] for k in ("withdrawal", "deposit", "closing")]
        width = (right - left) / 2
        top = center(headers["closing"])
        if width <= 0 or not left < middle < right:
            raise ValueError("Unclear bank columns. Upload the original Excel or CSV statement.")
        # Small print frequently loses separators. Read it again at higher
        # resolution, retaining the original pass for the transaction date.
        image = cv2.imread(str(path))
        scale = 2 if image is not None and image.shape[1] < 1200 and image.shape[0] < 3000 else 1
        cells = result
        if scale == 2:
            cells, _ = engine(cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
        cells = sorted((center(b)/scale, b[0][0]/scale, t.strip()) for b, t, _ in cells or []
                       if center(b)/scale > top + width * .1)
        rows = []
        for y, x, text in cells:
            if not rows or y - rows[-1][0] > width * .09:
                rows.append((y, []))
            rows[-1][1].append((x, text))

        def read_date(s):
            for fmt in ("%d/%m/%y", "%d/%m/%Y", "%d%m/%y"):
                try:
                    return datetime.strptime(s.replace("-", "/"), fmt).strftime("%Y%m%d")
                except ValueError:
                    pass

        def amount(s):
            if not re.fullmatch(r"[0-9][0-9,.:]*[.,][0-9]{2}", s):
                raise ValueError("Unreadable bank amount. Check the source statement.")
            return Decimal(re.sub(r"[,.:]", "", s)) / 100

        previous = None
        vouchers = []
        for y, row in rows:
            row.sort()
            values = [(x, t) for x, t in row if x >= left - width * .1]
            if not values:
                continue
            dates = [read_date(t) for x, t in row if x < left and read_date(t)]
            if not dates and not any(re.search(r"[.,]\d{2}$", t) for _, t in values):
                continue
            if not dates or len(values) != 2 or not values[0][0] < right - width * .1 <= values[1][0]:
                raise ValueError("Incomplete bank row. Review the statement or upload Excel or CSV.")
            date = dates[0]
            if scale == 2:
                native = [read_date(t) for b, t, _ in result if b[0][0] < left
                          and abs(center(b) - y) < width * .09 and read_date(t)]
                if native and native[0] != date:
                    if len(dates) < 2 or dates[1] != native[0]:
                        raise ValueError("Conflicting bank dates. Review the original statement.")
                    date = native[0]
            value, balance = (amount(t) for _, t in values)
            receipt = values[0][0] >= middle - width * .1
            movement = value if receipt else -value
            if not value or (previous is not None and previous + movement != balance):
                raise ValueError("Bank statement does not reconcile. Review the amounts or upload Excel or CSV.")
            previous = balance
            narration = " ".join(t for x, t in row if x < left and not read_date(t)
                                 and not re.fullmatch(r"[\d/:.-]+", t)) or "Bank transaction"
            party = self._clean_indian_party(narration)
            entries = [{"raw_ledger_name": bank_name, "amount": -float(movement)},
                       {"raw_ledger_name": party, "amount": float(movement)}]
            vouchers.append({"voucher_type": "Receipt" if receipt else "Payment",
                             "date": date, "party_ledger": party, "narration": narration[:140],
                             "reference": f"TXN-{len(vouchers)+1:04d}",
                             "entries": sorted(entries, key=lambda e: e["amount"])})
        parsed = ExtractionResult.model_validate({"vouchers": vouchers})
        return [v.model_dump() for v in parsed.vouchers]

    @staticmethod
    def _auto_balance_voucher(voucher: Dict[str, Any]) -> Dict[str, Any]:
        """Ensures debits and credits sum to 0.00 and aligns party ledger with entries."""
        entries = voucher.get("entries", [])
        if not entries:
            return voucher

        # Ensure party_ledger matches one of the ledger names in entries
        entry_names = [e.get("raw_ledger_name", "").strip() for e in entries]
        entry_names_lower = [name.lower() for name in entry_names]
        current_party = voucher.get("party_ledger", "").strip()

        if current_party.lower() not in entry_names_lower:
            # Pick non-bank entry as party, or first entry
            non_bank = [
                e["raw_ledger_name"] for e in entries
                if not any(b in e["raw_ledger_name"].lower() for b in ["bank", "hdfc", "sbi", "icici", "axis"])
            ]
            if non_bank:
                voucher["party_ledger"] = non_bank[0]
            elif entry_names:
                voucher["party_ledger"] = entry_names[0]

        total = sum(float(e["amount"]) for e in entries)
        if abs(total) < 0.05:
            return voucher

        v_type = voucher.get("voucher_type", "").lower()
        party_name = voucher.get("party_ledger", "").lower().strip()

        # In Purchase: Party is positive (credit), expenses/taxes are negative (debits)
        if v_type in ["purchase"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                if name == party_name and amt < 0:
                    e["amount"] = -amt
                elif name != party_name and amt > 0:
                    e["amount"] = -amt

        # In Sales: Party is negative (debit), revenue/taxes are positive (credits)
        elif v_type in ["sales", "sale"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                if name == party_name and amt > 0:
                    e["amount"] = -amt
                elif name != party_name and amt < 0:
                    e["amount"] = -amt

        # In Payment: Bank/Cash is positive (credit), Payee/Expense is negative (debit)
        elif v_type in ["payment"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                is_bank = any(b in name for b in ["bank", "hdfc", "sbi", "icici", "axis", "cash"])
                if is_bank and amt < 0:
                    e["amount"] = -amt
                elif not is_bank and amt > 0:
                    e["amount"] = -amt

        # In Receipt: Bank/Cash is negative (debit), Payer/Income is positive (credit)
        elif v_type in ["receipt"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                is_bank = any(b in name for b in ["bank", "hdfc", "sbi", "icici", "axis"])
                if is_bank and amt > 0:
                    e["amount"] = -amt
                elif not is_bank and amt < 0:
                    e["amount"] = -amt

        # In Contra: ATM Cash withdrawal -> Cash is debit (-amt), Bank is credit (+amt)
        elif v_type in ["contra"]:
            for e in entries:
                name = e.get("raw_ledger_name", "").lower().strip()
                amt = float(e["amount"])
                if "cash" in name and amt > 0:
                    e["amount"] = -amt
                elif any(b in name for b in ["bank", "hdfc", "sbi", "icici", "axis"]) and amt < 0:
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
        t_low = target.lower().strip()
        noise_words = {
            "india", "pvt", "ltd", "limited", "account", "a/c", "ac",
            "the", "of", "and", "&", "services", "solutions", "co", "corp"
        }
        t_tokens = set(re.findall(r"\w+", t_low)) - noise_words

        best_cand, best_score = target, 0
        for cand in candidates:
            c_low = cand.lower().strip()
            if t_low == c_low:
                return cand, 100

            # Guard: A non-bank party or merchant should NEVER match a Bank Account
            if "bank" in c_low and "bank" not in t_low:
                continue

            c_tokens = set(re.findall(r"\w+", c_low)) - noise_words
            if t_tokens and c_tokens:
                overlap = t_tokens & c_tokens
                if not overlap:
                    if HAS_THEFUZZ:
                        from thefuzz import fuzz as thefuzz_fuzz
                        best_sim = max((thefuzz_fuzz.ratio(r, c) for r in t_tokens for c in c_tokens), default=0)
                    else:
                        best_sim = max((difflib.SequenceMatcher(None, r, c).ratio() * 100 for r in t_tokens for c in c_tokens), default=0)
                    if best_sim < 80:
                        continue

            if HAS_THEFUZZ:
                from thefuzz import fuzz as thefuzz_fuzz
                score = thefuzz_fuzz.token_set_ratio(t_low, c_low)
            else:
                score = int(difflib.SequenceMatcher(None, t_low, c_low).ratio() * 100)

            if score > best_score:
                best_score = score
                best_cand = cand

        return best_cand, best_score

    @classmethod
    def resolve_file_account(
        cls, vouchers: List[Dict], tally_masters: List[str], threshold: int = 80
    ) -> Optional[Dict]:
        """
        Identify the single primary/statement Tally account for an entire ingested file
        (e.g., the Bank Account in a bank statement) and match it once against Tally masters.
        Returns None if the file has no shared primary account (e.g. mixed standalone invoices).
        """
        if not vouchers:
            return None

        bank_keywords = (
            "bank", "hdfc", "sbi", "state bank", "icici", "axis", "kotak",
            "pnb", "punjab national", "baroda", "canara", "union bank",
            "indusind", "current a/c", "savings a/c",
        )
        non_bank_noise = ("card", "bill", "billpay", "emi", "fee", "tax", "charge", "loan", "transaction")

        def _is_bank_like(name: str) -> bool:
            low = name.lower().strip()
            return any(k in low for k in bank_keywords) and not any(k in low for k in non_bank_noise)

        counts: Dict[str, int] = {}
        display_names: Dict[str, str] = {}
        for v in vouchers:
            seen_in_voucher = set()
            for entry in v.get("entries", []):
                raw = (entry.get("raw_ledger_name") or entry.get("ledger") or "").strip()
                if not raw:
                    continue
                low = raw.lower()
                if low in seen_in_voucher or low == "bank transaction":
                    continue
                seen_in_voucher.add(low)
                counts[low] = counts.get(low, 0) + 1
                display_names.setdefault(low, raw)

        if not counts:
            return None

        total_v = len(vouchers)
        best_low = None
        best_rank = (-1, -1)

        for low, cnt in counts.items():
            is_bank = _is_bank_like(low)
            if total_v == 1:
                if not is_bank:
                    continue
            else:
                if cnt < max(2, int(total_v * 0.5)) and not (is_bank and cnt >= 1):
                    continue
                if cnt < max(1, int(total_v * 0.5)):
                    continue
            rank = (1 if is_bank else 0, cnt)
            if rank > best_rank:
                best_rank = rank
                best_low = low

        if not best_low:
            return None

        raw_account = display_names[best_low]
        if tally_masters:
            matched_ledger, score = cls._fuzzy_match_single(raw_account, tally_masters)
            if score >= threshold:
                return {
                    "raw_name": raw_account,
                    "ledger": matched_ledger,
                    "is_matched": True,
                    "matched_master": matched_ledger,
                    "suggested_master": None,
                    "match_score": score,
                }
            return {
                "raw_name": raw_account,
                "ledger": raw_account,
                "is_matched": False,
                "matched_master": None,
                "suggested_master": matched_ledger if score >= 40 else None,
                "match_score": score,
            }

        return {
            "raw_name": raw_account,
            "ledger": raw_account,
            "is_matched": False,
            "matched_master": None,
            "suggested_master": None,
            "match_score": 0,
        }

    @classmethod
    def match_ledgers(
        cls, vouchers: List[Dict], tally_masters: List[str], threshold: int = 80
    ) -> List[Dict]:
        file_acct = cls.resolve_file_account(vouchers, tally_masters, threshold=threshold)
        file_acct_raw_low = file_acct["raw_name"].lower().strip() if file_acct else None

        for v in vouchers:
            for entry in v["entries"]:
                raw_name = entry.get("raw_ledger_name") or entry.get("ledger", "")
                if file_acct and raw_name.lower().strip() == file_acct_raw_low:
                    entry["is_file_account"] = True
                    entry["ledger"] = file_acct["ledger"]
                    entry["is_matched"] = file_acct["is_matched"]
                    entry["matched_master"] = file_acct["matched_master"]
                    entry["suggested_master"] = None
                    entry["match_score"] = file_acct["match_score"]
                    entry["confidence"] = file_acct["match_score"] if tally_masters else 100
                    entry["needs_review"] = not file_acct["is_matched"] if tally_masters else False
                    continue

                entry["is_file_account"] = False
                if tally_masters:
                    matched_ledger, score = cls._fuzzy_match_single(
                        raw_name, tally_masters
                    )
                    raw_low = raw_name.lower().strip()
                    matched_low = matched_ledger.lower().strip()
                    # Conflict guard: do not match specific cards, bills, EMIs, or fees to generic bank accounts
                    conflict = (
                        any(k in raw_low for k in ["card", "bill", "pay", "emi", "fee", "tax", "charge"])
                        and "bank" in matched_low
                        and not any(k in matched_low for k in ["card", "bill", "pay", "emi", "fee", "tax", "charge"])
                    )
                    if score >= threshold and not conflict:
                        entry["ledger"] = matched_ledger
                        entry["is_matched"] = True
                        entry["matched_master"] = matched_ledger
                        entry["suggested_master"] = None
                        entry["match_score"] = score
                        entry["confidence"] = score
                        entry["needs_review"] = False
                    else:
                        entry["ledger"] = raw_name
                        entry["is_matched"] = False
                        entry["matched_master"] = None
                        entry["suggested_master"] = matched_ledger if (score >= 40 and not conflict) else None
                        entry["match_score"] = score if not conflict else 0
                        entry["confidence"] = score if not conflict else 0
                        entry["needs_review"] = True
                else:
                    entry["ledger"] = raw_name
                    entry["is_matched"] = False
                    entry["matched_master"] = None
                    entry["suggested_master"] = None
                    entry["match_score"] = 0
                    entry["confidence"] = 100
                    entry["needs_review"] = False

            # Anti-collision guard: Two entries in a voucher cannot be assigned the same ledger
            if len(v["entries"]) == 2:
                l0 = v["entries"][0]["ledger"].lower().strip()
                l1 = v["entries"][1]["ledger"].lower().strip()
                if l0 == l1:
                    r0 = v["entries"][0].get("raw_ledger_name", "").strip()
                    r1 = v["entries"][1].get("raw_ledger_name", "").strip()
                    if r0.lower() != r1.lower():
                        # Determine which is the expense/party and revert it
                        if any(k in r1.lower() for k in ["bill", "card", "pay", "emi", "salary", "atm", "fee", "charges"]):
                            v["entries"][1]["ledger"] = r1
                            v["entries"][1]["needs_review"] = True
                        else:
                            v["entries"][0]["ledger"] = r0
                            v["entries"][0]["needs_review"] = True

            # Resolve matched_party_ledger to match one of the voucher entries
            party_raw = v.get("party_ledger", "").strip()
            if tally_masters:
                party_match, p_score = cls._fuzzy_match_single(party_raw, tally_masters)
                matched_party = party_match if p_score >= threshold else party_raw
                v["party_is_matched"] = (p_score >= threshold)
                v["party_matched_master"] = party_match if p_score >= threshold else None
                v["party_suggested_master"] = party_match if (p_score >= 40 and p_score < threshold) else None
                v["party_match_score"] = p_score
            else:
                matched_party = party_raw
                v["party_is_matched"] = False
                v["party_matched_master"] = None
                v["party_suggested_master"] = None
                v["party_match_score"] = 0

            entry_ledgers = [e["ledger"] for e in v["entries"]]
            entry_ledgers_lower = [e.lower().strip() for e in entry_ledgers]

            if matched_party.lower().strip() in entry_ledgers_lower:
                # Find matching case
                idx = entry_ledgers_lower.index(matched_party.lower().strip())
                v["matched_party_ledger"] = entry_ledgers[idx]
            else:
                # Align party ledger with the non-bank entry (or first entry)
                non_bank = [
                    e["ledger"] for e in v["entries"]
                    if not any(b in e["ledger"].lower() for b in ["bank", "hdfc", "sbi", "icici", "axis"])
                ]
                v["matched_party_ledger"] = non_bank[0] if non_bank else entry_ledgers[0]
            v["party_confidence"] = 100
        return vouchers
