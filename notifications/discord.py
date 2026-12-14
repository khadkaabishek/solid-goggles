import json
import math
from dataclasses import dataclass

import httpx

@dataclass(frozen=True)
class Delivery:
    state: str
    reason: str = ""
    delay: float = 0
    message_id: str | None = None


def build_embed(payload, detected):
    return {"allowed_mentions": {"parse": []}, "embeds": [{
        "title": "🎬 Now Showing on QFX", "color": 0x5865F2, "url": payload["url"],
        "description": f"[Open QFX listing]({payload['url']})",
        "fields": [{"name": "Movie", "value": payload["title"]}],
        "footer": {"text": "QFX Cinemas • Listing detected"},
        "timestamp": detected,
    }]}


def seconds(value, default):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) and result >= 0 else default


class Discord:
    def __init__(self, client, webhook):
        self.client = client
        self.webhook = webhook

    async def verify(self):
        try:
            response = await self.client.get(self.webhook)
        except httpx.RequestError:
            return False
        return response.status_code == 200

    async def send(self, row):
        retry = min(900, 15 * 2 ** min(row["attempts"], 6))
        try:
            response = await self.client.post(
                self.webhook, params={"wait": "true"},
                json=build_embed(json.loads(row["payload"]), row["detection_time"]),
            )
        except httpx.RequestError:
            return Delivery("pending", "network failure", retry)
        status = response.status_code
        if 200 <= status < 300:
            try:
                message_id = response.json().get("id")
            except (ValueError, AttributeError):
                message_id = None
            delay = 0
            if response.headers.get("X-RateLimit-Remaining") == "0":
                delay = seconds(response.headers.get("X-RateLimit-Reset-After"), 1)
            return Delivery("sent", delay=delay, message_id=message_id)
        if status == 429:
            delay = seconds(response.headers.get("Retry-After"), retry)
            try:
                delay = seconds(response.json().get("retry_after"), delay)
            except (ValueError, AttributeError):
                pass
            return Delivery("pending", "rate limited", max(1, delay))
        if status in (401, 403, 404) or status >= 500:
            return Delivery("pending", f"HTTP {status}", retry)
        return Delivery("failed", f"HTTP {status}")
