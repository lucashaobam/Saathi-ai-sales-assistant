"""Settings, read from environment variables or a .env file."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:  # optional dependency
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass

GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

LLM_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("LLM_API_KEY") or ""
LLM_BASE_URL = os.getenv("LLM_BASE_URL", GEMINI_OPENAI_URL)
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.6-flash")
# Tried in order when the main model is overloaded (503/429) or not found.
LLM_FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "LLM_FALLBACK_MODELS", "gemini-3.8-flash,gemini-3.5-flash-lite").split(",") if m.strip()]
# low keeps voice latency down; set to "" to omit the parameter entirely
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "low")
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "40"))

_OFFICIAL = ROOT / "data" / "Marico_Synthetic_Data_Final.xlsx"
_SYNTHETIC = ROOT / "data" / "marico_synthetic_workbook.xlsx"
_env_file = os.getenv("SAATHI_DATA_FILE")
DATA_FILE = Path(_env_file) if _env_file else (_OFFICIAL if _OFFICIAL.exists() else _SYNTHETIC)
if not DATA_FILE.is_absolute():
    DATA_FILE = ROOT / DATA_FILE
# Count "days since last order" from: "data" (the workbook's own snapshot date, default),
# "today", or a fixed date such as 2026-12-02.
AS_OF = os.getenv("SAATHI_AS_OF", "data")
TIMEZONE = os.getenv("SAATHI_TIMEZONE", "Asia/Kolkata")
HOST = os.getenv("SAATHI_HOST", "127.0.0.1")
PORT = int(os.getenv("SAATHI_PORT", "8000"))
