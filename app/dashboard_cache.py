from uuid import uuid4

from django.conf import settings
from django.core.cache import cache


GENERATION_KEY = "dashboard-data-generation"


def invalidate_dashboard_data():
    cache.set(GENERATION_KEY, uuid4().hex, timeout=None)


def dashboard_data(name, scope, build=None, *, refresh=False):
    """Cache data for a validated scope, independent of the request and session."""
    timeout = settings.DATASET_CACHE_SECONDS
    if not timeout:
        return build() if build is not None else None

    generation = cache.get_or_set(GENERATION_KEY, lambda: uuid4().hex, timeout=None)
    key = f"dashboard:{generation}:{name}:{scope}"
    if build is None:
        return cache.get(key)
    if not refresh:
        return cache.get_or_set(key, build, timeout=timeout)

    data = build()
    cache.set(key, data, timeout=timeout)
    return data
