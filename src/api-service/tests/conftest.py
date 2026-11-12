import pytest

from api import limits


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    """Every test starts with no questions counted, so /chat tests don't run into the rate limit."""
    limits._recent.clear()
    yield
    limits._recent.clear()
