"""Settings, read from the environment and the .env file at the repository root."""

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND.parent / ".env")

HOST = "127.0.0.1"  # local demo only: never exposed to the network
PORT = 8000
DB_PATH = str(BACKEND / "portal.db")

LLM_BASE_URL = os.getenv("LLM_BASE_URL") or "https://api.deepseek.com/beta"
LLM_MODEL = os.getenv("LLM_MODEL") or "deepseek-flash"
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BACKUP_URL = os.getenv("LLM_BACKUP_URL", "")
LLM_BACKUP_MODEL = os.getenv("LLM_BACKUP_MODEL", "")
LLM_BACKUP_KEY = os.getenv("LLM_BACKUP_KEY", "")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "")
