import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from database.db import open_database
from database.models import Movie
from monitor.availability import normalize_title
from monitor.qfx_scraper import QFX, SourceError
from monitor.scheduler import monitor
from notifications.discord import Discord, build_embed

WHEN = datetime(2090, 12, 13, tzinfo=timezone.utc)
KEY = "avengers doomsday"
MOVIE = Movie("Avengers: Doomsday", "https://www.qfxcinemas.com/upcoming")


def listing(*rows):
    return {"status": True, "Records": {"data": list(rows), "pagination": {
        "currentPage": 1, "lastPage": 1,
    }}}


def test_title_detection_and_listing_route():
    def request(req):
        assert req.url.path.endswith("now-showing-movies")
        return httpx.Response(200, json=listing(
            {"movie_title": "Avengers: Doomsday - Trailer", "movie_id": 1, "content_lang_id": 1},
            {"movie_title": "Avengers： Doomsday", "movie_id": 11, "content_lang_id": 1},
        ))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
            return await QFX(client).scan("AVENGERS  DOOMSDAY")

    result = asyncio.run(run())
    assert normalize_title(result.title) == KEY
    assert result.url.endswith("/movie-details/11/1/")


def test_absent_movie_has_no_coming_soon_fallback():
    requests = []

    def request(req):
        requests.append(req.url.path)
        return httpx.Response(200, json=listing({"movie_title": "Avengers: Endgame"}))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
            return await QFX(client).scan(MOVIE.title)

    assert asyncio.run(run()) is None
    assert requests == ["/api/v3/external/now-showing-movies"]


def test_database_single_writer(tmp_path):
    path = tmp_path / "state.sqlite3"
    with open_database(path):
        with pytest.raises(ValueError, match="Another monitor"):
            with open_database(path):
                pytest.fail("lock was not enforced")


def test_embed_and_webhook_delivery(tmp_path):
    with open_database(tmp_path / "state.sqlite3") as db:
        db.record(KEY, MOVIE, WHEN)
        row, = db.pending(WHEN, KEY)
        payload = build_embed(json.loads(row["payload"]), WHEN.isoformat())
        embed = payload["embeds"][0]
        assert embed["title"] == "🎬 Now Showing on QFX"
        assert embed["url"] == MOVIE.url
        assert MOVIE.url in embed["description"]
        assert embed["fields"] == [{"name": "Movie", "value": MOVIE.title}]
        responses = iter([
            httpx.ReadTimeout("secret must never be logged"),
            httpx.Response(429, json={"retry_after": 2.5}),
            httpx.Response(503),
            httpx.Response(200, json={"id": "123"}, headers={
                "X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "1.25",
            }),
        ])

        def request(req):
            assert req.url.params["wait"] == "true"
            assert req.method == "POST"
            assert json.loads(req.content) == payload
            response = next(responses)
            if isinstance(response, Exception):
                raise response
            return response

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
                discord = Discord(client, "https://discord.com/api/webhooks/123/mock")
                return [await discord.send(row) for _ in range(4)]

        network, limited, server, sent = asyncio.run(run())
        assert network.reason == "network failure"
        assert limited.state == "pending" and limited.delay == 2.5
        assert server.reason == "HTTP 503"
        assert sent.state == "sent" and sent.message_id == "123" and sent.delay == 1.25


def test_monitor_recovers_after_network_failure(tmp_path, monkeypatch):
    delays = []

    async def skip(stop, delay):
        delays.append(delay)
        if len(delays) == 2:
            stop.set()

    class FlakyQFX:
        async def scan(self, title):
            if not delays:
                raise SourceError("network unavailable")
            return MOVIE

    monkeypatch.setattr("monitor.scheduler.wait_for_stop", skip)
    with open_database(tmp_path / "state.sqlite3") as db:
        asyncio.run(monitor(FlakyQFX(), db, MOVIE.title, 60, asyncio.Event()))
        assert db.connection.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1
    assert delays == [120, 60]


def test_movie_catalog_rejects_transport_error_and_unexpected_shape():
    def failed(req):
        raise httpx.ConnectError("offline", request=req)

    async def run(request):
        async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
            await QFX(client).scan(MOVIE.title)

    with pytest.raises(SourceError, match="ConnectError"):
        asyncio.run(run(failed))
    with pytest.raises(SourceError, match="pagination"):
        asyncio.run(run(lambda _: httpx.Response(200, json={"status": True, "Records": {"data": []}})))


def test_discord_cooldown_survives_restart(tmp_path):
    from datetime import timedelta

    path = tmp_path / "state.sqlite3"
    with open_database(path) as db:
        db.record(KEY, MOVIE, WHEN)
        row = db.pending(WHEN, KEY)[0]
        db.update(row, "pending", WHEN, delay=10, cooldown=True)
    with open_database(path) as db:
        later = WHEN + timedelta(seconds=3)
        assert db.cooldown(later) == 7
        assert db.cooldown(later + timedelta(seconds=7)) == 0



def test_now_showing_alert_once_after_existing_listing(tmp_path):
    path = tmp_path / "state.sqlite3"
    with open_database(path) as db:
        db.enqueue(KEY, "", "listed", 0, {}, WHEN.isoformat())
        db.enqueue(KEY, "42", "available", 0, {}, WHEN.isoformat())
        db.connection.commit()
        assert db.pending(WHEN, KEY) == []
        db.record(KEY, MOVIE, WHEN)
        db.record(KEY, MOVIE, WHEN)
        row, = db.pending(WHEN, KEY)
        assert row["kind"] == "now_showing"
        db.update(row, "sent", WHEN)
    with open_database(path) as db:
        db.record(KEY, MOVIE, WHEN)
        assert db.pending(WHEN, KEY) == []
        assert db.connection.execute(
            "SELECT COUNT(*) FROM notifications WHERE kind='now_showing'"
        ).fetchone()[0] == 1
