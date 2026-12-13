# Repair Tool

Analysiert und repariert **unleserliche Dateien** – Bilder, PDF, Video/Audio und ZIP/Office-Archive. Zudem können **USB-Sticks und Laufwerke** analysiert und deren Struktur (Partitionstabelle, Dateisysteme) repariert werden. Das **Original bleibt immer unverändert**: bei Dateien wird immer in eine Kopie (`datei_repaired.ext`) repariert, bei Geräten wird vor jedem Eingriff automatisch ein Backup der Partitionstabelle erstellt.

## Unterstützte Formate

| Kategorie | Formate | Reparaturverfahren |
|---|---|---|
| Bilder | JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF | Neu-Kodierung mit ImageMagick; Diagnose mit `pngcheck`/`jpeginfo` |
| PDF | PDF | `qpdf`; Fallback: Ghostscript |
| Video/Audio | MP4, MKV, MOV, AVI, WebM, MP3, FLAC, OGG, WAV, M4A | ffmpeg-Remux (Stream-Kopie), Fallback Neu-Kodierung |
| ZIP/Office | ZIP, DOCX, XLSX, PPTX, ODT, ODS, ODP, JAR, APK | `zip -FF` |
| USB-Stick/Laufwerk | Blockgeräte (`/dev/sdX`, `/dev/mmcblkX`, …) | Backup der Partitionstabelle; bei defekter Tabelle `gpart`, Dateisysteme mit `fsck` (FAT, ext, NTFS) |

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

# USB-Stick / Laufwerk (erkennt Blockgeräte automatisch):
repair-tool repair /dev/sdb             # analysieren und reparieren
repair-tool repair /dev/sdb --analyze   # nur analysieren
sudo repair-tool repair /dev/sdb --yes  # Reparatur mit Root-Rechten
```

In der GUI über **„🔌 USB-Stick / Laufwerk …"** wählbar.

## USB-Sticks und Laufwerke

- **Analyse** (ohne Root eingeschränkt): Partitionstabelle (`sfdisk`), Partitionen (`lsblk`), Dateisysteme (`fsck` im Nur-Lese-Modus, mit Root).
- **Reparatur** braucht Root-Rechte (`sudo …`). Vor jedem Eingriff landen ein `sfdisk`-Dump und eine Sicherheitskopie der ersten Sektoren in `~/repair-tool-backups/`.
- Ist die Partitionstabelle defekt, versucht `gpart`, die Partitionen heuristisch wiederzufinden und die Tabelle neu zu schreiben. Danach werden die Dateisysteme mit `fsck.fat`, `e2fsck` bzw. `ntfsfix` repariert.
- Eingebundene Partitionen werden vorher automatisch ausgehängt.
- Wenn nichts automatisch geht: `testdisk` (interaktiv) rettet oft noch mehr – `sudo apt install testdisk`.

Benötigte Hilfswerkzeuge (ImageMagick, qpdf, ffmpeg, zip) werden auf Wunsch direkt nachinstalliert.

## Voraussetzungen

- Python 3 mit `tkinter` für die GUI (`sudo apt install python3-tk`)
- Je nach Dateityp: `imagemagick`, `qpdf`, `ffmpeg`, `zip` (werden auf Wunsch automatisch installiert)
- Für USB-Sticks/Laufwerke: `fdisk` (`sfdisk`), `dosfstools`, `e2fsprogs`, optional `gpart`, `ntfs-3g`, `testdisk`

## Lizenz

MIT – siehe [LICENSE](LICENSE).
