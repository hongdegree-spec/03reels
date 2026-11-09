"""Explicit JSON null removes an execution limit; omitted settings keep defaults."""
from math import inf


def limit(settings, key='parallel', default=1):
    value = settings.get(key, default)
    if value is None:
        return inf
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(key + ' must be a positive integer or null (unlimited)')
    return value


def remaining(settings, running, key='parallel', default=1):
    return max(0, limit(settings, key, default) - running)
