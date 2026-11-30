"""All settings in one place, read from environment variables (or a .env file)."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini")
    claude_model: str = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    # The eval judge should not be the same model it is grading (models favour their own style).
    judge_model: str = os.getenv("JUDGE_MODEL", "claude-sonnet-5-5")
    database_url: str = os.getenv("DATABASE_URL", "postgresql://localhost/pdpl_rag")
    embed_model: str = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
    embed_dim: int = 384  # output size of bge-small; must match the vector column
    top_k: int = int(os.getenv("TOP_K", "5"))


settings = Settings()
