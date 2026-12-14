import asyncio
import logging
from datetime import datetime, timezone

from monitor.availability import normalize_title
from monitor.qfx_scraper import SourceError

LOG = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc)


async def wait_for_stop(stop, delay):
    try:
        await asyncio.wait_for(stop.wait(), timeout=delay)
    except TimeoutError:
        pass


async def monitor(scraper, db, title, interval, stop):
    failures = 0
    key = normalize_title(title)
    while not stop.is_set():
        try:
            movie = await scraper.scan(title)
            if movie:
                db.record(key, movie, utc_now())
            LOG.info("QFX listing check complete | now_showing=%s", bool(movie))
            failures = 0
        except SourceError as exc:
            failures += 1
            LOG.warning("QFX check incomplete | %s", exc)
        delay = max(interval, min(900, interval * 2 ** min(failures, 6)))
        await wait_for_stop(stop, delay)


async def deliver(db, discord, title, stop):
    key = normalize_title(title)
    while not stop.is_set():
        now = utc_now()
        cooldown = db.cooldown(now)
        if cooldown:
            await wait_for_stop(stop, cooldown)
            continue
        rows = db.pending(now, key)
        for row in rows:
            if stop.is_set():
                return
            if not db.still_pending(row["id"]):
                continue
            now = utc_now()
            result = await discord.send(row)
            cooldown = result.delay > 0 and (result.state == "sent" or result.reason == "rate limited")
            db.update(row, result.state, utc_now(), result.delay, result.message_id, cooldown)
            if result.reason:
                LOG.warning("Discord delivery | event=%s state=%s reason=%s",
                            row["id"], result.state, result.reason)
            else:
                LOG.info("Discord delivered | event=%s kind=%s", row["id"], row["kind"])
            if result.delay:
                await wait_for_stop(stop, result.delay)
                break
        await wait_for_stop(stop, 1)
