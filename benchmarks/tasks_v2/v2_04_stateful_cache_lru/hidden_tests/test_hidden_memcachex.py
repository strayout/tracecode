"""Hidden regression and edge-case tests for memcachex."""

import pytest

from memcachex import FakeClock, TTLLRUCache


def test_multiple_near_ttl_hits_keep_lru_fresh():
    clock = FakeClock(100.0)
    cache = TTLLRUCache(capacity=3, default_ttl=10.0, refresh_guard_seconds=8.0, clock=clock)
    cache.put("k1", 1, ttl=10.0)
    cache.put("k2", 2, ttl=20.0)
    cache.put("k3", 3, ttl=20.0)

    clock.advance(9.5)  # k1 has only 0.5s remaining
    assert cache.get("k1") == 1
    assert cache.keys_lru_to_mru() == ["k2", "k3", "k1"]

    cache.put("k4", 4, ttl=20.0)
    assert cache.keys_lru_to_mru() == ["k3", "k1", "k4"]
    assert cache.get("k2") is None


def test_resize_below_pinned_count_keeps_all_live_pinned():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=5, default_ttl=100.0, clock=clock)
    cache.put("p1", 1, pinned=True)
    cache.put("u1", 2)
    cache.put("p2", 3, pinned=True)
    cache.put("u2", 4)
    cache.put("p3", 5, pinned=True)

    evicted = cache.resize(1)
    assert evicted == 2
    assert cache.keys_lru_to_mru() == ["p1", "p2", "p3"]
    assert cache.stats()["pinned"] == 3
    assert cache.stats()["size"] == 3


def test_resize_zero_and_negative_capacity():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=3, default_ttl=50.0, clock=clock)
    cache.put("p", "keep", pinned=True)
    cache.put("u", "drop")
    assert cache.resize(0) == 1
    assert cache.keys_lru_to_mru() == ["p"]

    with pytest.raises(ValueError):
        cache.resize(-1)


def test_resize_purges_expired_pinned_entries_without_counting_eviction():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=3, default_ttl=10.0, clock=clock)
    cache.put("p_exp", 1, ttl=5.0, pinned=True)
    cache.put("u_live", 2, ttl=50.0)
    cache.put("p_live", 3, ttl=50.0, pinned=True)

    clock.advance(6.0)
    evicted = cache.resize(2)
    assert evicted == 0
    assert set(cache.keys_lru_to_mru()) == {"u_live", "p_live"}
    assert cache.stats()["expired"] == 1
    assert cache.stats()["evictions"] == 0
    assert cache.stats()["hits"] == 0
    assert cache.stats()["misses"] == 0


def test_unpin_allows_eviction_on_next_resize_or_put():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=2, default_ttl=50.0, clock=clock)
    cache.put("a", 1, pinned=True)
    cache.put("b", 2)
    assert cache.unpin("a") is True
    assert cache.unpin("missing") is False

    cache.put("c", 3)
    assert "a" not in cache
    assert set(cache.keys_lru_to_mru()) == {"b", "c"}


def test_stats_invariants_across_mixed_operations():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=3, default_ttl=10.0, refresh_guard_seconds=4.0, clock=clock)
    cache.put("x", 10, ttl=10.0)
    cache.put("y", 20, ttl=3.0)
    cache.put("z", 30, ttl=20.0)

    assert cache.get("x") == 10       # hit
    clock.advance(3.0)
    assert cache.get("y") is None     # expired -> miss + expired
    assert cache.get("y") is None     # absent -> miss
    clock.advance(4.0)                # x has 3.0s left (near boundary)
    assert cache.get("x") == 10       # hit
    assert cache.purge_expired() == 0
    clock.advance(3.0)                # x expires now (t=10.0)
    assert cache.purge_expired() == 1 # expired++ (no hit/miss change)
    assert cache.get("z") == 30       # hit

    st = cache.stats()
    assert st["hits"] == 3
    assert st["misses"] == 2
    assert st["expired"] == 2
    assert st["hits"] + st["misses"] == 5
    assert st["hit_rate"] == 0.6


def test_put_updates_pin_state_explicitly():
    clock = FakeClock(0.0)
    cache = TTLLRUCache(capacity=2, default_ttl=50.0, clock=clock)
    cache.put("a", 1, pinned=True)
    cache.put("a", 2)  # pinned=None preserves existing pin
    assert cache.stats()["pinned"] == 1
    cache.put("a", 3, pinned=False)
    assert cache.stats()["pinned"] == 0
    cache.put("b", 4)
    cache.put("c", 5)
    assert "a" not in cache
