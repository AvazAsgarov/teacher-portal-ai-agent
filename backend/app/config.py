"""Settings, read from the environment and the .env file at the repository root."""

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1]
# A key set to nothing in the real environment (tests, CI) switches the paid model off, whatever
# else is set. An empty line in .env only means that the key is not written there.
_LLM_OFF = os.environ.get("LLM_API_KEY") == ""
load_dotenv(BACKEND.parent / ".env")

HOST = "127.0.0.1"  # local demo only: never exposed to the network
PORT = 8000
DB_PATH = str(BACKEND / "portal.db")

LLM_BASE_URL = os.getenv("LLM_BASE_URL") or "https://api.deepseek.com/beta"
LLM_MODEL = os.getenv("LLM_MODEL") or "deepseek-flash"
LLM_API_KEY = "" if _LLM_OFF else os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY", "")
LLM_BACKUP_URL = os.getenv("LLM_BACKUP_URL", "")
LLM_BACKUP_MODEL = os.getenv("LLM_BACKUP_MODEL", "")
LLM_BACKUP_KEY = os.getenv("LLM_BACKUP_KEY", "")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "")

# Which model answers: "live" (DeepSeek), "replay" (recorded answers) or "offline" (rules).
_MODES: dict[str, Literal["live", "replay", "offline"]] = {
    "live": "live",
    "replay": "replay",
    "offline": "offline",
}
LLM_MODE = _MODES[os.getenv("LLM_MODE") or ("live" if LLM_API_KEY else "offline")]
RECORDED_PATH = str(BACKEND / "app" / "agent" / "recorded.jsonl")
LLM_RECORD = os.getenv("LLM_RECORD") == "1"  # keep live answers for the replay mode

# US dollars for a million tokens, off-peak (DeepSeek price page, 30 December 2026).
PRICE_CACHED_INPUT = 0.003
PRICE_INPUT = 0.15
PRICE_OUTPUT = 0.60
PRICE_PEAK_FACTOR = 2
PEAK_HOURS_UTC = (1, 2, 3, 6, 7, 8, 9)  # weekdays; 05-08 and 10-14 in Baku
