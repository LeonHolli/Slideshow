"""Slideshow: Bedienseite unter /, Anzeige fuer den Pi unter /anzeige."""
import random
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import medien, rotation, speicher
from .version import VERSION

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def leben(_):
    speicher.starte()
    medien.uebernimm_alte_ordner()
    threading.Thread(target=medien.schleife, daemon=True).start()
    yield


app = FastAPI(title="Slideshow", version=VERSION, lifespan=leben)


@app.middleware("http")
async def immer_frisch(request: Request, weiter):
    antwort = await weiter(request)
    antwort.headers.setdefault("Cache-Control", "no-cache")
    return antwort


@app.exception_handler(medien.Abgelehnt)
async def abgelehnt(_, f: medien.Abgelehnt):
    return JSONResponse({"detail": str(f)}, 400)


class NeueShow(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ShowAendern(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    gemischt: bool | None = None


class Auswahl(BaseModel):
    shows: list[int]


class Einstellungen(BaseModel):
    intervall: int = Field(ge=2, le=3600)


def _show(c, nr: int):
    z = c.execute("SELECT * FROM shows WHERE id=?", (nr,)).fetchone()
    if not z:
        raise HTTPException(404, "Diese Show gibt es nicht mehr.")
    return z


def _url(m, art: str) -> str:
    return f"/medien/{m['id']}/{m['v']}/{art}"


def _name(name: str) -> str:
    if not name.strip():
        raise HTTPException(422, "Der Name darf nicht leer sein.")
    return name.strip()


@app.get("/api/gesund")
def gesund():
    with speicher.db() as c:
        c.execute("SELECT 1 FROM shows LIMIT 1").fetchone()
    return {"version": VERSION}


@app.get("/api/shows")
def shows():
    with speicher.db() as c:
        liste = []
        for s in c.execute("SELECT * FROM shows ORDER BY id DESC").fetchall():
            alle = c.execute("SELECT * FROM medien WHERE show_id=?", (s["id"],)).fetchall()
            fertig = speicher.sortiert(m for m in alle if m["status"] == "fertig")
            titel = fertig[len(fertig) // 2] if fertig else None  # das erste Bild ist oft ein Fehlschuss
            liste.append({
                "id": s["id"], "name": s["name"], "gemischt": bool(s["gemischt"]),
                "fotos": sum(m["typ"] == "foto" for m in alle), "videos": sum(m["typ"] == "video" for m in alle),
                "offen": sum(m["status"] == "neu" for m in alle), "fehler": sum(m["status"] == "fehler" for m in alle),
                "klein": _url(titel, "klein") if titel else None,
                "gross": _url(titel, "anzeige" if titel["typ"] == "foto" else "klein") if titel else None,
            })
        gewaehlt, start = speicher.auswahl(c)
        heute = date.today()
        return {"shows": liste, "auswahl": gewaehlt, "intervall": speicher.lies(c, "intervall", 5),
                "heute": rotation.show_am(gewaehlt, start, heute),
                "morgen": rotation.show_am(gewaehlt, start, heute + timedelta(days=1))}


@app.post("/api/shows", status_code=201)
def show_anlegen(neu: NeueShow):
    ordner = f"show-{uuid.uuid4().hex}"
    with speicher.db() as c:
        nr = c.execute("INSERT INTO shows (name, ordner) VALUES (?,?)", (_name(neu.name), ordner)).lastrowid
        (speicher.UPLOADS / ordner).mkdir()
    return {"id": nr}


@app.patch("/api/shows/{nr}")
def show_aendern(nr: int, neu: ShowAendern):
    with speicher.db() as c:
        s = _show(c, nr)
        c.execute("UPDATE shows SET name=?, gemischt=? WHERE id=?",
                  (s["name"] if neu.name is None else _name(neu.name),
                   s["gemischt"] if neu.gemischt is None else neu.gemischt, nr))
    return {"ok": True}


@app.delete("/api/shows/{nr}")
def show_loeschen(nr: int):
    if not speicher.loesche_show(nr):
        raise HTTPException(404, "Diese Show gibt es nicht mehr.")
    return {"ok": True}


@app.get("/api/shows/{nr}/medien")
def show_medien(nr: int):
    with speicher.db() as c:
        _show(c, nr)
        alle = c.execute("SELECT * FROM medien WHERE show_id=?", (nr,)).fetchall()
    return [{"id": m["id"], "name": m["pfad"], "typ": m["typ"], "status": m["status"],
             "klein": _url(m, "klein") if m["status"] == "fertig" else None} for m in speicher.sortiert(alle)]


@app.put("/api/shows/{nr}/dateien")
async def hochladen(nr: int, name: str, request: Request):
    """Die Datei kommt als roher Inhalt und geht direkt auf die Platte, auch bei vielen Gigabyte."""
    name = medien.sauber(name)
    ist_zip = name.lower().endswith(".zip")
    if not ist_zip and not medien.typ_von(name):
        raise medien.Abgelehnt("Nur ZIP, Fotos und Videos sind möglich.")
    with speicher.db() as c:
        _show(c, nr)
    laenge = request.headers.get("content-length", "")
    if not laenge.isdecimal():
        raise HTTPException(411, "Die Dateigröße fehlt.")
    medien.pruefe_platz(int(laenge))
    teil = speicher.TEIL / uuid.uuid4().hex
    try:
        with open(teil, "wb") as f:
            async for stueck in request.stream():
                await run_in_threadpool(f.write, stueck)
        if ist_zip:
            anzahl = await run_in_threadpool(medien.entpacke, nr, teil)
        else:
            anzahl = await run_in_threadpool(medien.uebernimm, nr, [(teil, name)])
    finally:
        teil.unlink(missing_ok=True)
    return {"anzahl": anzahl}


@app.post("/api/medien/{nr}/drehen")
def drehen(nr: int):
    with speicher.db() as c:
        c.execute("UPDATE medien SET drehung=(drehung+90)%360, v=v+1, status='neu' WHERE id=?", (nr,))
        m = c.execute("SELECT * FROM medien WHERE id=?", (nr,)).fetchone()
    if not m:
        raise HTTPException(404, "Dieses Bild gibt es nicht mehr.")
    if m["typ"] == "foto":
        medien.rechne(nr)  # dauert nur einen Augenblick, das Ergebnis ist sofort zu sehen
    else:
        medien.ARBEIT.set()
    with speicher.db() as c:
        m = c.execute("SELECT * FROM medien WHERE id=?", (nr,)).fetchone()
    return {"status": m["status"], "klein": _url(m, "klein") if m["status"] == "fertig" else None}


@app.put("/api/auswahl")
def waehlen(a: Auswahl):
    gewaehlt = list(dict.fromkeys(a.shows))
    with speicher.db() as c:
        for nr in gewaehlt:
            _show(c, nr)
        speicher.setze_auswahl(c, gewaehlt, date.today())
    return {"ok": True}


@app.put("/api/einstellungen")
def einstellen(e: Einstellungen):
    with speicher.db() as c:
        speicher.schreib(c, "intervall", e.intervall)
    return {"ok": True}


@app.get("/api/anzeige")
def anzeige_stand():
    with speicher.db() as c:
        nr = speicher.heutige_show(c)
        s = c.execute("SELECT gemischt FROM shows WHERE id=?", (nr,)).fetchone()
        return {"show": nr, "gemischt": bool(s and s["gemischt"]), "intervall": speicher.lies(c, "intervall", 5),
                "version": VERSION}


@app.get("/api/anzeige/{nr}")
def anzeige_liste(nr: int):
    with speicher.db() as c:
        s = _show(c, nr)
        liste = speicher.sortiert(c.execute("SELECT * FROM medien WHERE show_id=? AND status='fertig'", (nr,)))
    if s["gemischt"]:
        random.shuffle(liste)
    return [{"typ": m["typ"], "url": _url(m, "anzeige"), "grund": _url(m, "grund")} for m in liste]


@app.get("/medien/{nr}/{v}/{art}")
def medium(nr: int, v: int, art: str):
    if art not in ("anzeige", "klein", "grund"):
        raise HTTPException(404)
    for video in (False, True):
        f = medien.cache(nr, v, art, video)
        if f.is_file():
            return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable"})
    raise HTTPException(404)


@app.get("/")
def bedienseite():
    return FileResponse(STATIC / "index.html")


@app.get("/anzeige")
def anzeigeseite():
    return FileResponse(STATIC / "anzeige.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
