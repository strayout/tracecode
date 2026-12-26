from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from typing import Any

from tracecode.models import ApprovalDecision, utc_now_iso

MAX_EVENTS_PER_RUN = 1000
MAX_SUBSCRIBER_QUEUE = 256
APPROVAL_TTL_SEC = 3600

# Atomic Redis Lua script for distributed HITL resolution (M1):
# KEYS[1] = tracecode:approval_done:{approval_id}
# KEYS[2] = tracecode:approval:{approval_id}
# KEYS[3] = tracecode:pending:{run_id} (checked only when ARGV[4] == '1')
# KEYS[4] = tracecode:approval_meta:{approval_id}
# ARGV[1] = decision JSON
# ARGV[2] = ttl seconds
# ARGV[3] = approval_id
# ARGV[4] = '1' if run_id provided else '0'
_RESOLVE_APPROVAL_LUA = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return 0
end
local ttl = tonumber(ARGV[2]) or 3600
if ARGV[4] == '1' then
    local pending_raw = redis.call('GET', KEYS[3])
    if pending_raw then
        local matched = false
        if cjson then
            local ok, obj = pcall(cjson.decode, pending_raw)
            if ok and type(obj) == 'table' and obj['approval_id'] == ARGV[3] then
                matched = true
            end
        end
        if (not matched) and (
            string.find(pending_raw, '"approval_id":"' .. ARGV[3] .. '"', 1, true)
            or string.find(pending_raw, '"approval_id": "' .. ARGV[3] .. '"', 1, true)
        ) then
            matched = true
        end
        if matched then
            redis.call('DEL', KEYS[3])
        end
    end
end
redis.call('DEL', KEYS[4])
redis.call('SET', KEYS[1], '1', 'EX', ttl)
redis.call('RPUSH', KEYS[2], ARGV[1])
redis.call('EXPIRE', KEYS[2], ttl)
return 1
"""

# Atomic Lua helper to clear pending:{run_id} only if approval_id matches (or unconditionally if ARGV[1] == '').
_CLEAR_PENDING_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
if ARGV[1] == '' then
    redis.call('DEL', KEYS[1])
    return 1
end
local matched = false
if cjson then
    local ok, obj = pcall(cjson.decode, raw)
    if ok and type(obj) == 'table' and obj['approval_id'] == ARGV[1] then
        matched = true
    end
end
if (not matched) and (
    string.find(raw, '"approval_id":"' .. ARGV[1] .. '"', 1, true)
    or string.find(raw, '"approval_id": "' .. ARGV[1] .. '"', 1, true)
) then
    matched = true
end
if matched then
    redis.call('DEL', KEYS[1])
    return 1
end
return 0
"""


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
    """Thread-safe single-process event bus & HITL channel with Last-Event-ID replay and bounded LRU/TTL eviction."""

    bus_name = "memory"

    def __init__(
        self,
        *,
        max_runs: int = 256,
        max_approvals: int = 1024,
        ttl_sec: float = 3600.0,
    ) -> None:
        self._lock = threading.Lock()
        self._max_runs = max(1, int(max_runs))
        self._max_approvals = max(1, int(max_approvals))
        self._ttl_sec = max(1.0, float(ttl_sec))
        self._events: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._run_updated_at: dict[str, float] = {}
        self._seqs: dict[str, int] = {}
        self._finished: set[str] = set()
        self._subs: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
        self._approval_events: OrderedDict[str, threading.Event] = OrderedDict()
        self._approval_decisions: dict[str, ApprovalDecision] = {}
        self._approval_done: OrderedDict[str, float] = OrderedDict()
        self._pending_by_run: dict[str, dict[str, Any]] = {}
        self._approval_meta: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._approval_updated_at: dict[str, float] = {}

    def _evict_locked(self, now: float) -> None:
        # 1. TTL eviction for finished runs without active subscribers.
        expired_runs = [
            rid
            for rid, ts in list(self._run_updated_at.items())
            if rid in self._finished and not self._subs.get(rid) and (now - ts) > self._ttl_sec
        ]
        for rid in expired_runs:
            self._drop_run_locked(rid)

        # 2. LRU eviction when run cache exceeds max_runs (prefer finished runs first).
        while len(self._events) > self._max_runs:
            victim: str | None = None
            for rid in self._events:
                if rid in self._finished and not self._subs.get(rid):
                    victim = rid
                    break
            if victim is None:
                victim = next(iter(self._events))
            self._drop_run_locked(victim)

        # 3. TTL & LRU eviction for approval state.
        expired_apps = [
            aid
            for aid, ts in list(self._approval_done.items())
            if (now - ts) > self._ttl_sec
        ]
        for aid in expired_apps:
            self._drop_approval_locked(aid)

        while len(self._approval_done) > self._max_approvals:
            aid, _ = self._approval_done.popitem(last=False)
            self._drop_approval_locked(aid)

        while len(self._approval_events) > self._max_approvals:
            aid, _ = self._approval_events.popitem(last=False)
            self._approval_decisions.pop(aid, None)
            self._approval_meta.pop(aid, None)
            self._approval_updated_at.pop(aid, None)

        while len(self._approval_meta) > self._max_approvals:
            self._approval_meta.popitem(last=False)

    def _drop_run_locked(self, run_id: str) -> None:
        self._events.pop(run_id, None)
        self._run_updated_at.pop(run_id, None)
        self._seqs.pop(run_id, None)
        self._finished.discard(run_id)
        self._pending_by_run.pop(run_id, None)
        if not self._subs.get(run_id):
            self._subs.pop(run_id, None)

    def _drop_approval_locked(self, approval_id: str) -> None:
        self._approval_done.pop(approval_id, None)
        self._approval_events.pop(approval_id, None)
        self._approval_decisions.pop(approval_id, None)
        self._approval_meta.pop(approval_id, None)
        self._approval_updated_at.pop(approval_id, None)

    def publish(self, run_id: str, event: dict[str, Any]) -> str:
        now = time.monotonic()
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
            buf = self._events.get(run_id)
            if buf is None:
                buf = []
                self._events[run_id] = buf
            else:
                self._events.move_to_end(run_id)
            buf.append(payload)
            if len(buf) > MAX_EVENTS_PER_RUN:
                self._events[run_id] = buf[-MAX_EVENTS_PER_RUN:]
            self._run_updated_at[run_id] = now
            if payload.get("type") == "stream_end":
                self._finished.add(run_id)
            self._evict_locked(now)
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
                    if not self._subs[run_id]:
                        self._subs.pop(run_id, None)

    def register_approval(
        self,
        approval_id: str,
        *,
        run_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            self._approval_events[approval_id] = threading.Event()
            self._approval_events.move_to_end(approval_id)
            self._approval_updated_at[approval_id] = now
            if metadata is not None:
                meta_copy = dict(metadata)
                meta_copy.setdefault("approval_id", approval_id)
                if run_id:
                    meta_copy.setdefault("run_id", run_id)
                    self._pending_by_run[run_id] = meta_copy
                self._approval_meta[approval_id] = meta_copy
                self._approval_meta.move_to_end(approval_id)
            self._evict_locked(now)

    def get_pending_approval(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            meta = self._pending_by_run.get(run_id)
            return dict(meta) if meta is not None else None

    def clear_pending_approval(self, run_id: str, approval_id: str | None = None) -> None:
        with self._lock:
            cur = self._pending_by_run.get(run_id)
            if cur is not None and (approval_id is None or cur.get("approval_id") == approval_id):
                self._pending_by_run.pop(run_id, None)
            if approval_id is not None:
                self._approval_meta.pop(approval_id, None)

    def wait_approval(self, approval_id: str, timeout_sec: float = 180.0) -> ApprovalDecision | None:
        with self._lock:
            ev = self._approval_events.get(approval_id)
            if ev is None:
                ev = threading.Event()
                self._approval_events[approval_id] = ev
        ev.wait(timeout=timeout_sec)
        with self._lock:
            return self._approval_decisions.pop(approval_id, None)

    def resolve_approval(
        self,
        approval_id: str,
        decision: ApprovalDecision,
        *,
        run_id: str | None = None,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            if approval_id in self._approval_done:
                return False
            self._approval_done[approval_id] = now
            self._approval_done.move_to_end(approval_id)
            self._approval_decisions[approval_id] = decision
            self._approval_updated_at[approval_id] = now
            if run_id is not None:
                cur = self._pending_by_run.get(run_id)
                if cur is not None and cur.get("approval_id") == approval_id:
                    self._pending_by_run.pop(run_id, None)
            else:
                for rid, meta in list(self._pending_by_run.items()):
                    if meta.get("approval_id") == approval_id:
                        self._pending_by_run.pop(rid, None)
            self._approval_meta.pop(approval_id, None)
            ev = self._approval_events.get(approval_id)
            if ev is None:
                ev = threading.Event()
                self._approval_events[approval_id] = ev
            ev.set()
            self._evict_locked(now)
            return True

    def close(self) -> None:
        pass


class RedisEventBus:
    """Distributed event bus & HITL channel backed by Redis 7 Streams (XADD/XRANGE/XREAD) + atomic Lua HITL."""

    bus_name = "redis"

    def __init__(self, redis_url: str, *, maxlen: int = MAX_EVENTS_PER_RUN, ttl_sec: int = 86400) -> None:
        import redis

        self.redis_url = redis_url
        self.maxlen = maxlen
        self.ttl_sec = ttl_sec
        self._client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=3.0)
        self._client.ping()
        self._resolve_lua = self._client.register_script(_RESOLVE_APPROVAL_LUA)
        self._clear_pending_lua = self._client.register_script(_CLEAR_PENDING_LUA)

    @staticmethod
    def _stream_key(run_id: str) -> str:
        return f"tracecode:events:{run_id}"

    @staticmethod
    def _approval_list_key(approval_id: str) -> str:
        return f"tracecode:approval:{approval_id}"

    @staticmethod
    def _approval_done_key(approval_id: str) -> str:
        return f"tracecode:approval_done:{approval_id}"

    @staticmethod
    def _pending_run_key(run_id: str) -> str:
        return f"tracecode:pending:{run_id}"

    @staticmethod
    def _approval_meta_key(approval_id: str) -> str:
        return f"tracecode:approval_meta:{approval_id}"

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

        if last_event_id and not replay:
            def _last_entry():
                return self._client.xrevrange(key, max="+", min="-", count=1)

            tail = await asyncio.to_thread(_last_entry)
            if tail:
                eid, fields = tail[0]
                try:
                    ev = json.loads(fields["payload"])
                    if ev.get("type") == "stream_end":
                        ev["event_id"] = str(eid)
                        yield ev
                        return
                except Exception:
                    pass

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

    def register_approval(
        self,
        approval_id: str,
        *,
        run_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if metadata is None and run_id is None:
            return
        meta_copy = dict(metadata or {})
        meta_copy.setdefault("approval_id", approval_id)
        if run_id:
            meta_copy.setdefault("run_id", run_id)
        encoded = json.dumps(meta_copy, default=str, ensure_ascii=False)
        pipe = self._client.pipeline()
        if run_id:
            pipe.set(self._pending_run_key(run_id), encoded, ex=APPROVAL_TTL_SEC)
        pipe.set(self._approval_meta_key(approval_id), encoded, ex=APPROVAL_TTL_SEC)
        pipe.execute()

    def get_pending_approval(self, run_id: str) -> dict[str, Any] | None:
        raw = self._client.get(self._pending_run_key(run_id))
        if not raw:
            return None
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def clear_pending_approval(self, run_id: str, approval_id: str | None = None) -> None:
        self._clear_pending_lua(
            keys=[self._pending_run_key(run_id)],
            args=[approval_id or ""],
        )
        if approval_id:
            self._client.delete(self._approval_meta_key(approval_id))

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

    def resolve_approval(
        self,
        approval_id: str,
        decision: ApprovalDecision,
        *,
        run_id: str | None = None,
    ) -> bool:
        pending_key = self._pending_run_key(run_id) if run_id else "tracecode:pending:__none__"
        has_run = "1" if run_id else "0"
        res = self._resolve_lua(
            keys=[
                self._approval_done_key(approval_id),
                self._approval_list_key(approval_id),
                pending_key,
                self._approval_meta_key(approval_id),
            ],
            args=[
                decision.model_dump_json(),
                str(APPROVAL_TTL_SEC),
                approval_id,
                has_run,
            ],
        )
        return bool(int(res or 0))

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
