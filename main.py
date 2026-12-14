import argparse
import asyncio
import logging
import signal
import sqlite3

import httpx

from config import Config
from database.db import open_database
from monitor.qfx_scraper import QFX, SourceError
from monitor.scheduler import deliver, monitor
from notifications.discord import Discord

LOG = logging.getLogger("qfx")


async def run(args, config):
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        scraper = QFX(client)
        discord = Discord(client, config.webhook)
        if args.verify_discord:
            if not await discord.verify():
                raise ValueError("Discord webhook verification failed.")
            LOG.info("Discord webhook verified via GET.")
            return 0
        if args.probe:
            movie = await scraper.scan(config.movie)
            print(f"Now Showing: {movie.title if movie else 'not listed'}")
            if movie:
                print(f"QFX: {movie.url}")
            return 0
        with open_database(config.database) as db:
            async with asyncio.TaskGroup() as tasks:
                polling = tasks.create_task(monitor(scraper, db, config.movie, config.interval, stop))
                delivery = tasks.create_task(deliver(db, discord, config.movie, stop))
                await stop.wait()
                polling.cancel()
                # Let an in-flight webhook response finish and be recorded.
                await delivery
    return 0


def main():
    parser = argparse.ArgumentParser(description="Monitor QFX and notify Discord.")
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--probe", action="store_true", help="Read QFX once without sending alerts")
    commands.add_argument("--verify-discord", action="store_true", help="Check webhook access without posting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    try:
        return asyncio.run(run(args, Config.load(probe=args.probe)))
    except (ValueError, SourceError, OSError, sqlite3.Error) as exc:
        LOG.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
