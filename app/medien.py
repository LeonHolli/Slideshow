"""Dateien annehmen, ZIPs entpacken, alte Ordner uebernehmen, Anzeige-Fassungen rechnen."""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import uuid
import zipfile
import zlib
from datetime import date
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pillow_heif import register_heif_opener

from . import speicher

register_heif_opener()
log = logging.getLogger("uvicorn.error")

FOTO = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
VIDEO = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".mpg", ".mpeg", ".mts", ".m2ts", ".3gp", ".wmv"}
BILDSCHIRM = (1280, 720)  # das 7-Zoll-Display am Pi
RESERVE = 2 * 1024**3  # so viel bleibt auf der Platte immer frei
ARBEIT = threading.Event()


class Abgelehnt(Exception):
    """Meldung, die so auf der Seite erscheinen darf."""


def typ_von(name: str) -> str | None:
    if Path(name).name.startswith("."):  # ._bild.jpg vom Mac
        return None
    endung = Path(name).suffix.lower()
    return "foto" if endung in FOTO else "video" if endung in VIDEO else None


def pruefe_platz(bytes_: int) -> None:
    if shutil.disk_usage(speicher.UPLOADS).free < bytes_ + RESERVE:
        raise Abgelehnt("Auf dem NAS ist nicht genug Platz frei.")


def sauber(name: str) -> str:
    return re.sub(r'[<>:"|?*\x00-\x1f\\/]', "_", name).strip(" .") or "datei"


def eintragen(c, show_id: int, pfad: str) -> None:
    c.execute("INSERT OR IGNORE INTO medien (show_id, pfad, typ) VALUES (?,?,?)", (show_id, pfad, typ_von(pfad)))


def uebernimm(show_id: int, dateien: list[tuple[Path, str]]) -> int:
    """Verschiebt fertige Dateien in die Show. Gleiche Namen bekommen eine Nummer."""
    with speicher.db() as c:
        show = c.execute("SELECT ordner FROM shows WHERE id=?", (show_id,)).fetchone()
        if not show:
            raise Abgelehnt("Diese Show gibt es nicht mehr.")
        wurzel = speicher.UPLOADS / show["ordner"]
        for quelle, rel in dateien:
            ziel, n = wurzel / rel, 1
            while ziel.exists():
                ziel, n = (wurzel / rel).with_stem(f"{Path(rel).stem}_{n}"), n + 1
            ziel.parent.mkdir(parents=True, exist_ok=True)
            os.replace(quelle, ziel)
            eintragen(c, show_id, ziel.relative_to(wurzel).as_posix())
    ARBEIT.set()
    return len(dateien)


def entpacke(show_id: int, zip_pfad: Path) -> int:
    ablage = speicher.TEIL / uuid.uuid4().hex
    try:
        with zipfile.ZipFile(zip_pfad) as z:
            eintraege = []
            for e in z.infolist():
                teile = e.filename.replace("\\", "/").split("/")
                if ".." in teile or teile[0] == "" or ":" in teile[0]:
                    raise Abgelehnt("Die ZIP enthält unzulässige Pfade und wurde abgelehnt.")
                if not e.is_dir() and "__MACOSX" not in teile and typ_von(teile[-1]):
                    eintraege.append((e, "/".join(sauber(t) for t in teile if t)))
            if not eintraege:
                raise Abgelehnt("In der ZIP sind keine Fotos oder Videos.")
            pruefe_platz(sum(e.file_size for e, _ in eintraege))
            ablage.mkdir()
            fertig = []
            for n, (e, rel) in enumerate(eintraege):
                # ZipFile.open liefert nie mehr als die angegebene Groesse, die Platzpruefung haelt also
                with z.open(e) as quelle, open(ablage / str(n), "wb") as ziel:
                    shutil.copyfileobj(quelle, ziel, 1024 * 1024)
                fertig.append((ablage / str(n), rel))
        return uebernimm(show_id, fertig)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as f:
        raise Abgelehnt("Die ZIP ist beschädigt oder nicht lesbar.") from f
    except RuntimeError as f:  # so meldet zipfile ein Passwort
        raise Abgelehnt("Die ZIP ist mit einem Passwort geschützt.") from f
    finally:
        shutil.rmtree(ablage, ignore_errors=True)


def uebernimm_alte_ordner() -> None:
    """Ordner der alten Version werden nur eingelesen. Die Dateien bleiben, wie sie sind."""
    with speicher.db() as c:
        bekannt = {z["ordner"] for z in c.execute("SELECT ordner FROM shows")}
        for ordner in sorted(speicher.UPLOADS.iterdir()):
            if not ordner.is_dir() or ordner.name.startswith(".") or ordner.name in bekannt:
                continue
            nr = c.execute("INSERT INTO shows (name, ordner) VALUES (?,?)", (ordner.name, ordner.name)).lastrowid
            for f in ordner.rglob("*"):
                if f.is_file() and "__MACOSX" not in f.parts and typ_von(f.name):
                    eintragen(c, nr, f.relative_to(ordner).as_posix())
        alt = speicher.CONFIG / "schedules.json"
        if not bekannt and alt.is_file():
            try:
                name = json.loads(alt.read_text(encoding="utf-8")).get("autoplay_show")
            except ValueError:
                name = None
            z = c.execute("SELECT id FROM shows WHERE ordner=?", (name,)).fetchone()
            if z:
                speicher.setze_auswahl(c, [z["id"]], date.today())


# ---------- Anzeige-Fassungen ----------

def cache(medium: int, v: int, art: str, video: bool = False) -> Path:
    return speicher.CACHE / f"{medium}_{v}_{art}.{'mp4' if video and art == 'anzeige' else 'jpg'}"


def _sichere(bild: Image.Image, ziel: Path, guete: int) -> None:
    tmp = ziel.with_name(f"{ziel.name}.{uuid.uuid4().hex}.tmp")
    bild.save(tmp, "JPEG", quality=guete)
    os.replace(tmp, ziel)


def _bilder(bild: Image.Image, m, mit_anzeige: bool) -> None:
    if mit_anzeige:
        bild.thumbnail(BILDSCHIRM, Image.Resampling.LANCZOS)
        _sichere(bild, cache(m["id"], m["v"], "anzeige"), 86)
    # Unscharfer Hintergrund fertig gerechnet: der Pi muesste ihn sonst bei jedem Bild selbst rechnen
    grund = ImageOps.fit(bild, (320, 180)).filter(ImageFilter.GaussianBlur(12))
    _sichere(ImageEnhance.Brightness(grund).enhance(0.55), cache(m["id"], m["v"], "grund"), 80)
    bild.thumbnail((560, 560), Image.Resampling.LANCZOS)
    _sichere(bild, cache(m["id"], m["v"], "klein"), 78)


def _ffmpeg(*argumente: str) -> None:
    vorn = [] if os.name == "nt" else ["nice", "-n", "15"]  # andere Dienste auf dem Server gehen vor
    r = subprocess.run([*vorn, "ffmpeg", "-v", "error", "-nostdin", "-y", *argumente],
                       capture_output=True, text=True, errors="replace", timeout=6 * 3600)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-400:])


def _ist_hdr(quelle: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=color_transfer", "-of", "csv=p=0", str(quelle)],
                       capture_output=True, text=True, errors="replace", timeout=120)
    return any(k in r.stdout for k in ("arib-std-b67", "smpte2084"))


def _video(quelle: Path, m) -> None:
    filter_ = {0: [], 90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}[m["drehung"]]
    filter_ = [*filter_, "scale='min(1280,iw)':'min(720,ih)':"
                         "force_original_aspect_ratio=decrease:force_divisible_by=2"]
    if _ist_hdr(quelle):  # iPhone-Videos saehen sonst blass und grau aus
        filter_ += ["zscale=t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709", "tonemap=hable:desat=0",
                    "zscale=t=bt709:m=bt709:r=tv"]
    ziel = cache(m["id"], m["v"], "anzeige", True)
    tmp = ziel.with_name(f"{ziel.name}.{uuid.uuid4().hex}.tmp")
    standbild = tmp.with_suffix(".jpg")
    try:
        _ffmpeg("-i", str(quelle), "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", ",".join([*filter_, "format=yuv420p"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-fpsmax", "30", "-movflags", "+faststart",
                "-f", "mp4", str(tmp))
        # thumbnail sucht ein typisches Bild der ersten Sekunden, klappt auch bei ganz kurzen Videos
        _ffmpeg("-i", str(tmp), "-vf", "thumbnail=60", "-frames:v", "1", "-update", "1", str(standbild))
        with Image.open(standbild) as b:
            _bilder(b.convert("RGB"), m, mit_anzeige=False)
        os.replace(tmp, ziel)
    finally:
        tmp.unlink(missing_ok=True)
        standbild.unlink(missing_ok=True)


def rechne(medium: int) -> None:
    with speicher.db() as c:
        m = c.execute("SELECT m.*, s.ordner FROM medien m JOIN shows s ON s.id=m.show_id WHERE m.id=?",
                      (medium,)).fetchone()
    if not m:
        return
    quelle = speicher.UPLOADS / m["ordner"] / m["pfad"]
    try:
        if m["typ"] == "video":
            _video(quelle, m)
        else:
            with Image.open(quelle) as b:
                b.draft("RGB", (BILDSCHIRM[0] * 2, BILDSCHIRM[1] * 2))  # grosse JPGs schneller lesen
                bild = ImageOps.exif_transpose(b).convert("RGB")
            if m["drehung"]:
                bild = bild.rotate(-m["drehung"], expand=True)
            _bilder(bild, m, mit_anzeige=True)
        status = "fertig"
    except Exception as f:  # eine kaputte Datei darf die uebrigen nicht aufhalten
        log.warning("Nicht lesbar: %s/%s (%s)", m["ordner"], m["pfad"], f)
        status = "fehler"
    with speicher.db() as c:
        c.execute("UPDATE medien SET status=? WHERE id=? AND v=?", (status, medium, m["v"]))
        jetzt = c.execute("SELECT v FROM medien WHERE id=?", (medium,)).fetchone()
    speicher.raeume_cache(medium, jetzt["v"] if jetzt else None)


def naechstes() -> int | None:
    with speicher.db() as c:
        z = c.execute("SELECT id FROM medien WHERE status='neu' ORDER BY show_id<>?, typ, id LIMIT 1",
                      (speicher.heutige_show(c) or 0,)).fetchone()
    return z["id"] if z else None


def schleife() -> None:
    while True:
        ARBEIT.clear()
        try:
            while (nr := naechstes()) is not None:
                rechne(nr)
        except Exception:
            log.exception("Umrechnung gestoert, neuer Versuch in einer Minute")
        ARBEIT.wait(60)
