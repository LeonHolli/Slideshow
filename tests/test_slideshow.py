import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).parents[1]))
from app import main, medien, rotation, speicher  # noqa: E402

T = date(2026, 12, 30)


def bild(groesse=(400, 200), format_="JPEG", farbe="red", **kw) -> bytes:
    o = io.BytesIO()
    Image.new("RGB", groesse, farbe).save(o, format_, **kw)
    return o.getvalue()


def zip_(**dateien) -> bytes:
    o = io.BytesIO()
    with zipfile.ZipFile(o, "w") as z:
        for n, d in dateien.items():
            z.writestr(n, d)
    return o.getvalue()


@pytest.fixture
def daten(tmp_path, monkeypatch):
    for n, p in dict(UPLOADS="uploads", TEIL="uploads/.teil", CONFIG="config", CACHE="config/cache").items():
        monkeypatch.setattr(speicher, n, tmp_path / p)
    monkeypatch.setattr(medien, "schleife", lambda: None)  # Tests rechnen selbst
    (tmp_path / "uploads").mkdir()
    (tmp_path / "config").mkdir()
    return tmp_path


@pytest.fixture
def c(daten):
    with TestClient(main.app) as k:
        yield k


def rechne_alles():
    while (n := medien.naechstes()) is not None:
        medien.rechne(n)


def neue(c, name="Urlaub", **dateien) -> int:
    nr = c.post("/api/shows", json={"name": name}).json()["id"]
    for n, d in dateien.items():
        assert c.put(f"/api/shows/{nr}/dateien", params={"name": n}, content=d).status_code == 200
    rechne_alles()
    return nr


# ---------- Rotation ----------

def test_rotation_der_reihe_nach_ueber_jahreswechsel():
    assert [rotation.show_am([7, 8, 9], T, T + timedelta(days=i)) for i in range(5)] == [7, 8, 9, 7, 8]
    assert rotation.show_am([], T, T) is None
    assert rotation.show_am([7, 8], T, T - timedelta(days=1)) == 8  # NAS-Uhr ging vor


@pytest.mark.parametrize("tag", range(4))
@pytest.mark.parametrize("weg", [1, 2, 3, 4])
def test_loeschen_behaelt_die_reihenfolge(tag, weg):
    alle, heute = [1, 2, 3, 4], T + timedelta(days=tag)
    vorher = [rotation.show_am(alle, T, heute + timedelta(days=i)) for i in range(4)]
    rest, start = rotation.ohne(alle, T, heute, weg)
    nachher = [rotation.show_am(rest, start, heute + timedelta(days=i)) for i in range(3)]
    assert nachher == [s for s in vorher if s != weg]


# ---------- Hochladen ----------

def test_zip_mit_unterordnern_gleichen_namen_und_beiwerk(c, daten):
    z = zip_(**{"a/x.jpg": bild(), "b/x.jpg": bild(), "x10.jpg": bild(), "x2.jpg": bild(), "lies.txt": b"-",
                "__MACOSX/x.jpg": b"-", "a/._x.jpg": b"-", "kaputt.jpg": b"kein bild"})
    nr = neue(c, **{"z.zip": z, "x2.jpg": bild()})
    m = c.get(f"/api/shows/{nr}/medien").json()
    assert [x["name"] for x in m] == ["a/x.jpg", "b/x.jpg", "kaputt.jpg", "x2.jpg", "x2_1.jpg", "x10.jpg"]
    assert [x["name"] for x in m if x["status"] == "fehler"] == ["kaputt.jpg"]
    assert len(c.get(f"/api/anzeige/{nr}").json()) == 5
    assert not list((daten / "uploads/.teil").iterdir())  # ZIP und Zwischenablage sind weg


@pytest.mark.parametrize("pfad", ["../boese.jpg", "a/../../boese.jpg", "/boese.jpg", "C:/boese.jpg", "..\\boese.jpg"])
def test_zip_darf_nicht_nach_aussen_schreiben(c, daten, pfad):
    nr = neue(c)
    r = c.put(f"/api/shows/{nr}/dateien", params={"name": "z.zip"}, content=zip_(**{"gut.jpg": bild(), pfad: bild()}))
    assert r.status_code == 400
    assert not list(daten.rglob("*.jpg"))


@pytest.mark.parametrize("name,inhalt", [("z.zip", b"keine zip"), ("z.zip", zip_(**{"a.txt": b"-"})), ("a.exe", b"-")])
def test_unbrauchbares_wird_mit_meldung_abgelehnt(c, daten, name, inhalt):
    nr = neue(c)
    r = c.put(f"/api/shows/{nr}/dateien", params={"name": name}, content=inhalt)
    assert r.status_code == 400 and r.json()["detail"]
    assert not list((daten / "uploads/.teil").iterdir())


def test_volle_platte(c, monkeypatch):
    nr = neue(c)
    monkeypatch.setattr(medien, "RESERVE", 10**18)
    assert c.put(f"/api/shows/{nr}/dateien", params={"name": "a.jpg"}, content=bild()).status_code == 400


# ---------- Umrechnen ----------

def groesse(c, url):
    r = c.get(url)
    assert r.status_code == 200
    return Image.open(io.BytesIO(r.content)).size


def test_foto_heic_exif_und_drehen(c, daten):
    exif = Image.Exif()
    exif[0x0112] = 6
    nr = neue(c, **{"1.jpg": bild((4000, 2000)), "2.heic": bild((300, 200), "HEIF"), "3.jpg": bild(exif=exif)})
    urls = [m["url"] for m in c.get(f"/api/anzeige/{nr}").json()]
    assert [groesse(c, u) for u in urls] == [(1280, 640), (300, 200), (200, 400)]
    original = next((daten / "uploads").rglob("1.jpg")).read_bytes()
    m = c.get(f"/api/shows/{nr}/medien").json()[0]
    neu = c.post(f"/api/medien/{m['id']}/drehen").json()
    assert neu["status"] == "fertig" and neu["klein"] != m["klein"]
    assert groesse(c, c.get(f"/api/anzeige/{nr}").json()[0]["url"]) == (360, 720)
    assert c.get(m["klein"]).status_code == 404  # alte Fassung aufgeraeumt
    assert next((daten / "uploads").rglob("1.jpg")).read_bytes() == original


HLG = ["-vf", "setparams=color_trc=arib-std-b67:color_primaries=bt2020:colorspace=bt2020nc"]


@pytest.mark.parametrize("extra", [[], HLG], ids=["normal", "iphone-hdr"])
def test_video_wird_stumm_und_passend(c, tmp_path, extra):
    f = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=1920x1080:r=60:d=0.6",
                    "-f", "lavfi", "-i", "sine=d=0.6", "-c:v", "libx264", "-pix_fmt", "yuv420p", *extra, str(f)],
                   check=True)
    assert medien._ist_hdr(f) == bool(extra)
    nr = neue(c, **{"v.mov": f.read_bytes()})
    m = c.get(f"/api/anzeige/{nr}").json()
    assert [x["typ"] for x in m] == ["video"]
    r = c.get(m[0]["url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.headers["content-type"] == "video/mp4"
    f.write_bytes(c.get(m[0]["url"]).content)
    s = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(f)],
                                  capture_output=True, check=True).stdout)["streams"]
    assert [(x["codec_name"], x["width"], x["height"], x["pix_fmt"], x["r_frame_rate"]) for x in s] == [
        ("h264", 1280, 720, "yuv420p", "30/1")]
    assert groesse(c, m[0]["grund"]) == (320, 180)


# ---------- Auswahl, Loeschen, Uebernahme ----------

def test_auswahl_und_loeschen(c, daten):
    a, b = neue(c, "A", **{"1.jpg": bild()}), neue(c, "B", **{"1.jpg": bild()})
    assert c.get("/api/anzeige").json()["show"] is None
    assert c.put("/api/auswahl", json={"shows": [a, 999]}).status_code == 404
    c.put("/api/auswahl", json={"shows": [a, b, a]})
    s = c.get("/api/shows").json()
    assert (s["auswahl"], s["heute"], s["morgen"]) == ([a, b], a, b)
    assert c.delete(f"/api/shows/{a}").status_code == 200
    assert c.get("/api/anzeige").json()["show"] == b
    assert len(list((daten / "uploads").rglob("*.jpg"))) == 1
    assert len(list((daten / "config/cache").iterdir())) == 3
    c.delete(f"/api/shows/{b}")
    assert c.get("/api/anzeige").json()["show"] is None
    assert c.delete(f"/api/shows/{b}").status_code == 404


def test_alte_daten_bleiben_unveraendert_und_neustart(daten):
    alt = daten / "uploads" / "Alter Ordner"
    (alt / "unter").mkdir(parents=True)
    (alt / "a.JPG").write_bytes(bild())
    (alt / "unter" / "b.jpg").write_bytes(bild())
    (alt / "upload.zip").write_bytes(b"zip")
    (daten / "config/schedules.json").write_text(json.dumps({"autoplay_show": "Alter Ordner"}))

    def stand():
        return {str(f): (f.read_bytes(), os.stat(f).st_mtime_ns) for f in alt.rglob("*") if f.is_file()}

    vorher = stand()
    for _ in range(2):  # der zweite Start darf nichts doppelt anlegen
        with TestClient(main.app) as c:
            rechne_alles()
            s = c.get("/api/shows").json()
            assert [(x["name"], x["fotos"], x["offen"]) for x in s["shows"]] == [("Alter Ordner", 2, 0)]
            assert s["heute"] == s["shows"][0]["id"]
            c.put("/api/einstellungen", json={"intervall": 12})
    assert stand() == vorher
    with TestClient(main.app) as c:
        assert c.get("/api/anzeige").json()["intervall"] == 12


def test_umbenennen_und_mischen(c):
    nr = neue(c)
    c.patch(f"/api/shows/{nr}", json={"name": " Ostsee "})
    c.patch(f"/api/shows/{nr}", json={"gemischt": True})
    s = c.get("/api/shows").json()["shows"][0]
    assert (s["name"], s["gemischt"]) == ("Ostsee", True)
    assert c.patch(f"/api/shows/{nr}", json={"name": "  "}).status_code == 422
