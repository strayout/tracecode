from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

from tracecode.models import ApprovalDecision, utc_now_iso

MAX_EVENTS_PER_RUN = 1000
MAX_SUBSCRIBER_QUEUE = 256


def _enqueue_bounded(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
    try:
        q.put_nowait(payload)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


class InMemoryEventBus:
    """Thread-safe single-process event bus & HITL channel with Last-Event-ID replay."""

    bus_name = "memory"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._seqs: dict[str, int] = {}
        self._finished: set[str] = set()
        self._subs: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
        self._approval_events: dict[str, threading.Event] = {}
        self._approval_decisions: dict[str, ApprovalDecision] = {}
        self._approval_done: set[str] = set()

    def publish(self, run_id: str, event: dict[str, Any]) -> str:
        with self._lock:
            seq = self._seqs.get(run_id, 0) + 1
            self._seqs[run_id] = seq
            eid = str(seq)
            payload = {
                "event_id": eid,
                "seq": seq,
                "run_id": run_id,
                "ts": event.get("ts") or utc_now_iso(),
                **event,
            }
            buf = self._events.setdefault(run_id, [])
            buf.append(payload)
            if len(buf) > MAX_EVENTS_PER_RUN:
                self._events[run_id] = buf[-MAX_EVENTS_PER_RUN:]
            if payload.get("type") == "stream_end":
                self._finished.add(run_id)
            subs = list(self._subs.get(run_id, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(_enqueue_bounded, q, payload)
            except RuntimeError:
                pass
        return eid

    async def subscribe(
        self,
        run_id: str,
        loop: asyncio.AbstractEventLoop,
        *,
        last_event_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        after_seq = 0
        if last_event_id:
            try:
                after_seq = int(str(last_event_id).split("-")[0])
            except ValueError:
                after_seq = 0
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=MAX_SUBSCRIBER_QUEUE)
        with self._lock:
            replay = [e for e in self._events.get(run_id, []) if int(e.get("seq", 0)) > after_seq]
            last_seen = replay[-1]["seq"] if replay else after_seq
            already_done = run_id in self._finished
            if not already_done:
                self._subs.setdefault(run_id, []).append((loop, q))
        try:
            for ev in replay:
                yield ev
                if ev.get("type") == "stream_end":
                    return
            if already_done:
                return
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield {"type": "heartbeat", "ts": utc_now_iso()}
                    continue
                if int(ev.get("seq", 0)) <= last_seen:
                    continue
                last_seen = int(ev.get("seq", 0))
                yield ev
                if ev.get("type") == "stream_end":
                    return
        finally:
            with self._lock:
                cur = self._subs.get(run_id)
                if cur:
                    self._subs[run_id] = [(lp, qq) for lp, qq in cur if qq is not q]

    def register_approval(self, approval_id: str) -> None:
        with self._lock:
            self._approval_events[approval_id] = threading.Event()

    def wait_approval(self, approval_id: str, timeout_sec: float = 180.0) -> ApprovalDecision | None:
        with self._lock:
            ev = self._approval_events.setdefault(approval_id, threading.Event())
        ev.wait(timeout=timeout_sec)
        with self._lock:
            return self._approval_decisions.pop(approval_id, None)

    def resolve_approval(self, approval_id: str, decision: ApprovalDecision) -> bool:
        with self._lock:
            if approval_id in self._approval_done:
                return False
            self._approval_done.add(approval_id)
            self._approval_decisions[approval_id] = decision
            ev = self._approval_events.setdefault(approval_id, threading.Event())
            ev.set()
            return True

    def close(self) -> None:
        pass


class RedisEventBus:
    """Distributed event bus & HITL channel backed by Redis 7 Streams (XADD/XRANGE/XREAD)."""

    bus_name = "redis"

    def __init__(self, redis_url: str, *, maxlen: int = MAX_EVENTS_PER_RUN, ttl_sec: int = 86400) -> None:
        import redis

        self.redis_url = redis_url
        self.maxlen = maxlen
        self.ttl_sec = ttl_sec
        self._client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=3.0)
        self._client.ping()

    @staticmethod
    def _stream_key(run_id: str) -> str:
        return f"tracecode:events:{run_id}"

    @staticmethod
    def _approval_list_key(approval_id: str) -> str:
        return f"tracecode:approval:{approval_id}"

    @staticmethod
    def _approval_done_key(approval_id: str) -> str:
        return f"tracecode:approval_done:{approval_id}"

    def publish(self, run_id: str, event: dict[str, Any]) -> str:
        key = self._stream_key(run_id)
        payload = {"run_id": run_id, "ts": event.get("ts") or utc_now_iso(), **event}
        stream_id = self._client.xadd(
            key,
            {"payload": json.dumps(payload, default=str, ensure_ascii=False)},
            maxlen=self.maxlen,
            approximate=True,
        )
        self._client.expire(key, self.ttl_sec)
        return str(stream_id)

    def read_events_since(self, run_id: str, last_event_id: str | None = None) -> list[dict[str, Any]]:
        key = self._stream_key(run_id)
        start = f"({last_event_id}" if last_event_id else "-"
        entries = self._client.xrange(key, min=start, max="+")
        out: list[dict[str, Any]] = []
        for eid, fields in entries:
            try:
                ev = json.loads(fields["payload"])
            except Exception:
                continue
            ev["event_id"] = str(eid)
            out.append(ev)
        return out

    async def subscribe(
        self,
        run_id: str,
        _loop: asyncio.AbstractEventLoop,
        *,
        last_event_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        key = self._stream_key(run_id)
        cursor = last_event_id or "0-0"

        # Phase 1: replay any missed events strictly after Last-Event-ID.
        replay = await asyncio.to_thread(self.read_events_since, run_id, last_event_id)
        for ev in replay:
            cursor = ev["event_id"]
            yield ev
            if ev.get("type") == "stream_end":
                return

        # Phase 2: live tail via blocking XREAD with heartbeat on timeout.
        def _xread_once(after_id: str):
            try:
                return self._client.xread({key: after_id}, count=64, block=5000)
            except Exception as exc:
                if "timeout" in type(exc).__name__.lower() or "timeout" in str(exc).lower():
                    return []
                raise

        idle_cycles = 0
        while True:
            res = await asyncio.to_thread(_xread_once, cursor)
            if not res:
                idle_cycles += 1
                if idle_cycles >= 3:
                    idle_cycles = 0
                    yield {"type": "heartbeat", "ts": utc_now_iso()}
                continue
            idle_cycles = 0
            for _stream_name, entries in res:
                for eid, fields in entries:
                    cursor = str(eid)
                    try:
                        ev = json.loads(fields["payload"])
                    except Exception:
                        continue
                    ev["event_id"] = cursor
                    yield ev
                    if ev.get("type") == "stream_end":
                        return

    def register_approval(self, approval_id: str) -> None:
        # Stateless across workers in Redis mode.
        pass

    def wait_approval(self, approval_id: str, timeout_sec: float = 180.0) -> ApprovalDecision | None:
        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        key = self._approval_list_key(approval_id)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            wait_s = max(1, min(2, int(remaining) or 1))
            try:
                res = self._client.blpop(key, timeout=wait_s)
            except Exception as exc:
                # WSL2 / redis-py short socket read timeouts must not abort a live HITL wait.
                if "timeout" in type(exc).__name__.lower() or "timeout" in str(exc).lower():
                    continue
                raise
            if not res:
                continue
            _k, raw = res
            try:
                return ApprovalDecision.model_validate_json(raw)
            except Exception:
                return None

    def resolve_approval(self, approval_id: str, decision: ApprovalDecision) -> bool:
        acquired = self._client.set(self._approval_done_key(approval_id), "1", nx=True, ex=3600)
        if not acquired:
            return False
        key = self._approval_list_key(approval_id)
        self._client.rpush(key, decision.model_dump_json())
        self._client.expire(key, 3600)
        return True

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


def create_event_bus(settings) -> InMemoryEventBus | RedisEventBus:
    want = settings.event_bus
    redis_url = settings.redis_url.strip()
    if want == "redis" or (want == "auto" and redis_url):
        if not redis_url:
            raise ValueError("TRACECODE_REDIS_URL is required when event_bus='redis'.")
        try:
            return RedisEventBus(redis_url)
        except Exception:
            if want == "redis":
                raise
    return InMemoryEventBus()
