# Slideshow

Diashow für einen kleinen Bildschirm am Raspberry Pi, gesteuert vom PC oder Handy.

- **Bedienseite** `http://NAS:9080/`: Shows hochladen (ZIP, Fotos, Videos), umbenennen, löschen, Bilder drehen und auswählen, was der Pi zeigt.
- **Anzeige** `http://NAS:9080/anzeige`: läuft im Vollbild auf dem Pi und folgt der Auswahl nach etwa zwei Sekunden.
- **Rotation:** zwei oder mehr Shows auswählen, dann läuft jeden Tag eine andere, der Reihe nach.
- Videos laufen ohne Ton und immer ganz durch.

Es gibt **keine Anmeldung**. Die Seite gehört nur ins Heimnetz.

## Aufbau

| Datei | Aufgabe |
|---|---|
| `app/main.py` | Seiten und Schnittstelle |
| `app/medien.py` | Hochladen, Entpacken, Umrechnen auf 1280×720, Übernahme alter Ordner |
| `app/speicher.py` | Datenbank und Ordner |
| `app/rotation.py` | Show des Tages |
| `app/static/` | `index.html` (Bedienung), `anzeige.html` (Pi) |

Originale liegen im Speicher `slideshow_uploads` und werden nie verändert. Datenbank und umgerechnete Fassungen liegen in `slideshow_config`.

## Entwickeln

Braucht Python und ffmpeg.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
.venv\Scripts\python -m uvicorn app.main:app --port 8090
```

## Ausrollen

```
docker build -t slideshow:latest .
docker compose up -d
```

Wer Version 1 benutzt hat: Die Ordner aus `slideshow_uploads` werden beim ersten Start übernommen. Zeitsteuerung und Steckdose gibt es in Version 2 nicht mehr.

## Pi einrichten

Raspberry Pi OS mit Desktop, Chromium und automatischer Anmeldung. In `~/.config/autostart/kiosk.desktop`:

```
[Desktop Entry]
Type=Application
Name=Slideshow
Exec=chromium-browser --noerrdialogs --kiosk http://NAS:9080/anzeige --incognito --disable-restore-session-state
```
