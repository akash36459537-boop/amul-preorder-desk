"""Settings read from the environment (and .env). Import fails without JWT_SECRET."""
import os

from dotenv import load_dotenv

load_dotenv()  # real environment variables win over values in .env

JWT_SECRET = os.getenv("JWT_SECRET", "")
if not JWT_SECRET:
    raise RuntimeError(
        "JWT_SECRET is not set. Copy .env.example to .env and set JWT_SECRET "
        "to a random string of at least 32 characters, or export it."
    )

DATABASE_URL = os.getenv("DATABASE_URL") or "sqlite:///./desk.db"
TOKEN_MINUTES = int(os.getenv("TOKEN_MINUTES") or "30")
LLM_MODE = os.getenv("LLM_MODE") or "mock"
UPLOAD_DIR = os.getenv("UPLOAD_DIR") or "uploads"
NOTIFY_LOG = os.getenv("NOTIFY_LOG") or "notifications.log"
