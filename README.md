# Repair Tool

Analysiert und repariert **unleserliche Dateien** – Bilder, PDF, Video/Audio und ZIP/Office-Archive. Das **Original bleibt immer unverändert**: repariert wird immer in eine Kopie (`datei_repaired.ext`).

## Unterstützte Formate

| Kategorie | Formate | Reparaturverfahren |
|---|---|---|
| Bilder | JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF | Neu-Kodierung mit ImageMagick; Diagnose mit `pngcheck`/`jpeginfo` |
| PDF | PDF | `qpdf`; Fallback: Ghostscript |
| Video/Audio | MP4, MKV, MOV, AVI, WebM, MP3, FLAC, OGG, WAV, M4A | ffmpeg-Remux (Stream-Kopie), Fallback Neu-Kodierung |
| ZIP/Office | ZIP, DOCX, XLSX, PPTX, ODT, ODS, ODP, JAR, APK | `zip -FF` |

> Ehrlicher Hinweis: Bei schwer physisch beschädigten Dateien (z. B. abgerissene Dateienden) kann meist nur ein Teil der Daten gerettet werden. Das Tool sagt dir ehrlich, was möglich ist.

## Installation

```bash
git clone https://github.com/EMBEOEL/repair.git
cd repair
./install.sh
```

Danach: **Anwendungsmenü → „Repair Tool"** (ohne `sudo` wird benutzerweit nach `~/.local` installiert, mit `sudo` systemweit). Deinstallation: `./install.sh --uninstall`.

## Nutzung

```bash
repair-tool-gui                # GUI (oder Eintrag im Anwendungsmenü)
repair-tool repair foto.jpg    # analysieren und reparieren
repair-tool repair foto.jpg --analyze   # nur analysieren
repair-tool repair video.mp4 --out ~/Dokumente  # anderes Zielverzeichnis
```

Benötigte Hilfswerkzeuge (ImageMagick, qpdf, ffmpeg, zip) werden auf Wunsch direkt nachinstalliert.

## Voraussetzungen

- Python 3 mit `tkinter` für die GUI (`sudo apt install python3-tk`)
- Je nach Dateityp: `imagemagick`, `qpdf`, `ffmpeg`, `zip` (werden auf Wunsch automatisch installiert)

## Lizenz

MIT – siehe [LICENSE](LICENSE).
