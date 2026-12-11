"""Welche Show ist heute dran? Reine Rechnung, ohne Datenbank und ohne Uhr."""
from datetime import date, timedelta


def show_am(shows: list[int], start: date, tag: date) -> int | None:
    return shows[(tag - start).days % len(shows)] if shows else None


def ohne(shows: list[int], start: date, tag: date, weg: int) -> tuple[list[int], date]:
    """Nimmt eine Show heraus. Die heutige bleibt; ist sie selbst weg, rueckt die naechste nach."""
    rest = [s for s in shows if s != weg]
    if not rest or weg not in shows:
        return rest, start
    heute = (tag - start).days % len(shows)
    stelle = (heute - (shows.index(weg) < heute)) % len(rest)
    return rest, tag - timedelta(days=stelle)
