"""Optional local speech-to-text using faster-whisper (default: `base`, ~140 MB).

Audio stays 100% on this machine. Uses `ffmpeg` (when installed) to normalize
browser MediaRecorder audio (webm/opus, mp4, ogg, wav) to 16 kHz mono WAV.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, Optional

DEFAULT_MODEL = os.environ.get("TALLYBRIDGE_WHISPER_MODEL", "base").strip() or "base"
DEFAULT_LANG = os.environ.get("TALLYBRIDGE_WHISPER_LANG", "en").strip() or None
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB (~10 min compressed audio)

ACCOUNTING_PROMPT = (
    "Indian accounting voucher entry for TallyPrime. "
    "Common terms: Tally, HDFC Bank, ICICI Bank, SBI, Axis Bank, Kotak, PNB, UPI, Cash, "
    "GST, IGST, CGST, SGST, TDS, 194C, 194J, 194I, 194H, GSTIN, invoice, bill, "
    "rent, kiraya, salary, electricity, bijli, fuel, petrol, diesel, Swiggy, Zomato, "
    "payment, receipt, contra, purchase, sales, journal, voucher, debit, credit, "
    "rupees, Rs, lakh, lakhs, crore, hazaar, thousand, yesterday, today, percent."
)

_MODEL_LOCK = threading.Lock()
_MODEL: Any = None
_MODEL_NAME: Optional[str] = None
_LOAD_ERROR: Optional[str] = None


def is_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def status() -> Dict[str, Any]:
    return {
        "available": is_available(),
        "backend": "faster-whisper",
        "model": DEFAULT_MODEL,
        "loaded": _MODEL is not None and _MODEL_NAME == DEFAULT_MODEL,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "error": _LOAD_ERROR,
    }


def _get_model() -> Any:
    global _MODEL, _MODEL_NAME, _LOAD_ERROR
    if _MODEL is not None and _MODEL_NAME == DEFAULT_MODEL:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None and _MODEL_NAME == DEFAULT_MODEL:
            return _MODEL
        try:
            from faster_whisper import WhisperModel
            _MODEL = WhisperModel(DEFAULT_MODEL, device="cpu", compute_type="int8")
            _MODEL_NAME = DEFAULT_MODEL
            _LOAD_ERROR = None
            return _MODEL
        except Exception as exc:
            _LOAD_ERROR = str(exc)
            raise


def warmup() -> Dict[str, Any]:
    """Download/load the configured model once ahead of the first request."""
    t0 = time.perf_counter()
    _get_model()
    return {
        "ok": True,
        "model": DEFAULT_MODEL,
        "load_ms": int((time.perf_counter() - t0) * 1000),
    }


def _mime_to_suffix(mime_type: str) -> str:
    mt = (mime_type or "").lower().split(";")[0].strip()
    if "mp4" in mt or "m4a" in mt or "aac" in mt:
        return ".m4a"
    if "ogg" in mt or "opus" in mt:
        return ".ogg"
    if "wav" in mt:
        return ".wav"
    if "mpeg" in mt or "mp3" in mt:
        return ".mp3"
    return ".webm"


def _to_wav_16k(src_path: str, wav_path: str) -> Optional[bool]:
    """Convert audio to 16 kHz mono PCM16 WAV using ffmpeg.

    Returns True on success, False if ffmpeg failed to decode, or None if
    ffmpeg is not installed.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel", "error",
            "-i", src_path,
            "-ac", "1",
            "-ar", "16000",
            "-c:a", "pcm_s16le",
            wav_path,
        ],
        capture_output=True,
        timeout=30,
    )
    return proc.returncode == 0 and os.path.exists(wav_path) and os.path.getsize(wav_path) > 44


def _load_wav_float32(wav_path: str) -> Any:
    """Read a 16 kHz mono PCM16 WAV into a normalized float32 numpy array.

    Bypasses faster-whisper's PyAV decoder (which breaks on PyAV >= 19 where
    `av.open(..., metadata_errors=...)` was removed).
    """
    import wave
    import numpy as np

    with wave.open(wav_path, "rb") as wf:
        if wf.getnchannels() != 1 or wf.getframerate() != 16000 or wf.getsampwidth() != 2:
            raise ValueError("WAV must be 16 kHz mono 16-bit PCM.")
        raw = wf.readframes(wf.getnframes())
    if not raw:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _decode_to_audio_input(src_path: str, suffix: str) -> tuple[Any, Optional[str]]:
    """Return (model_input, temp_wav_path_or_none)."""
    wav_path = src_path + ".16k.wav"
    conv = _to_wav_16k(src_path, wav_path)
    if conv is True:
        try:
            return _load_wav_float32(wav_path), wav_path
        except Exception:
            if os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass
            raise ValueError("Could not read decoded audio recording.")
    if conv is False:
        if os.path.exists(wav_path):
            try:
                os.remove(wav_path)
            except OSError:
                pass
        raise ValueError("Could not decode audio recording — try speaking again.")
    if suffix == ".wav":
        try:
            return _load_wav_float32(src_path), None
        except Exception:
            pass
    return src_path, None


def transcribe_audio(audio_bytes: bytes, mime_type: str = "audio/webm") -> Dict[str, Any]:
    """Transcribe raw audio bytes locally and normalize spaced grouped amounts."""
    if not audio_bytes:
        raise ValueError("Empty audio recording.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio recording is too large (max 10 MB).")
    if not is_available():
        raise RuntimeError("faster-whisper is not installed on this server.")

    t0 = time.perf_counter()
    model = _get_model()

    suffix = _mime_to_suffix(mime_type)
    src_path = None
    wav_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(audio_bytes)
            src_path = tmp.name

        target, wav_path = _decode_to_audio_input(src_path, suffix)

        segments, info = model.transcribe(
            target,
            language=DEFAULT_LANG,
            beam_size=5,
            best_of=5,
            temperature=0.0,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            condition_on_previous_text=False,
            initial_prompt=ACCOUNTING_PROMPT,
        )
        raw_text = " ".join((seg.text or "").strip() for seg in segments).strip()

        try:
            from ai_native import _normalize_spaced_numbers
            text = _normalize_spaced_numbers(raw_text)
        except Exception:
            text = raw_text

        return {
            "success": True,
            "transcript": text,
            "raw_transcript": raw_text,
            "language": getattr(info, "language", DEFAULT_LANG or ""),
            "duration_s": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "model": DEFAULT_MODEL,
            "backend": "faster-whisper",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }
    finally:
        for p in (src_path, wav_path):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
