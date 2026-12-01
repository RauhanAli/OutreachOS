"""Fixed-window rate limiting backed by Redis. Fails open (logs) if Redis is unavailable,
so an outage of the cache does not take authentication down."""

import time

import redis

from app.core.config import settings
from app.core.errors import RateLimited
from app.core.logging import log

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)
    return _client


def check_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    bucket = int(time.time() // window_seconds)
    rkey = f"rl:{key}:{bucket}"
    try:
        pipe = get_redis().pipeline()
        pipe.incr(rkey)
        pipe.expire(rkey, window_seconds + 1)
        count, _ = pipe.execute()
    except redis.RedisError as exc:
        log.warning("rate_limit_unavailable", error=str(exc))
        return
    if int(count) > limit:
        raise RateLimited("Too many requests, please slow down.", details={"retry_after": window_seconds})
