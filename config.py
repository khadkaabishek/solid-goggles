import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

WEBHOOK = re.compile(r"https://discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+")


@dataclass(frozen=True)
class Config:
    interval: int
    movie: str
    database: Path
    webhook: str = field(repr=False)

    @classmethod
    def load(cls, probe: bool = False):
        load_dotenv(Path(__file__).with_name(".env"))
        webhook = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
        if not probe and not WEBHOOK.fullmatch(webhook):
            raise ValueError("Set DISCORD_WEBHOOK_URL to a Discord incoming webhook URL.")
        movie = os.getenv("TARGET_MOVIE", "Avengers: Doomsday").strip()
        if not any(c.isalnum() for c in movie):
            raise ValueError("TARGET_MOVIE must contain a movie title.")
        try:
            interval = int(os.getenv("CHECK_INTERVAL", "30"))
        except ValueError:
            interval = 0
        if interval < 30:
            raise ValueError("CHECK_INTERVAL must be an integer of at least 30 seconds.")
        return cls(interval, movie, Path(os.getenv("DATABASE_PATH", "data/qfx.sqlite3")), webhook)
