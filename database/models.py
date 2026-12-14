from dataclasses import dataclass


@dataclass(frozen=True)
class Movie:
    title: str
    url: str
