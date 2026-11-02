import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    SECRET_KEY = os.environ["SECRET_KEY"]
    FERNET_KEY = os.environ["FERNET_KEY"]

    DATA_DIR = BASE_DIR / "data"
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + (DATA_DIR / "visiteurs.db").as_posix()

    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # 25 Mo par requête

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(
        minutes=int(os.environ.get("SESSION_MINUTES", "30"))
    )

    REQUIRE_HTTPS = os.environ.get("REQUIRE_HTTPS", "0") == "1"
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"

    OCR_DEBUG = os.environ.get("OCR_DEBUG", "0") == "1"

    # Registre des visiteurs : Google Sheets (données) + Google Drive (photos chiffrées)
    STORE_BACKEND = os.environ.get("STORE_BACKEND", "google").lower()  # google | memory (essais)
    GOOGLE_SHEET_ID = os.environ.get("GOOGLE_SHEET_ID", "")
    GOOGLE_DRIVE_FOLDER_ID = os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")
    GOOGLE_CREDENTIALS_FILE = os.environ.get("GOOGLE_CREDENTIALS_FILE", "")
    GOOGLE_TOKEN_FILE = os.environ.get("GOOGLE_TOKEN_FILE", "") or str(DATA_DIR / "google_token.json")
    GOOGLE_STATE_FILE = os.environ.get("GOOGLE_STATE_FILE", "") or str(DATA_DIR / "google_state.json")
    SHEETS_CACHE_SECONDS = int(os.environ.get("SHEETS_CACHE_SECONDS", "10"))
    
