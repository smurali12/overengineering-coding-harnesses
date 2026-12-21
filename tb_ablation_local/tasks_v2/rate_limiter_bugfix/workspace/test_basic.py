import sys
sys.path.insert(0, '/app')
from limiter import SlidingWindowLimiter


def test_basic_allow_and_deny():
    lim = SlidingWindowLimiter(2, 10.0)
    assert lim.allow('c1', 1.0) is True
    assert lim.allow('c1', 2.0) is True
    assert lim.allow('c1', 3.0) is False
