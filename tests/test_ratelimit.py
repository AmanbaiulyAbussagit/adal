"""RateLimit must forget visitors once their hits expire (FIX-8)."""
from adal import app as app_module
from adal.app import RateLimit


def test_idle_ips_are_removed_after_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    limit = RateLimit(per_minute=5)

    for i in range(1000):
        assert limit.allow(f"10.0.{i // 256}.{i % 256}")
    assert len(limit._hits) == 1000

    now[0] += RateLimit.WINDOW + 1
    assert limit.allow("192.0.2.1")
    assert list(limit._hits) == ["192.0.2.1"]


def test_limit_still_applies_within_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    limit = RateLimit(per_minute=2)

    assert limit.allow("a")
    assert limit.allow("a")
    assert not limit.allow("a")
    now[0] += RateLimit.WINDOW + 1
    assert limit.allow("a")
