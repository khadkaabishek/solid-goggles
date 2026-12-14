import re
import unicodedata


def normalize_title(title: str) -> str:
    title = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(re.findall(r"[^\W_]+", title))
