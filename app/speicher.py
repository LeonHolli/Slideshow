"""Datenbank und Ordner. Originale liegen in uploads/<ordner>, alles Berechnete in config/cache."""
import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import rotation

DATEN = Path(os.environ.get("DATEN", "daten"))
UPLOADS = DATEN / "uploads"
TEIL = UPLOADS / ".teil"  # gleiche Platte wie die Originale, damit Verschieben sofort geht
CONFIG = DATEN / "config"
CACHE = CONFIG / "cache"

SCHEMA = """
CREATE TABLE IF NOT EXISTS shows (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, ordner TEXT NOT NULL UNIQUE,
    gemischt INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS medien (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    show_id INTEGER NOT NULL REFERENCES shows(id) ON DELETE CASCADE,
    pfad TEXT NOT NULL, typ TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'neu',
    drehung INTEGER NOT NULL DEFAULT 0, v INTEGER NOT NULL DEFAULT 1, UNIQUE (show_id, pfad));
CREATE INDEX IF NOT EXISTS medien_status ON medien (status, show_id);
CREATE TABLE IF NOT EXISTS einstellungen (name TEXT PRIMARY KEY, wert TEXT NOT NULL);
"""


@contextmanager
def db():
    c = sqlite3.connect(CONFIG / "slideshow.db", timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        with c:
            yield c
    finally:
        c.close()


def lies(c, name: str, vorgabe):
    z = c.execute("SELECT wert FROM einstellungen WHERE name=?", (name,)).fetchone()
    return json.loads(z["wert"]) if z else vorgabe


def schreib(c, name: str, wert) -> None:
    c.execute("INSERT OR REPLACE INTO einstellungen VALUES (?,?)", (name, json.dumps(wert)))


def auswahl(c) -> tuple[list[int], date]:
    a = lies(c, "auswahl", {"shows": [], "start": "2026-01-01"})
    return a["shows"], date.fromisoformat(a["start"])


def setze_auswahl(c, shows: list[int], start: date) -> None:
    schreib(c, "auswahl", {"shows": shows, "start": start.isoformat()})


def heutige_show(c) -> int | None:
    return rotation.show_am(*auswahl(c), date.today())


def sortiert(medien) -> list:
    """Wie im Windows-Explorer: Bild2 vor Bild10."""
    return sorted(medien, key=lambda m: [(0, int(t), "") if t.isdecimal() else (1, 0, t)
                                         for t in re.split(r"(\d+)", m["pfad"].casefold()) if t])


def loesche_show(show_id: int) -> bool:
    with db() as c:
        show = c.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
        if not show:
            return False
        ids = [z["id"] for z in c.execute("SELECT id FROM medien WHERE show_id=?", (show_id,))]
    ordner = UPLOADS / show["ordner"]
    if ordner.exists():
        shutil.rmtree(ordner)  # erst die Dateien: scheitert das, bleibt die Show sichtbar
    with db() as c:
        shows, start = auswahl(c)
        setze_auswahl(c, *rotation.ohne(shows, start, date.today(), show_id))
        c.execute("DELETE FROM shows WHERE id=?", (show_id,))
    for i in ids:
        raeume_cache(i)
    return True


def raeume_cache(medium: int, ausser_v: int | None = None) -> None:
    for f in CACHE.glob(f"{medium}_*"):
        if ausser_v is None or not f.name.startswith(f"{medium}_{ausser_v}_"):
            f.unlink(missing_ok=True)


def starte() -> None:
    for d in (UPLOADS, CACHE):
        d.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(TEIL, ignore_errors=True)  # abgebrochene Uploads
    TEIL.mkdir()
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
