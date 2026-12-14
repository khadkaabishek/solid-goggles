# QFX Avengers: Doomsday listing monitor

This Python worker sends one Discord alert when it first detects **Avengers: Doomsday** in QFX Cinemas' **Now Showing** catalog. The alert includes the movie title, the detection time, and a link to the official listing.

## How it works

- HTTPX checks QFX's public Now Showing catalog. Title matching ignores case and punctuation.
- SQLite saves the first sighting and queues the alert in a single transaction. A process lock protects the database from a second worker.
- A delivery worker posts the alert to Discord and handles retries and rate limits. The default delay between catalog scans is 30 seconds.

## Install on macOS

Install Python 3.11 or later from your preferred installer. Open Terminal in this project and run:

```sh
cd "$HOME/Desktop/xperiments/DOOMSDAY_NOTIFICATION"
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
chmod 600 .env
```

The browser installation is local to the project. Keep the virtual environment active for the commands below.

## Connect Discord

In Discord, open the destination server's **Server Settings → Integrations → Webhooks**. Select **New Webhook**, choose the channel, then copy the webhook URL. You need permission to manage webhooks in that server.

Open `.env` and paste the URL on the `DISCORD_WEBHOOK_URL` line:

```sh
nano .env
```

```dotenv
DISCORD_WEBHOOK_URL=
CHECK_INTERVAL=30
TARGET_MOVIE=Avengers: Doomsday
DATABASE_PATH=data/qfx.sqlite3
```

Keep `.env` private. It is ignored by Git. Environment variables set in the shell take precedence. `CHECK_INTERVAL` accepts whole seconds with a 30-second minimum. Use a longer interval to reduce traffic during long periods without shows. Restart the monitor after editing `.env`. Use a stable `DATABASE_PATH` to retain state across restarts.

## Run

Check the live catalog without a webhook or SQLite writes:

```sh
python main.py --probe
```

Verify access to the configured Discord webhook without posting a message:

```sh
python main.py --verify-discord
```

Start the continuous monitor:

```sh
python main.py
```

Keep the process running and the Mac awake. Press **Ctrl+C** to stop. Start it again with the same command and database path to resume. On the first successful scan, a movie already in Now Showing is eligible for its listing alert. Discord post retries use the same durable outbox record. In the exceptional case where Discord accepts a post but its response is lost before SQLite records success, Discord can receive a duplicate because incoming webhooks lack an idempotency key.

## Run on another local server

The Python worker makes outbound HTTPS requests to QFX and Discord. It runs without a listening port, so it can share a machine with an existing localhost server.

1. Copy the project source, including `.env.example`, to the server. Create a fresh virtual environment and install the dependencies there using the commands above. Put your webhook in a private `.env` on the server.
2. From the project directory on the server, run `python main.py --verify-discord` and `python main.py --probe`. These commands send zero Discord messages.
3. If you are moving from the Mac LaunchAgent, stop it and disable login startup before starting the server copy. Run these commands on the Mac:

   ```sh
   launchctl disable "gui/$(id -u)/local.qfx.ticket-monitor"
   launchctl bootout "gui/$(id -u)/local.qfx.ticket-monitor"
   ```

4. After the Mac process stops, copy `data/qfx.sqlite3` to the configured `DATABASE_PATH` on the server before its first run. This preserves the sent-alert history. A fresh database treats the first Now Showing sighting as a new event. Start the worker on the server:

   ```sh
   python main.py
   ```

The Mac LaunchAgent already runs the worker locally when installed. If your localhost server is on that same Mac, leave the LaunchAgent in charge. For a different machine, run the worker under that machine’s service manager if it needs to survive logout. The SQLite lock protects one database on one machine. Make the handoff before starting the worker on a second machine.

## Run tests

```sh
python -m pytest -q
python -m pip check
```

The tests exercise title matching, catalog requests, notification persistence, duplicate prevention, and webhook payloads and retries. They use fixtures and mock transports and send zero messages.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Webhook configuration error | Confirm the copied HTTPS URL is complete and stored in `.env`. Use `python main.py --verify-discord` to check access. If you replace the URL, restart with the same database. |
| No movie listing | Run `python main.py --probe` and check the spelling of `TARGET_MOVIE`. |
| QFX network or schema warning | Check connectivity and whether QFX's public website opens normally. The monitor logs the failed catalog request and retries with backoff. |
| DB in use | Stop the other monitor using that database. The lock is released automatically when its process exits. |
| Discord 429 or temporary 5xx | The app retains pending alerts and retries according to the Discord rate-limit response or exponential backoff. |
| No updates while laptop sleeps | Run the process on an awake machine with internet access. |

The monitor depends on QFX continuing to expose its public catalogs. Use the service subject to QFX's site terms and access restrictions.
