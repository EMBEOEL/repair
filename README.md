# Repair Tool

Analysiert und repariert **unleserliche Dateien** – Bilder, PDF, Video/Audio und ZIP/Office-Archive. Zudem können **USB-Sticks und Laufwerke** analysiert und deren Struktur (Partitionstabelle, Dateisysteme) repariert werden, inklusive **exFAT**. Auch **Festplatten-Images** (`.img`, `.dd`, `.raw`) funktionieren als Quelle, und mit **photorec** lassen sich gelöschte Dateien aus Geräten und Images zurückholen. Das **Original bleibt immer unverändert**: bei Dateien wird immer in eine Kopie (`datei_repaired.ext`) repariert, bei Geräten wird vor jedem Eingriff automatisch ein Backup der Partitionstabelle erstellt.

## Unterstützte Formate

| Kategorie | Formate | Reparaturverfahren |
|---|---|---|
| Bilder | JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF | Neu-Kodierung mit ImageMagick; Diagnose mit `pngcheck`/`jpeginfo` |
| PDF | PDF | `qpdf`; Fallback: Ghostscript |
| Video/Audio | MP4, MKV, MOV, AVI, WebM, MP3, FLAC, OGG, WAV, M4A | ffmpeg-Remux (Stream-Kopie), Fallback Neu-Kodierung |
| ZIP/Office | ZIP, DOCX, XLSX, PPTX, ODT, ODS, ODP, JAR, APK | `zip -FF` |
| USB-Stick/Laufwerk | Blockgeräte (`/dev/sdX`, `/dev/mmcblkX`, …) | Backup der Partitionstabelle; bei defekter Tabelle `gpart`, Dateisysteme mit `fsck` (FAT, exFAT, ext, NTFS) |
| Festplatten-Images | `.img`, `.dd`, `.raw`, `.dsk` | Analyse mit `sfdisk`; Reparatur per temporärem Loop-Gerät (`losetup`), als wäre es ein echtes Gerät |
| Ordner (Stapel) | beliebige Ordner, inkl. eingebundener Cloud-Laufwerke | Alle unterstützten Dateien im Stapel reparieren, pro Datei eine `*_repaired.*`-Kopie |
| Datenrettung | Geräte, Partitionen, Images | `photorec` durchsucht die Quelle lesend nach gelöschten/gelöschten Dateifragmenten |

> Ehrlicher Hinweis: Bei schwer physisch beschädigten Dateien (z. B. abgerissene Dateienden) kann meist nur ein Teil der Daten gerettet werden. Das Tool sagt dir ehrlich, was möglich ist.

## Installation

```bash
git clone https://github.com/EMBEOEL/repair.git
cd repair
./install.sh
```

Danach: **Anwendungsmenü → „Repair Tool"** (ohne `sudo` wird benutzerweit nach `~/.local` installiert, mit `sudo` systemweit). **Eigener Speicherort:** `./install.sh --dir ~/repair-app` – die App landet dann im gewählten Ordner, Menüeintrag und Update-Button funktionieren genauso. Deinstallation: `./install.sh --uninstall` (eigene Ordner wählbarer Installationen löscht es nicht – das bleibt dir überlassen).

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

# Festplatten-Image als Quelle:
repair-tool repair backup.img --analyze           # Analyse auch ohne Root
sudo repair-tool repair backup.img --yes          # Reparatur (per Loop-Gerät)

# Ordner im Stapel reparieren (auch Cloud-Laufwerke):
repair-tool repair ~/Bilder --analyze   # Zusammenfassung, was reparierbar ist
repair-tool repair ~/Bilder --yes       # alle Dateien reparieren
repair-tool repair ~/Bilder -r --yes    # Unterordner einbeziehen

# Datenrettung (gelöschte Dateien, nur lesend):
repair-tool carve /dev/sdb                # vom Stick
repair-tool carve backup.img --out ~/Rettung   # aus einem Image
```

In der GUI über **„🔌 USB-Stick / Laufwerk …"**, das Öffnen einer `.img`-Datei oder **„🧩 Datenrettung (photorec) …"**. Während einer Aktion zeigt die GUI unten den aktuellen Schritt und einen Fortschrittsbalken – bei der Datenrettung mit Prozentanzeige aus photorecs Sektorzähler.

## Ordner und Cloud-Laufwerke

- `repair-tool repair <ordner>` repariert **alle unterstützten Dateien eines Ordners** im Stapel – für jede Datei entsteht eine Kopie `*_repaired.*`, Originale bleiben unverändert. Ergebnisse bereits reparierter Dateien (`*_repaired.*`) werden übersprungen.
- Mit `-r`/`--recursive` werden **Unterordner** einbezogen; `--analyze` zeigt vorher eine Zusammenfassung (Anzahl pro Kategorie).
- **Cloud-Laufwerke** funktionieren, sobald sie als Ordner ins Dateisystem eingebunden sind – z. B. GNOME Online Accounts (Google Drive/Nextcloud/Microsoft 365), der Dropbox-/Nextcloud-Desktop-Client oder ein `rclone mount`/`davfs2`. Im Datei-Dialog einfach den eingebundenen Ordner wählen.
- Ehrlicher Hinweis: Direkte Cloud-APIs (Anmeldung pro Anbieter) sind nicht eingebunden – das Tool arbeitet auf dem lokalen Dateisystem, synchronisierte Kopien landen automatisch wieder in der Cloud.

## USB-Sticks und Laufwerke

- **Analyse** (ohne Root eingeschränkt): Partitionstabelle (`sfdisk`), Partitionen (`lsblk`), Dateisysteme (`fsck` im Nur-Lese-Modus, mit Root).
- **Reparatur** braucht Root-Rechte (`sudo …`). Vor jedem Eingriff landen ein `sfdisk`-Dump und eine Sicherheitskopie der ersten Sektoren in `~/repair-tool-backups/`.
- Ist die Partitionstabelle defekt, versucht `gpart`, die Partitionen heuristisch wiederzufinden und die Tabelle neu zu schreiben. Danach werden die Dateisysteme mit `fsck.fat` (FAT), `fsck.exfat` (exFAT), `e2fsck` (ext) bzw. `ntfsfix` (NTFS) repariert.
- Eingebundene Partitionen werden vorher automatisch ausgehängt.
- **Festplatten-Images** werden für Analyse/Reparatur temporär als Loop-Gerät eingebunden (`losetup -P`) – Backups landen dann unter dem Namen der Image-Datei.
- Wenn nichts automatisch geht: `testdisk` (interaktiv) rettet oft noch mehr – `sudo apt install testdisk`.

## Datenrettung (photorec)

`repair-tool carve <quelle>` lässt **photorec** die Quelle nur lesend nach wiederherstellbaren Dateien durchsuchen – das funktioniert auch, wenn die Partitionstabelle oder das Dateisystem kaputt ist. Gefundene Dateien landen (ohne Originalnamen, sortiert nach Typ) in `~/repair-tool-recovered/recup_dir.*` bzw. im mit `--out` angegebenen Ordner.

> Hinweis zu **Recuva**: Recuva ist Windows-Proprietärsoftware und lässt sich hier nicht einbinden. Für gelöschte Dateien auf NTFS gibt es als Open-Source-Alternative `ntfsundelete` (Paket `ntfs-3g`); für alles andere sind `photorec` und `testdisk` die passenden Werkzeuge.

Benötigte Hilfswerkzeuge (ImageMagick, qpdf, ffmpeg, zip) werden auf Wunsch direkt nachinstalliert.

## Voraussetzungen

- Python 3 mit `tkinter` für die GUI (`sudo apt install python3-tk`)
- Je nach Dateityp: `imagemagick`, `qpdf`, `ffmpeg`, `zip` (werden auf Wunsch automatisch installiert)
- Für USB-Sticks/Laufwerke: `fdisk` (`sfdisk`), `dosfstools`, `e2fsprogs`, `exfatprogs`, optional `gpart`, `ntfs-3g`, `testdisk` (enthält photorec)

## Lizenz

MIT – siehe [LICENSE](LICENSE).
