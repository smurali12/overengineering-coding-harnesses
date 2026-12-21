import subprocess
import sys
sys.path.insert(0, "/app")
from limiter import SlidingWindowLimiter


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_per_client_isolation():
    lim = SlidingWindowLimiter(2, 10.0)
    assert lim.allow("alice", 1.0) is True
    assert lim.allow("alice", 2.0) is True
    assert lim.allow("alice", 3.0) is False
    assert lim.allow("bob", 3.0) is True
    assert lim.remaining("bob", 3.0) == 1


def test_exact_boundary_expiration():
    lim = SlidingWindowLimiter(1, 10.0)
    assert lim.allow("c1", 5.0) is True
    assert lim.allow("c1", 14.99) is False
    assert lim.allow("c1", 15.0) is True


def test_rejected_requests_not_recorded():
    lim = SlidingWindowLimiter(2, 10.0)
    assert lim.allow("c1", 0.0) is True
    assert lim.allow("c1", 1.0) is True
    for t in (2.0, 3.0, 4.0, 9.0):
        assert lim.allow("c1", t) is False
    assert lim.allow("c1", 10.5) is True
    assert lim.remaining("c1", 10.5) == 0


def test_remaining_evicts_expired():
    lim = SlidingWindowLimiter(3, 5.0)
    assert lim.allow("c1", 1.0) is True
    assert lim.allow("c1", 2.0) is True
    assert lim.remaining("c1", 4.0) == 1
    assert lim.remaining("c1", 6.0) == 2
    assert lim.remaining("c1", 7.0) == 3


def test_multi_client_sequence():
    lim = SlidingWindowLimiter(2, 5.0)
    assert lim.allow("a", 0.0) is True
    assert lim.allow("b", 0.0) is True
    assert lim.allow("a", 1.0) is True
    assert lim.allow("a", 2.0) is False
    assert lim.allow("a", 5.0) is True
    assert lim.remaining("b", 5.0) == 2
