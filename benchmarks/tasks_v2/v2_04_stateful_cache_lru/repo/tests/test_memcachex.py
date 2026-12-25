"""Visible tests for memcachex."""

from memcachex import FakeClock, TTLLRUCache


def test_near_ttl_hit_refreshes_lru_order():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=2, default_ttl=10.0, refresh_guard_seconds=5.0, clock=clock)
    cache.put("a", 1)
    cache.put("b", 2)

    clock.advance(7.0)  # remaining TTL for "a" is 3.0s (<= 5.0s guard)
    assert cache.get("a") == 1
    assert cache.keys_lru_to_mru() == ["b", "a"]

    cache.put("c", 3)
    assert "a" in cache
    assert "b" not in cache
    assert "c" in cache


def test_resize_preserves_pinned_entries():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=4, default_ttl=60.0, clock=clock)
    cache.put("p1", "pin-1", pinned=True)
    cache.put("u1", "unpin-1")
    cache.put("u2", "unpin-2")
    cache.put("p2", "pin-2", pinned=True)

    evicted = cache.resize(2)
    assert evicted == 2
    assert set(cache.keys_lru_to_mru()) == {"p1", "p2"}
    assert cache.get("p1") == "pin-1"
    assert cache.get("p2") == "pin-2"


def test_expired_get_does_not_double_count_hit():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=4, default_ttl=10.0, clock=clock)
    cache.put("k", "v")
    assert cache.get("k") == "v"  # 1 hit

    clock.advance(10.0)  # exact expiry boundary
    assert cache.get("k") is None  # 1 miss + 1 expired, NOT a hit
    assert cache.get("missing") is None  # 1 miss

    st = cache.stats()
    assert st["hits"] == 1
    assert st["misses"] == 2
    assert st["expired"] == 1
    assert st["hits"] + st["misses"] == 3
