"""The stages of a season the Run tab offers, and their dates. No QGIS here, so it is tested on its own.

A «year» is the year of the harvest: the December stage of 2027 is December 2026.
"""
import calendar
import datetime as dt

# (years before the harvest year, (month, day) from, (month, day) to); day 31 means the month's last day
WINDOWS = {
    "winter": {"final": (0, (4, 1), (4, 30)), "mid": (0, (2, 20), (2, 31)), "early": (1, (12, 1), (12, 24)), "base": (1, (11, 1), (11, 30))},
    "summer": {"final": (0, (7, 1), (7, 31))},
}
ORDER = {"winter": ("final", "mid", "early", "base", "custom"), "summer": ("final", "custom")}     # as listed on the panel
NEEDS_BASE = ("mid", "early")          # read against the November analysis of the same place


def window(season, stage, year):
    """(first day, last day) of a stage."""
    back, a, b = WINDOWS[season][stage]
    y = year - back
    return dt.date(y, *a), dt.date(y, b[0], min(b[1], calendar.monthrange(y, b[0])[1]))


def available(season, stage, year, today):
    return stage == "custom" or window(season, stage, year)[0] <= today


def years(season, today, first):
    """Harvest years with at least one stage that has started, newest first."""
    return [y for y in range(today.year + 1, first - 1, -1) if any(available(season, s, y, today) for s in WINDOWS[season])]


def newest(season, today, year=None):
    """(year, stage) of the window that started last; within `year` when given. None when nothing has started."""
    found = [(window(season, s, y)[0], y, s) for y in ([year] if year else (today.year + 1, today.year, today.year - 1))
             for s in WINDOWS[season] if available(season, s, y, today)]
    if not found:
        return None
    _, y, s = max(found)
    return y, s
