"""Central configuration. Every value can be overridden with an environment variable (.env supported)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parents[1]


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    def __init__(self) -> None:
        data_dir = BASE_DIR / "data"
        data_dir.mkdir(exist_ok=True)

        self.DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{data_dir / 'documents.db'}")
        self.UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads")))
        self.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

        # Limits / safety
        self.MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "50"))
        self.MAX_FILES_PER_REQUEST = int(os.getenv("MAX_FILES_PER_REQUEST", "50"))
        self.MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "2000"))
        self.MAX_STORED_TEXT_CHARS = int(os.getenv("MAX_STORED_TEXT_CHARS", "3000000"))

        # Background processing
        self.WORKERS = int(os.getenv("WORKERS", "3"))
        self.AUTO_START_WORKERS = _bool("AUTO_START_WORKERS", True)

        # OCR
        self.TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
        self.OCR_LANG = os.getenv("OCR_LANG", "eng")
        self.OCR_RENDER_ZOOM = float(os.getenv("OCR_RENDER_ZOOM", "2.0"))
        self.MIN_PAGE_TEXT_CHARS = int(os.getenv("MIN_PAGE_TEXT_CHARS", "30"))
        self.LOW_OCR_CONFIDENCE = float(os.getenv("LOW_OCR_CONFIDENCE", "60"))

        # AI extraction
        self.GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
        self.GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        # auto  = rules first, LLM only when rules are not confident
        # llm   = always LLM (rules used as fallback if the LLM is down)
        # rules = never call the LLM
        self.EXTRACTOR = os.getenv("EXTRACTOR", "auto").lower()
        self.LLM_MAX_CHARS = int(os.getenv("LLM_MAX_CHARS", "30000"))
        self.LLM_RETRIES = int(os.getenv("LLM_RETRIES", "3"))
        self.LLM_CONCURRENCY = int(os.getenv("LLM_CONCURRENCY", "4"))
        self.LOW_CONFIDENCE = float(os.getenv("LOW_CONFIDENCE", "0.6"))

        # Embeddings / semantic search
        self.EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "local").lower()  # local | gemini
        self.GEMINI_EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
        self.CHUNK_CHARS = int(os.getenv("CHUNK_CHARS", "1000"))
        self.MAX_CHUNKS_PER_DOC = int(os.getenv("MAX_CHUNKS_PER_DOC", "200"))

        # Security
        self.API_KEY = os.getenv("API_KEY", "")  # empty => auth disabled (local development)
        self.CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174").split(",") if o.strip()]
        self.RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "600"))  # 0 disables

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024


settings = Settings()
