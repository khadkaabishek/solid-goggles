import httpx

from database.models import Movie
from monitor.availability import normalize_title

SITE = "https://www.qfxcinemas.com"
API_HOST = "website-api.qfxcinemas.com"
API = f"https://{API_HOST}/api/v3/external/"


class SourceError(Exception):
    pass


def expect(condition, detail):
    if not condition:
        raise SourceError(f"QFX response could not be interpreted ({detail})")


def number(value):
    expect(str(value).isascii() and str(value).isdecimal() and int(value) > 0,
           "invalid identifier")
    return int(value)


def records(data):
    expect(isinstance(data, dict) and data.get("status") is True and "Records" in data,
           "missing successful Records response")
    return data["Records"]


def matching(rows, target):
    for row in rows:
        title = row.get("movie_title")
        expect(isinstance(title, str) and title.strip(), "invalid movie title")
        if normalize_title(title) == target:
            yield row


class QFX:
    def __init__(self, client):
        self.client = client

    async def get(self, endpoint, **params):
        try:
            response = await self.client.get(API + endpoint, params=params)
            if response.status_code != 200:
                raise SourceError(f"QFX {endpoint} returned HTTP {response.status_code}")
            return response.json()
        except (httpx.RequestError, ValueError) as exc:
            raise SourceError(f"QFX {endpoint} request failed ({type(exc).__name__})") from None

    async def listing(self):
        endpoint = "now-showing-movies"
        page = 1
        while True:
            params = {} if page == 1 else {
                "limit": 1000, "currentPage": page, "rtk": "true",
            }
            result = records(await self.get(endpoint, **params))
            expect(isinstance(result, dict) and isinstance(result.get("data"), list),
                   "invalid movie listing")
            pagination = result.get("pagination")
            expect(isinstance(pagination, dict) and pagination.get("currentPage") == page,
                   "invalid listing pagination")
            for row in result["data"]:
                expect(isinstance(row, dict), "invalid movie record")
                yield row
            last = pagination.get("lastPage")
            expect(type(last) is int and 0 <= last <= 100, "invalid page count")
            if page >= last:
                break
            page += 1

    async def scan(self, movie_title):
        target = normalize_title(movie_title)
        rows = [row async for row in self.listing()]
        match = next(matching(rows, target), None)
        if match is None:
            return None
        movie_id, lang = movie_route(match)
        return Movie(match["movie_title"], f"{SITE}/movie-details/{movie_id}/{lang}/")


def movie_route(row):
    return number(row.get("movie_id")), number(row.get("content_lang_id"))

