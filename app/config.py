from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str
    app_password: str
    cookie_secure: bool


def get_settings() -> Settings:
    database_url = (
        os.getenv("DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or os.getenv("POSTGRES_PRISMA_URL")
        or ""
    ).strip()
    app_password = os.getenv("APP_PASSWORD", "").strip()
    cookie_secure = bool(os.getenv("VERCEL")) or os.getenv("COOKIE_SECURE", "").lower() == "true"
    return Settings(
        database_url=database_url,
        app_password=app_password,
        cookie_secure=cookie_secure,
    )
