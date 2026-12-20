#!/usr/bin/env python3
"""Repair Tool – unleserliche Dateien analysieren und reparieren.

Unterstützt: Bilder (JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF),
PDF, Video/Audio und ZIP/Office-Archive – einzeln oder als ganzer Ordner
(auch eingebundene Cloud-Laufwerke) – sowie USB-Sticks, Laufwerke
(Partitionstabelle und Dateisysteme, auch exFAT) und Festplatten-Images
(.img, .dd, .raw). Datenrettung mit photorec (`carve`).
Das Original bleibt dabei immer unverändert – repariert wird in eine Kopie,
bei Geräten wird vor jedem Eingriff ein Backup der Partitionstabelle erstellt.
"""

import argparse
import argparse
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
VERSION = "1.4.3"

IMAGE_EXTS = {"jpg", "jpeg", "jfif", "png", "gif", "bmp", "tif", "tiff", "webp", "heic", "avif"}
MEDIA_EXTS = {"mp4", "mkv", "mov", "avi", "webm", "mp3", "flac", "ogg", "wav", "m4a", "aac"}
ZIP_EXTS = {"zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "jar", "apk"}
PDF_EXTS = {"pdf"}

CATEGORY_LABEL = {
    "image": "Bild",
    "pdf": "PDF-Dokument",
    "media": "Video/Audio",
    "zip": "ZIP/Office-Archiv",
    "device": "USB-Stick/Laufwerk",
}

DEVICE_PACKAGES = {
    "sfdisk": "fdisk",
    "fsck.fat": "dosfstools",
    "e2fsck": "e2fsprogs",
    "fsck.exfat": "exfatprogs",
    "ntfsfix": "ntfs-3g",
    "gpart": "gpart",
    "testdisk": "testdisk",
}

DISK_IMAGE_EXTS = {"img", "dd", "raw", "dsk"}

FAT_TYPES = {"vfat", "fat", "fat12", "fat16", "fat32", "msdos"}


def is_block_device(path: Path) -> bool:
    try:
        return stat.S_ISBLK(os.stat(path).st_mode)
    except OSError:
        return False


def is_disk_image(path: Path) -> bool:
    return path.is_file() and path.suffix.lower().lstrip(".") in DISK_IMAGE_EXTS


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b[()][0-9A-B]|\x1b[=>]|[\x00-\x08\x0b-\x1f]")
SECTOR_RE = re.compile(r"Reading sector\s+(\d+)/(\d+)")


def sanitize_output(line: str):
    """Entfernt Terminal-Steuerzeichen (z. B. von photorec) aus einer Zeile."""
    return ANSI_RE.sub("", line)


def progress_from_output(line: str):
    """Liefert den Fortschritt in Prozent (photorec-Sektor oder [NN%]-Zeile)."""
    percent_match = PERCENT_RE.match(line)
    if percent_match:
        return float(percent_match.group(1))
    match = SECTOR_RE.search(line)
    if not match:
        return None
    done, total = int(match.group(1)), int(match.group(2))
    if total <= 0:
        return None
    return min(100.0, 100.0 * done / total)


FOLDER_RE = re.compile(r"^\[(\d+)/(\d+)\]\s+(.*)")
PERCENT_RE = re.compile(r"^\[(\d{1,3})\s?%\]")


def detect_category_fast(path: Path):
    """Erkennt das Format aus den ersten Bytes – ohne Subprozess.

    Rückfallebene für mehrdeutige Formate (z. B. BMP) ist `file`.
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(32)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image"
    if head[:4] == b"RIFF":
        if head[8:12] == b"WEBP":
            return "image"
        if head[8:12] in (b"AVI ", b"WAVE"):
            return "media"
    if head[4:8] == b"ftyp":
        if head[8:12] in (b"avif", b"avis", b"heic", b"heix", b"heim",
                          b"heis", b"hevc", b"hevx", b"mif1", b"msf1"):
            return "image"
        return "media"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    if head.startswith((b"fLaC", b"OggS", b"ID3", b"\x1aE\xdf\xa3")):
        return "media"
    if len(head) >= 2 and head[0:1] == b"\xff" and head[1:2] >= b"\xe0" \
            and head[1:2] <= b"\xef":
        return "media"
    return None


def category_of(path: Path):
    category = detect_category_fast(path)
    if category:
        return category
    mime, _ = file_info(path)
    return detect_category(path, mime)


def iter_supported_files(folder: Path, recursive: bool = False):
    """Liefert reparierbare Dateien eines Ordners (überspringt Ergebnisse
    vorheriger Reparaturen und Festplatten-Images)."""
    pattern = "**/*" if recursive else "*"
    for path in sorted(folder.glob(pattern)):
        if not path.is_file() or path.is_symlink():
            continue
        if "_repaired" in path.stem:
            continue
        if is_disk_image(path):
            continue
        if category_of(path):
            yield path


def analyze_folder(folder: Path, recursive: bool = False):
    """Fasst zusammen, welche Dateien in einem Ordner reparierbar sind."""
    lines = []
    lines.append(f"Ordner: {folder}")
    files = list(iter_supported_files(folder, recursive))
    scope = "inkl. Unterordner" if recursive else "ohne Unterordner"
    lines.append(f"Unterstützte Dateien: {len(files)} ({scope})")
    counts = {}
    for path in files:
        category = category_of(path)
        counts[category] = counts.get(category, 0) + 1
    for cat in sorted(counts):
        lines.append(f"  - {CATEGORY_LABEL[cat]}: {counts[cat]}")
    images = sum(1 for _ in folder.glob("**/*" if recursive else "*")
                 if _.is_file() and is_disk_image(_))
    if images:
        lines.append(f"  - Festplatten-Images: {images} (bitte einzeln über den")
        lines.append("    Geräte-/Image-Modus reparieren, nicht im Stapel)")
    shown = files[:15]
    for path in shown:
        lines.append(f"  • {path.name}")
    if len(files) > len(shown):
        lines.append(f"  … und {len(files) - len(shown)} weitere")
    if not files:
        lines.append("⚠ Keine unterstützten Dateien gefunden.")
        lines.append("  Unterstützt: Bilder, PDF, Video/Audio, ZIP/Office-Archive.")
    lines.append("✔ Analyse abgeschlossen – die Reparatur erstellt pro Datei eine")
    lines.append("  Kopie *_repaired.* neben dem Original.")
    return lines


def repair_folder(folder: Path, out_dir=None, recursive: bool = False,
                  assume_yes: bool = False, emit=print):
    """Repariert alle unterstützten Dateien eines Ordners im Stapel.
    Gibt (exit_code, zielordner) zurück."""
    files = list(iter_supported_files(folder, recursive))
    if not files:
        emit("✘ Keine unterstützten Dateien im Ordner gefunden.")
        return 1, None
    missing = set()
    for path in files:
        tool, package = tool_for(category_of(path))
        tool_bin = magick_bin() if tool == "magick" else shutil.which(tool)
        if not tool_bin:
            missing.add(package)
    if missing:
        emit(f"⚠ Fehlende Werkzeuge (Pakete): {', '.join(sorted(missing))}")
        if not assume_yes and ask("  Jetzt mit sudo installieren? [j/N] "):
            subprocess.run(["sudo", "apt-get", "install", "-y", *sorted(missing)])
        else:
            emit(f"  Nachholen mit: sudo apt install {' '.join(sorted(missing))}")
    if not assume_yes:
        emit(f"⚠ Es werden {len(files)} Dateien repariert; für jede entsteht eine")
        emit("  Kopie *_repaired.* – die Originale bleiben unverändert.")
        if not ask("  Fortfahren? [j/N] "):
            emit("Abgebrochen – es wurde nichts verändert.")
            return 1, None
    repaired = failed = 0
    total = len(files)
    for index, path in enumerate(files, 1):
        emit(f"[{index}/{total}] {path.name} ({CATEGORY_LABEL[category_of(path)]}) …")
        code, _ = repair(path, out_dir, assume_yes=True, emit=emit)
        if code == 0:
            repaired += 1
        else:
            failed += 1
    emit(f"→ Zusammenfassung: {repaired}/{total} repariert, {failed} fehlgeschlagen.")
    target_dir = Path(out_dir).expanduser() if out_dir else folder
    if repaired:
        emit(f"✔ Reparierte Kopien liegen in {target_dir}.")
        return 0, target_dir
    emit("✘ Keine Datei konnte repariert werden.")
    return 1, target_dir


def device_partitions(dev: Path):
    try:
        result = subprocess.run(
            ["lsblk", "-J", "-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,TYPE", str(dev)],
            capture_output=True, text=True,
        )
        data = json.loads(result.stdout or "{}")
    except (OSError, ValueError):
        return []
    partitions = []
    for item in data.get("blockdevices", []) or []:
        for child in item.get("children", []) or []:
            if child.get("type") not in (None, "part"):
                continue
            partitions.append({
                "name": child.get("name", "") or "",
                "size": child.get("size") or "?",
                "fstype": child.get("fstype") or "",
                "label": child.get("label") or "",
                "mount": child.get("mountpoint") or "",
            })
    return partitions


def device_partitions_wait(dev: Path, attempts: int = 5, delay: float = 0.4):
    """device_partitions mit Wiederholung – nach partprobe/losetup kann der
    Kernel die Partitionen kurzzeitig noch nicht liefern."""
    partitions = []
    for _ in range(attempts):
        partitions = device_partitions(dev)
        if partitions:
            return partitions
        time.sleep(delay)
    return partitions


def mounted_mountpoints(dev: Path):
    targets = []
    prefix = f"/dev/{dev.name}"
    try:
        with open("/proc/mounts", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) >= 2 and fields[0].startswith(prefix):
                    targets.append(
                        fields[1].replace("\\040", " ").replace("\\011", "\t")
                    )
    except OSError:
        pass
    return targets


def fsck_command(fstype: str, part_path: str, read_only: bool):
    fstype = fstype.lower()
    if fstype in FAT_TYPES:
        return ["fsck.fat", "-n" if read_only else "-y", part_path] \
            if shutil.which("fsck.fat") else None
    if fstype.startswith("ext"):
        return ["e2fsck", "-n" if read_only else "-fy", part_path] \
            if shutil.which("e2fsck") else None
    if fstype == "exfat":
        return None if read_only \
            else (["fsck.exfat", "-y", part_path] if shutil.which("fsck.exfat") else None)
    if fstype == "ntfs":
        return ["ntfsfix", "-n" if read_only else "-d", part_path] \
            if shutil.which("ntfsfix") else None
    return None


def attach_image(image: Path):
    """Bindet ein Festplatten-Image als Loop-Gerät ein (Partitionen inklusive)."""
    result = subprocess.run(["losetup", "-f", "--show", "-P", str(image)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def detach_image(loop: str):
    subprocess.run(["losetup", "-d", loop], capture_output=True, text=True)


def parse_sfdisk_dump(text: str):
    partitions = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("/") or ":" not in line:
            continue
        name, _, rest = line.partition(":")
        fields = {}
        for field in rest.split(","):
            key, _, value = field.partition("=")
            fields[key.strip()] = value.strip()
        partitions.append({
            "name": name.strip(),
            "start": fields.get("start", "?"),
            "size": fields.get("size", "?"),
            "type": fields.get("type", "?"),
        })
    return partitions


def device_tool_lines():
    present = sorted(name for name in DEVICE_PACKAGES if shutil.which(name))
    missing = sorted(name for name in DEVICE_PACKAGES if not shutil.which(name))
    lines = ["Werkzeuge vorhanden: " + (", ".join(present) if present else "keine")]
    if missing:
        lines.append(f"Werkzeuge fehlen: {', '.join(missing)}")
        lines.append(f"  Nachinstallieren: sudo apt install {' '.join(DEVICE_PACKAGES[m] for m in missing)}")
    return lines


def analyze_device(dev: Path, label: str = None):
    """Untersucht ein Blockgerät und gibt Berichtszeilen zurück."""
    lines = []
    root = os.geteuid() == 0
    shown = label or str(dev)
    lines.append(f"Gerät: {shown}")
    size_out = subprocess.run(
        ["lsblk", "-b", "-d", "-n", "-o", "SIZE", str(dev)],
        capture_output=True, text=True,
    ).stdout.strip()
    if size_out.isdigit():
        lines.append(f"Größe: {int(size_out):,} Bytes".replace(",", "."))
    model = subprocess.run(
        ["lsblk", "-d", "-n", "-o", "MODEL", str(dev)],
        capture_output=True, text=True,
    ).stdout.strip()
    if model:
        lines.append(f"Modell: {model}")

    table_ok = False
    if shutil.which("sfdisk"):
        result = subprocess.run(["sfdisk", "-d", str(dev)],
                                capture_output=True, text=True)
        table_ok = result.returncode == 0
        if table_ok:
            lines.append("Partitionstabelle: lesbar (sfdisk)")
        else:
            reason = ((result.stderr or "") + (result.stdout or "")).strip()
            lines.append("Partitionstabelle: FEHLER / nicht lesbar")
            if reason:
                lines.append("  " + reason.splitlines()[0][:400])
            if not root and "permission" in reason.lower():
                lines.append("  (Ohne Root-Rechte eingeschränkt – für eine vollständige")
                lines.append(f"   Analyse: sudo repair-tool repair {shown} --analyze)")
    else:
        lines.append("⚠ sfdisk fehlt (Paket 'fdisk') – Partitionstabelle nicht prüfbar.")

    partitions = device_partitions_wait(dev)
    lines.append(f"Partitionen: {len(partitions)}")
    for part in partitions:
        parts = [f"/dev/{part['name']}", part["size"]]
        if part["fstype"]:
            parts.append(part["fstype"])
        if part["label"]:
            parts.append(f"„{part['label']}”")
        if part["mount"]:
            parts.append(f"eingebunden unter {part['mount']}")
        lines.append("  - " + ", ".join(parts))
    if not partitions and not table_ok:
        lines.append("⚠ Keine Partitionen und keine lesbare Partitionstabelle –")
        lines.append("  typisch für eine beschädigte Struktur. Ein Reparaturversuch")
        lines.append("  mit 'gpart' ist möglich (Reparatur-Modus).")

    if root:
        checked = 0
        for part in partitions:
            if not part["fstype"] or part["fstype"] == "swap" or part["mount"]:
                continue
            command = fsck_command(part["fstype"], f"/dev/{part['name']}", read_only=True)
            if not command:
                continue
            result = subprocess.run(command, capture_output=True, text=True)
            status = "OK" if result.returncode == 0 \
                else f"FEHLER (Code {result.returncode})"
            lines.append(f"  Dateisystem /dev/{part['name']}: {status}")
            checked += 1
        if not checked:
            lines.append("  Keine Dateisysteme prüfbar (eingebunden, swap oder unbekannt).")
    else:
        lines.append("⚠ Ohne Root-Rechte können Dateisysteme nur eingeschränkt geprüft werden.")

    lines.extend(device_tool_lines())
    lines.append("✔ Analyse abgeschlossen – Reparatur immer mit vorherigem Backup.")
    return lines


def analyze_image_file(image: Path):
    """Untersucht eine Festplatten-Image-Datei ohne Loop-Device (Nur-Lese-Analyse)."""
    lines = []
    lines.append(f"Festplatten-Image: {image}")
    size = image.stat().st_size
    lines.append(f"Größe: {size:,} Bytes".replace(",", "."))
    if not shutil.which("sfdisk"):
        lines.append("⚠ sfdisk fehlt (Paket 'fdisk') – Partitionstabelle nicht prüfbar.")
        lines.extend(device_tool_lines())
        return lines
    result = subprocess.run(["sfdisk", "-d", str(image)],
                            capture_output=True, text=True)
    if result.returncode == 0:
        lines.append("Partitionstabelle: lesbar (sfdisk)")
        partitions = parse_sfdisk_dump(result.stdout)
        lines.append(f"Partitionen: {len(partitions)}")
        for part in partitions:
            lines.append(f"  - {part['name']}: Start Sektor {part['start']}, "
                         f"{part['size']} Sektoren, Typ {part['type']}")
        lines.append("✔ Für Dateisystem-Prüfung und Reparatur im Image wird Root")
        lines.append("  benötigt (das Image wird dann temporär per Loop-Device")
        lines.append("  eingebunden: sudo repair-tool repair <image> --yes).")
    else:
        reason = ((result.stderr or "") + (result.stdout or "")).strip()
        lines.append("Partitionstabelle: FEHLER / nicht lesbar")
        if reason:
            lines.append("  " + reason.splitlines()[0][:400])
        lines.append("⚠ Bei einem beschädigten Image ist eine Reparatur über ein")
        lines.append("  Loop-Gerät möglich (Root vorausgesetzt) – oder ein Reparatur-")
        lines.append("  versuch der Partitionstabelle mit 'gpart' im Reparatur-Modus.")
    lines.extend(device_tool_lines())
    lines.append("✔ Analyse abgeschlossen – die Datei wurde nicht verändert.")
    return lines


def device_size_bytes(path: Path) -> int:
    """Größe eines Blockgeräts oder Images in Bytes."""
    result = subprocess.run(["blockdev", "--getsize64", str(path)],
                            capture_output=True, text=True)
    if result.returncode == 0 and (result.stdout or "").strip().isdigit():
        return int(result.stdout.strip())
    try:
        return path.stat().st_size
    except OSError:
        return 0


def scanned_bytes(pid: int) -> int:
    """Bytes, die ein Prozess insgesamt gelesen hat (/proc/<pid>/io, rchar)."""
    try:
        with open(f"/proc/{pid}/io", "r") as handle:
            for line in handle:
                if line.startswith("rchar:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def run_with_progress(command, total_bytes: int, label: str, emit=print):
    """Führt einen Befehl aus, streamt seine Ausgabe und meldet den
    Lesefortschritt in Prozent (für die Fortschrittsleiste der GUI).
    Gibt (exit_code, gesammelte_ausgabe) zurück."""
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    collected = []
    stop = threading.Event()

    def monitor():
        last_percent = 0.0
        last_report = 0.0
        while not stop.wait(1.0):
            if process.poll() is not None:
                break
            done = scanned_bytes(process.pid)
            if total_bytes <= 0 or done <= 0:
                continue
            percent = min(99.0, 100.0 * done / total_bytes)
            now = time.time()
            if percent - last_percent >= 2.0 or now - last_report >= 10.0:
                done_mb = done / (1024 * 1024)
                total_mb = total_bytes / (1024 * 1024)
                emit(f"[{percent:.0f}%] {label}: {done_mb:,.0f} von "
                     f"{total_mb:,.0f} MB gelesen".replace(",", "."))
                last_percent = percent
                last_report = now

    threading.Thread(target=monitor, daemon=True).start()
    for line in process.stdout:
        text = line.rstrip()
        if text:
            emit(text)
            collected.append(text)
    process.wait()
    stop.set()
    return process.returncode, "\n".join(collected)


def repair_device(dev: Path, out_dir=None, assume_yes: bool = False, emit=print,
                  backup_name: str = None):
    """Repariert ein Blockgerät. Gibt (exit_code, backup_verzeichnis) zurück."""
    backup_name = backup_name or dev.name
    if os.geteuid() != 0:
        emit("✘ Die Gerätereparatur benötigt Root-Rechte (Partitionstabelle, fsck).")
        emit(f"  Bitte ausführen:  sudo repair-tool repair {dev} --yes")
        return 1, None

    mounted = mounted_mountpoints(dev)
    if mounted:
        emit(f"⚠ Eingebundene Partitionen: {', '.join(mounted)}")
        if not (assume_yes or ask("  Aushängen und fortfahren? [j/N] ")):
            emit("Abgebrochen – es wurde nichts verändert.")
            return 1, None
        for target in mounted:
            subprocess.run(["umount", target], capture_output=True, text=True)
        mounted = mounted_mountpoints(dev)
        if mounted:
            emit("✘ Gerät ist noch eingebunden – bitte zuerst aushängen.")
            return 1, None

    if not assume_yes:
        emit("⚠ ACHTUNG: Die Reparatur greift direkt auf das Gerät zu (Partitionstabelle,")
        emit("  Dateisysteme). Vorher wird ein Backup erstellt, dennoch können")
        emit("  Daten verloren gehen.")
        if not ask("  Wirklich fortfahren? [j/N] "):
            emit("Abgebrochen – es wurde nichts verändert.")
            return 1, None

    backup_dir = Path(out_dir).expanduser() if out_dir \
        else Path.home() / "repair-tool-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    emit(f"→ Backup nach {backup_dir} …")
    dump = backup_dir / f"{backup_name}-partitionstabelle.sfdisk"
    table_ok = False
    if shutil.which("sfdisk"):
        result = subprocess.run(["sfdisk", "-d", str(dev)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        dump.write_text(result.stdout or "")
        table_ok = result.returncode == 0
        if table_ok:
            emit(f"  ✔ sfdisk-Dump: {dump}")
        else:
            (backup_dir / f"{backup_name}-sfdisk-fehler.txt").write_text(
                (result.stderr or "") + (result.stdout or ""))
            emit(f"  ⚠ Tabelle nicht lesbar – Fehlerbericht: {backup_dir / (backup_name + '-sfdisk-fehler.txt')}")
    else:
        emit("  ⚠ sfdisk fehlt (Paket 'fdisk') – kein Tabellen-Dump möglich.")
    image = backup_dir / f"{backup_name}-erste-1mib.img"
    result = subprocess.run(
        ["dd", f"if={dev}", f"of={image}", "bs=1M", "count=1", "status=none"],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        emit(f"  ✔ Sicherheitskopie der ersten Sektoren: {image}")
    else:
        emit(f"  ⚠ Sicherheitskopie fehlgeschlagen: {(result.stderr or '').strip()[:200]}")
    emit("  (Damit lässt sich der Zustand vor der Reparatur wiederherstellen.)")

    repaired = False
    if table_ok:
        emit("→ Partitionstabelle lesbar – Tabelle neu einlesen (partprobe) …")
        subprocess.run(["partprobe", str(dev)], capture_output=True, text=True)
        subprocess.run(["udevadm", "settle"], capture_output=True, text=True)
    else:
        emit("→ Partitionstabelle defekt/unlesbar – Versuch mit gpart (Heuristik) …")
        if shutil.which("gpart"):
            emit("  gpart durchsucht jetzt das gesamte Gerät – je nach Größe")
            emit("  kann das sehr lange dauern; der Fortschritt wird angezeigt.")
            code, output = run_with_progress(
                ["gpart", str(dev)], device_size_bytes(dev), "gpart", emit=emit)
            found = [line.strip() for line in output.splitlines()
                     if "possible partition" in line.lower()
                     or line.strip().startswith("Primary partition")]
            if found:
                for line in found[:20]:
                    emit("  " + line)
                if assume_yes or ask("  Gefundene Partitionen auf das Gerät schreiben? [j/N] "):
                    result = subprocess.run(["gpart", "-W", str(dev), str(dev)],
                                            capture_output=True, text=True)
                    if result.returncode == 0:
                        emit("  ✔ Partitionstabelle neu geschrieben.")
                        repaired = True
                        table_ok = True
                        subprocess.run(["partprobe", str(dev)], capture_output=True, text=True)
                    else:
                        emit(f"  ✘ Schreiben fehlgeschlagen (Code {result.returncode}).")
            else:
                emit("  gpart hat keine Partitionen gefunden.")
        else:
            emit("  ⚠ gpart fehlt: sudo apt install gpart")
        if not repaired:
            emit("  Tipp: 'testdisk' (interaktiv) kann oft noch mehr retten:")
            emit(f"    sudo apt install testdisk && sudo testdisk {dev}")

    emit("→ Dateisysteme prüfen und reparieren …")
    for part in device_partitions_wait(dev):
        fstype = part["fstype"]
        if not fstype or fstype == "swap":
            continue
        part_path = f"/dev/{part['name']}"
        if part["mount"]:
            emit(f"  ⚠ {part_path} ist eingebunden – übersprungen.")
            continue
        command = fsck_command(fstype, part_path, read_only=False)
        if not command:
            tool = "ntfsfix" if fstype == "ntfs" else "fsck"
            emit(f"  – {part_path} ({fstype}): Werkzeug fehlt"
                 f" ({DEVICE_PACKAGES.get(tool, '?')}) – übersprungen.")
            continue
        emit(f"  → {part_path} ({fstype}) mit {command[0]} …")
        result = subprocess.run(command, capture_output=True, text=True)
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        last = output.splitlines()[-1][:200] if output else ""
        if result.returncode in (0, 1, 2):
            detail = f" – {last}" if last else ""
            emit(f"    ✔ {'OK' if result.returncode == 0 else 'Fehler korrigiert'}{detail}")
            repaired = True
        else:
            emit(f"    ✘ nicht reparierbar (Code {result.returncode})")
            if last:
                emit(f"      {last}")

    if repaired:
        emit(f"✔ Fertig – Backups liegen in {backup_dir}.")
        emit("  Gerät kurz aus- und wieder einstecken (oder partprobe ausführen),")
        emit("  dann prüfen, ob die Daten wieder sichtbar sind.")
        return 0, backup_dir
    emit("✘ Nichts konnte automatisch repariert werden.")
    emit(f"  Backups des ursprünglichen Zustands liegen in {backup_dir}.")
    emit("  Empfehlung: testdisk (interaktiv) ausprobieren.")
    return 1, backup_dir


def carve(src: Path, out_dir=None, assume_yes: bool = False, emit=print):
    """Sucht mit photorec nach wiederherstellbaren Dateien (nur lesend).

    Quelle: Gerät, Partition oder Festplatten-Image.
    Gibt (exit_code, zielverzeichnis) zurück.
    """
    if not shutil.which("photorec"):
        emit("✘ photorec fehlt – installieren mit: sudo apt install testdisk")
        return 1, None
    if not src.exists():
        emit(f"✘ Quelle nicht gefunden: {src}")
        return 1, None
    if is_block_device(src):
        if os.geteuid() != 0:
            emit("✘ photorec auf einem Gerät benötigt Root-Rechte.")
            emit(f"  Bitte ausführen:  sudo repair-tool carve {src} --yes")
            return 1, None
        mounted = mounted_mountpoints(src)
        if mounted:
            emit(f"⚠ Eingebundene Partitionen: {', '.join(mounted)}")
            if not (assume_yes or ask("  Aushängen und fortfahren? [j/N] ")):
                emit("Abgebrochen – es wurde nichts verändert.")
                return 1, None
            for target in mounted:
                subprocess.run(["umount", target], capture_output=True, text=True)
            if mounted_mountpoints(src):
                emit("✘ Gerät ist noch eingebunden – bitte zuerst aushängen.")
                return 1, None

    dest = Path(out_dir).expanduser() if out_dir \
        else Path.home() / "repair-tool-recovered"
    dest.mkdir(parents=True, exist_ok=True)
    emit(f"→ photorec durchsucht {src} nach wiederherstellbaren Dateien …")
    emit("  (Nur lesend – die Quelle wird nicht verändert. Das kann bei")
    emit("   großen Quellen längere Zeit dauern.)")
    emit(f"→ Gefundene Dateien landen in {dest} (Unterverzeichnisse recup_dir.*).")
    recovered_dirs = []
    result = None
    for commands in (["search"], ["wholespace", "search"],
                     ["fileopt,everything,enable", "search"]):
        result = subprocess.Popen(
            ["photorec", "/log", "/d", f"{dest}{os.sep}", "/cmd", str(src)]
            + commands,
            stdin=subprocess.PIPE,
        )
        try:
            code = result.wait()
        finally:
            if result.stdin and not result.stdin.closed:
                result.stdin.close()
        recovered_dirs = sorted(dest.glob("recup_dir*"))
        if recovered_dirs:
            break
        emit(f"  photorec-Modus „{','.join(commands)}” ohne Fund – nächster Versuch …")
    if code == 0 and recovered_dirs:
        total = sum(1 for _ in dest.rglob("*") if _.is_file())
        emit(f"✔ Datenrettung beendet – {total} Dateien in {dest}")
        emit("  Tipp: Gerettete Dateien haben keine Originalnamen – unter")
        emit("  recup_dir.* liegen sie sortiert nach Dateityp.")
        return 0, dest
    emit(f"✘ photorec wurde ohne Ergebnis beendet (Code {code}).")
    emit("  Für mehr Kontrolle (Dateitypen, einzelne Partitionen):")
    emit(f"    photorec {src}")
    return 1, dest

DEFAULT_SUFFIX = {"image": ".png", "pdf": ".pdf", "media": ".mp4", "zip": ".zip"}


def file_info(path: Path):
    """Liefert (mime, beschreibung) über das file-Kommando."""
    try:
        mime = subprocess.run(
            ["file", "-b", "--mime-type", str(path)], capture_output=True, text=True
        ).stdout.strip()
        desc = subprocess.run(
            ["file", "-b", str(path)], capture_output=True, text=True
        ).stdout.strip()
    except OSError:
        return "", ""
    return mime, desc


def detect_category(path: Path, mime: str) -> str:
    ext = path.suffix.lower().lstrip(".")
    if mime.startswith("image/"):
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith(("video/", "audio/")):
        return "media"
    if (
        mime == "application/zip"
        or mime == "application/x-zip-compressed"
        or mime.startswith("application/vnd.openxml")
        or mime.startswith("application/vnd.ms-office")
        or mime.startswith("application/vnd.oasis.opendocument")
    ):
        return "zip"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in MEDIA_EXTS:
        return "media"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in ZIP_EXTS:
        return "zip"
    return ""


def tool_for(category: str):
    return {
        "image": ("magick", "imagemagick"),
        "pdf": ("qpdf", "qpdf"),
        "media": ("ffmpeg", "ffmpeg"),
        "zip": ("zip", "zip"),
    }[category]


def magick_bin():
    return shutil.which("magick") or shutil.which("convert")


def analyze(path: Path):
    """Untersucht die Datei und gibt Berichtszeilen zurück."""
    lines = []
    mime, desc = file_info(path)
    size = path.stat().st_size
    lines.append(f"Datei: {path}")
    lines.append(f"Größe: {size:,} Bytes".replace(",", "."))
    lines.append(f"Erkannt: {desc or mime or 'unbekannt'}")
    category = detect_category(path, mime)
    if not category:
        lines.append("⚠ Kein unterstütztes Format erkannt.")
        lines.append("  Unterstützt: Bilder (JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF),")
        lines.append("  PDF, Video/Audio und ZIP/Office-Archive.")
        return lines
    lines.append(f"Kategorie: {CATEGORY_LABEL[category]}")

    if category == "image" and mime == "image/png" and shutil.which("pngcheck"):
        result = subprocess.run(["pngcheck", "-v", str(path)], capture_output=True, text=True)
        status = "OK" if result.returncode == 0 else "FEHLER"
        lines.append(f"PNG-Prüfung: {status}")
        if result.returncode != 0 and (result.stdout or "").strip():
            lines.append("  " + result.stdout.strip()[:400])
    if category == "image" and mime == "image/jpeg" and shutil.which("jpeginfo"):
        result = subprocess.run(["jpeginfo", "-c", str(path)], capture_output=True, text=True)
        status = "OK" if result.returncode == 0 else "FEHLER"
        lines.append(f"JPEG-Prüfung: {status}")
        if result.returncode != 0 and ((result.stdout or "") + (result.stderr or "")).strip():
            lines.append("  " + ((result.stdout or "") + (result.stderr or "")).strip()[:400])
    if category == "zip":
        try:
            with zipfile.ZipFile(path) as archive:
                broken = archive.testzip()
                if broken is None:
                    lines.append("ZIP-Struktur: OK")
                else:
                    lines.append(f"ZIP-Struktur: FEHLER in {broken}")
        except zipfile.BadZipFile as error:
            lines.append(f"ZIP-Struktur: beschädigt ({error})")
        except OSError as error:
            lines.append(f"Lesefehler: {error}")
    if category == "media" and shutil.which("ffprobe"):
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", str(path)],
            capture_output=True, text=True,
        )
        status = "OK" if result.returncode == 0 else "FEHLER"
        lines.append(f"Container-Prüfung: {status}")
        if result.returncode != 0 and (result.stderr or "").strip():
            lines.append("  " + result.stderr.strip().splitlines()[0][:400])

    tool, package = tool_for(category)
    available = magick_bin() if tool == "magick" else shutil.which(tool)
    if available:
        lines.append("✔ Reparatur möglich – benötigte Werkzeuge vorhanden.")
    else:
        lines.append(f"⚠ Für die Reparatur wird das Paket '{package}' benötigt:")
        lines.append(f"  sudo apt install {package}")
    return lines


def ask(prompt: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(prompt).strip().lower() in ("j", "ja", "y", "yes")
    except EOFError:
        return False


def ensure_tool(tool: str, package: str, assume_yes: bool, emit=print) -> bool:
    if tool == "magick":
        if magick_bin():
            return True
    elif shutil.which(tool):
        return True
    emit(f"⚠ Benötigtes Werkzeug fehlt: {package}")
    if not assume_yes and ask("Jetzt mit sudo installieren? [j/N] "):
        subprocess.run(["sudo", "apt-get", "install", "-y", package])
        if tool == "magick":
            return bool(magick_bin())
        return bool(shutil.which(tool))
    emit(f"  Installation übersprungen. Nachholen mit: sudo apt install {package}")
    return False


def repair(path: Path, out_dir=None, assume_yes: bool = False, emit=print):
    """Repariert die Datei in eine Kopie. Gibt (exit_code, zielpfad) zurück."""
    category = detect_category_fast(path)
    mime = ""
    if not category:
        mime, _ = file_info(path)
        category = detect_category(path, mime)
    if not category:
        emit("✘ Kein unterstütztes Format erkannt.")
        return 1, None
    emit(f"Kategorie: {CATEGORY_LABEL[category]} – {mime or 'anhand der Signatur'}")

    tool, package = tool_for(category)
    if not ensure_tool(tool, package, assume_yes, emit):
        emit("✘ Reparatur ohne das Werkzeug nicht möglich.")
        return 1, None

    suffix = path.suffix.lower() or DEFAULT_SUFFIX[category]
    target_dir = Path(out_dir).expanduser() if out_dir else path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    out = target_dir / f"{path.stem}_repaired{suffix}"
    emit(f"Zieldatei: {out} (Original bleibt unverändert)")

    try:
        if category == "image":
            magick = magick_bin()
            emit("→ Bild wird neu kodiert …")
            result = subprocess.run(
                [magick, str(path), str(out)],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
            )
            if result.returncode != 0 and (result.stderr or "").strip():
                emit("  " + result.stderr.strip().splitlines()[-1][:400])
        elif category == "pdf":
            emit("→ PDF wird mit qpdf repariert …")
            result = subprocess.run(
                ["qpdf", str(path), str(out)],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
            )
            if result.returncode != 0 and shutil.which("gs"):
                emit("→ qpdf fehlgeschlagen – Versuch mit Ghostscript …")
                result = subprocess.run(
                    ["gs", "-o", str(out), "-sDEVICE=pdfwrite", "-dBATCH", "-dNOPAUSE",
                     "-dQUIET", str(path)],
                    capture_output=True, text=True, stdin=subprocess.DEVNULL,
                )
        elif category == "media":
            emit("→ Container wird mit ffmpeg neu geschrieben (Stream-Kopie) …")
            result = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-c", "copy", str(out)],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
            )
            if result.returncode != 0:
                emit("→ Stream-Kopie fehlgeschlagen – Versuch mit Neu-Kodierung …")
                result = subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-i", str(path), str(out)],
                    capture_output=True, text=True, stdin=subprocess.DEVNULL,
                )
        else:
            emit("→ Archiv wird mit zip -FF repariert …")
            result = subprocess.run(
                ["zip", "-FF", str(path), "--out", str(out)],
                capture_output=True, text=True, input="y\n" * 8,
            )
    except OSError as error:
        emit(f"✘ Werkzeug konnte nicht gestartet werden: {error}")
        return 1, None

    if not (out.exists() and out.stat().st_size > 0):
        emit("✘ Reparatur nicht erfolgreich – Original wurde nicht verändert.")
        return 1, None

    emit("→ Ergebnis wird geprüft …")
    if category == "image":
        check = subprocess.run(
            [magick, str(out), "null:"], capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
        )
    elif category == "pdf":
        check = subprocess.run(
            ["qpdf", "--check", str(out)], capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
        )
    elif category == "media":
        check = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(out), "-f", "null", "-"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
    else:
        check = subprocess.run(
            ["zip", "-T", str(out)], capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
        )
    if check.returncode != 0:
        out.unlink(missing_ok=True)
        emit("✘ Prüfung fehlgeschlagen: Die erzeugte Kopie ist nicht lesbar.")
        emit("  Kopie wurde entfernt – Original unverändert.")
        emit("  Tipp: Für stark beschädigte Dateien Photorec im Geräte-/Image-Modus")
        emit("  verwenden (stellt Inhalte per Signatur-Suche wieder her).")
        return 1, None

    emit(f"✔ Reparierte Datei erstellt und geprüft: {out}")
    emit(f"  Größe: {out.stat().st_size:,} Bytes".replace(",", "."))
    emit("  Bitte Ergebnis öffnen und prüfen – bei schweren Schäden")
    emit("  kann nur ein Teil der Daten gerettet werden.")
    return 0, out
    emit("✘ Reparatur nicht erfolgreich – Original wurde nicht verändert.")
    return 1, None


def cli(argv) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(
        prog="repair-tool",
        description="Repair Tool – unleserliche Dateien analysieren und reparieren.",
    )
    parser.add_argument("--version", action="version", version=f"Repair Tool {VERSION}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="Grafische Oberfläche starten")
    p_repair = sub.add_parser(
        "repair", help="Datei, Ordner oder Gerät analysieren und reparieren")
    p_repair.add_argument(
        "file", help="Zu untersuchende Datei, Ordner oder Gerät (z. B. /dev/sdb)")
    p_repair.add_argument("--out", default=None, help="Zielordner für die reparierte Kopie")
    p_repair.add_argument("-r", "--recursive", action="store_true",
                          help="Bei Ordnern Unterordner einbeziehen")
    p_repair.add_argument("--analyze", action="store_true",
                          help="Nur analysieren, nichts schreiben")
    p_repair.add_argument("--yes", action="store_true",
                          help="Rückfragen automatisch bestätigen")
    p_carve = sub.add_parser(
        "carve", help="Datenrettung: gelöschte Dateien mit photorec suchen")
    p_carve.add_argument("source",
                         help="Gerät, Partition oder Festplatten-Image (.img, .dd, .raw)")
    p_carve.add_argument("--out", default=None,
                         help="Zielordner für gerettete Dateien")
    p_carve.add_argument("--yes", action="store_true",
                         help="Rückfragen automatisch bestätigen")
    args = parser.parse_args(argv)

    if args.command == "repair":
        path = Path(args.file).expanduser()
        if path.is_dir():
            for line in analyze_folder(path, recursive=args.recursive):
                print(line)
            if args.analyze:
                return 0
            code, _ = repair_folder(path, args.out,
                                    recursive=args.recursive, assume_yes=args.yes)
            return code
        if is_block_device(path):
            for line in analyze_device(path):
                print(line)
            if args.analyze:
                return 0
            code, _ = repair_device(path, args.out, assume_yes=args.yes)
            return code
        if is_disk_image(path):
            loop = None
            try:
                if os.geteuid() == 0 and shutil.which("losetup"):
                    loop = attach_image(path)
                if loop:
                    for line in analyze_device(Path(loop), label=str(path)):
                        print(line)
                    if args.analyze:
                        return 0
                    code, _ = repair_device(Path(loop), args.out,
                                            assume_yes=args.yes, backup_name=path.name)
                    return code
                for line in analyze_image_file(path):
                    print(line)
                if args.analyze:
                    return 0
                print("✘ Die Reparatur eines Images benötigt Root-Rechte")
                print("  (das Image wird dazu temporär als Loop-Gerät eingebunden).")
                print(f"  Bitte ausführen:  sudo repair-tool repair {path} --yes")
                return 1
            finally:
                if loop:
                    detach_image(loop)
        if not path.is_file():
            print(f"✘ Datei nicht gefunden: {path}")
            return 1
        for line in analyze(path):
            print(line)
        if args.analyze:
            return 0
        code, _ = repair(path, args.out, assume_yes=args.yes)
        return code
    if args.command == "carve":
        path = Path(args.source).expanduser()
        code, _ = carve(path, args.out, assume_yes=args.yes)
        return code
    if args.command == "gui":
        run_gui()
        return 0
    parser.print_help()
    return 0


def run_gui():
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, ttk

    script = Path(__file__).resolve()

    class App:
        def __init__(self, root):
            self.root = root
            self.queue = queue.Queue()
            self.proc = None
            self.cancel_requested = False
            self.current_file = None
            self.is_device = False
            self.is_folder = False
            self.running_carve = False
            self.result_file = None

            root.title("Repair Tool – unleserliche Dateien reparieren")
            root.geometry("860x600")
            root.minsize(680, 440)
            root.protocol("WM_DELETE_WINDOW", self.on_close)

            header = ttk.Frame(root, padding=10)
            header.pack(fill="x")
            ttk.Label(header, text="Repair Tool", font=("Segoe UI", 16, "bold")).pack(side="left")
            self.update_button = ttk.Button(
                header, text="⟳ Aktualisieren", command=self.update_app
            )
            self.update_button.pack(side="right", padx=(0, 12))
            self.analyze_only = tk.BooleanVar(value=False)
            ttk.Checkbutton(
                header, text="Nur analysieren", variable=self.analyze_only
            ).pack(side="right")
            self.recursive_var = tk.BooleanVar(value=False)
            ttk.Checkbutton(
                header, text="Unterordner einbeziehen", variable=self.recursive_var
            ).pack(side="right")

            body = ttk.Frame(root, padding=(10, 0, 10, 5))
            body.pack(fill="both", expand=True)

            panel = ttk.Frame(body)
            panel.pack(side="left", fill="y", padx=(0, 10))
            self.choose_button = ttk.Button(
                panel, text="📂 Datei wählen …", width=34, command=self.choose_file
            )
            self.choose_button.pack(fill="x", pady=(0, 6))
            self.folder_button = ttk.Button(
                panel, text="🗂 Ordner wählen …", width=34,
                command=self.choose_folder,
            )
            self.folder_button.pack(fill="x", pady=(0, 6))
            self.device_button = ttk.Button(
                panel, text="🔌 USB-Stick / Laufwerk …", width=34,
                command=self.choose_device,
            )
            self.device_button.pack(fill="x", pady=(0, 6))
            self.file_var = tk.StringVar(value="Keine Datei ausgewählt")
            ttk.Label(panel, textvariable=self.file_var, wraplength=250,
                      foreground="#555555").pack(anchor="w", pady=(0, 10))
            self.repair_button = ttk.Button(
                panel, text="🔧 Reparieren", width=34, state="disabled",
                command=lambda: self.start(False),
            )
            self.repair_button.pack(fill="x", pady=2)
            self.carve_button = ttk.Button(
                panel, text="🧩 Datenrettung (photorec) …", width=34,
                state="disabled", command=self.start_carve,
            )
            self.carve_button.pack(fill="x", pady=2)
            self.open_button = ttk.Button(
                panel, text="📁 Ergebnisordner öffnen", width=34, state="disabled",
                command=self.open_result,
            )
            self.open_button.pack(fill="x", pady=2)
            self.action_buttons = [self.choose_button, self.folder_button,
                                   self.device_button, self.repair_button,
                                   self.carve_button, self.update_button]

            log_frame = ttk.LabelFrame(body, text="Protokoll", padding=5)
            log_frame.pack(side="right", fill="both", expand=True)
            self.log_text = scrolledtext.ScrolledText(
                log_frame, wrap="word", font=("DejaVu Sans Mono", 9),
                state="disabled", bg="#1e1e1e", fg="#d4d4d4",
            )
            self.log_text.pack(fill="both", expand=True)

            self.status_var = tk.StringVar(value="Bereit – Datei wählen")
            bottom = ttk.Frame(root)
            bottom.pack(fill="x", side="bottom")
            ttk.Label(bottom, textvariable=self.status_var, relief="sunken",
                      anchor="w", padding=(6, 3)).pack(side="left", fill="x",
                                                       expand=True, padx=(0, 8))
            self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=160)
            self.progress.pack(side="right", padx=(0, 8), pady=4)
            self.cancel_button = ttk.Button(
                bottom, text="⏹ Abbrechen", state="disabled", command=self.cancel
            )
            self.cancel_button.pack(side="right", padx=6, pady=4)
            ttk.Button(bottom, text="✕ Beenden", command=self.on_close).pack(
                side="right", padx=6, pady=4
            )

            self.log(f"Repair Tool v{VERSION} bereit.\n")
            root.after(100, self.poll)

        def log(self, text):
            self.log_text.configure(state="normal")
            self.log_text.insert("end", text)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        def set_busy(self, busy, status):
            state = "disabled" if busy else "normal"
            for button in self.action_buttons:
                button.configure(state=state)
            self.cancel_button.configure(state="normal" if busy else "disabled")
            if busy:
                self.cancel_requested = False
            self.status_var.set(status)
            if busy:
                self.progress.configure(mode="indeterminate", value=0)
                self.progress.start(12)
            else:
                self.progress.stop()
                self.progress.configure(value=0)

        def set_step(self, label, index, total):
            self.status_var.set(f"{label} ({index}/{total})")
            self.progress.stop()
            self.progress.configure(mode="indeterminate", value=0)
            self.progress.start(12)

        def set_progress(self, percent):
            self.progress.stop()
            self.progress.configure(mode="determinate", maximum=100,
                                    value=percent)

        def choose_file(self):
            path = filedialog.askopenfilename(
                title="Zu reparierende Datei auswählen", parent=self.root
            )
            if not path:
                return
            self.current_file = Path(path)
            self.is_device = is_disk_image(self.current_file)
            self.is_folder = False
            self.running_carve = False
            self.result_file = None
            self.open_button.configure(state="disabled")
            self.file_var.set(
                f"{path} (Festplatten-Image)" if self.is_device else path
            )
            self.repair_button.configure(state="normal")
            self.carve_button.configure(state="normal")
            self.start(analyze_only=True)

        def choose_folder(self):
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            path = filedialog.askdirectory(
                title="Ordner mit zu reparierenden Dateien auswählen "
                      "(auch eingebundene Cloud-Laufwerke)",
                parent=self.root,
            )
            if not path:
                return
            self.current_file = Path(path)
            self.is_device = False
            self.is_folder = True
            self.running_carve = False
            self.result_file = None
            self.open_button.configure(state="disabled")
            self.file_var.set(f"{path} (Ordner)")
            self.repair_button.configure(state="normal")
            self.carve_button.configure(state="disabled")
            self.start(analyze_only=True)

        def choose_device(self):
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            result = subprocess.run(
                ["lsblk", "-d", "-rno", "NAME,SIZE,TYPE,MODEL"],
                capture_output=True, text=True,
            )
            devices = []
            for line in (result.stdout or "").splitlines():
                parts = line.split(None, 3)
                if len(parts) >= 3 and parts[2] == "disk":
                    devices.append((parts[0], parts[1],
                                    parts[3] if len(parts) > 3 else ""))
            if not devices:
                messagebox.showinfo(
                    "Keine Laufwerke",
                    "Keine Platten oder USB-Sticks gefunden.\n"
                    "Falls das Gerät erst nach dem Start eingesteckt wurde,\n"
                    "bitte die Anwendung neu öffnen.",
                )
                return
            dialog = tk.Toplevel(self.root)
            dialog.title("USB-Stick / Laufwerk wählen")
            dialog.transient(self.root)
            dialog.grab_set()
            ttk.Label(
                dialog, text="Bitte Gerät auswählen (nur ganze Platten/Sticks):"
            ).pack(anchor="w", padx=10, pady=(10, 4))
            var = tk.StringVar(value=devices[0][0])
            for name, size, model in devices:
                ttk.Radiobutton(
                    dialog, text=f"/dev/{name}  ({size})  {model}",
                    value=name, variable=var,
                ).pack(anchor="w", padx=16, pady=1)
            ttk.Label(
                dialog, justify="left", wraplength=380, foreground="#aa0000",
                text="⚠ Die Reparatur greift direkt auf das Gerät zu.\n"
                     "Bitte genau prüfen, ob es der richtige Stick ist.",
            ).pack(anchor="w", padx=10, pady=8)

            def confirm():
                name = var.get()
                dialog.destroy()
                if name:
                    self.select_device(Path("/dev") / name)

            ttk.Button(dialog, text="Auswählen", command=confirm).pack(pady=(0, 10))

        def select_device(self, device):
            self.current_file = device
            self.is_device = True
            self.is_folder = False
            self.result_file = None
            self.open_button.configure(state="disabled")
            self.file_var.set(f"{device} (Gerät)")
            self.repair_button.configure(state="normal")
            self.carve_button.configure(state="normal")
            self.start(analyze_only=True)

        def device_backup_dir(self):
            return Path.home() / "repair-tool-backups"

        def recovered_dir(self):
            return Path.home() / "repair-tool-recovered"

        def privilege_helper(self):
            return shutil.which("pkexec") or shutil.which("sudo")

        def start_carve(self):
            if not self.current_file:
                messagebox.showinfo(
                    "Keine Quelle",
                    "Bitte zuerst eine Datei, ein Image oder ein Gerät wählen.",
                )
                return
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            dest = self.recovered_dir()
            command = [sys.executable, str(script), "carve",
                       str(self.current_file), "--out", str(dest), "--yes"]
            if self.is_device and is_block_device(self.current_file):
                if not messagebox.askyesno(
                    "Datenrettung",
                    f"photorec durchsucht {self.current_file} vollständig nach "
                    "wiederherstellbaren Dateien.\n\n"
                    f"Ergebnisse landen in {dest}.\n\nFortfahren?",
                ):
                    return
                privilege = self.privilege_helper()
                if not privilege:
                    messagebox.showerror(
                        "Fehler",
                        "Weder pkexec noch sudo verfügbar.\n\n"
                        "Bitte manuell im Terminal ausführen:\n\n"
                        f"sudo repair-tool carve {self.current_file}",
                    )
                    return
                command = [privilege] + command
            self.running_carve = True
            self.running_analyze = False
            self.set_busy(True, "Datenrettung läuft (photorec) …")
            self.log("\n" + "─" * 56 + "\n")
            threading.Thread(
                target=self.worker,
                args=([(f"Datenrettung (photorec): {self.current_file.name} …",
                        command)],),
                daemon=True,
            ).start()

        def start(self, analyze_only):
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            self.running_carve = False
            steps = []
            target_name = self.current_file.name if self.current_file else ""
            if analyze_only:
                command = [sys.executable, str(script), "repair",
                           str(self.current_file), "--analyze"]
                if self.is_folder and self.recursive_var.get():
                    command.append("-r")
                if self.is_device:
                    privilege = self.privilege_helper()
                    if privilege:
                        command = [privilege] + command
                steps.append((f"Analysiere {target_name} …", command))
            elif self.is_device:
                if not messagebox.askyesno(
                    "Gerät reparieren",
                    f"ACHTUNG\n\nAuf {self.current_file} wird direkt repariert "
                    "(Partitionstabelle und Dateisysteme).\n\n"
                    "Vorher wird automatisch ein Backup der Partitionstabelle nach\n"
                    f"{self.device_backup_dir()} erstellt.\n\n"
                    "Trotzdem können Daten verloren gehen. Fortfahren?",
                ):
                    return
                privilege = self.privilege_helper()
                if not privilege:
                    messagebox.showerror(
                        "Fehler",
                        "Weder pkexec noch sudo verfügbar.\n\n"
                        "Bitte manuell im Terminal ausführen:\n\n"
                        f"sudo repair-tool repair {self.current_file} --yes",
                    )
                    return
                steps.append((
                    f"Repariere Gerät {self.current_file} …",
                    [privilege, sys.executable, str(script), "repair",
                     str(self.current_file), "--yes",
                     "--out", str(self.device_backup_dir())],
                ))
            else:
                package = self.missing_package(self.current_file)
                if package:
                    if not messagebox.askyesno(
                        "Werkzeug installieren",
                        f"Für diesen Dateityp wird das Paket '{package}' benötigt.\n\n"
                        "Jetzt installieren?",
                    ):
                        return
                    sudo = shutil.which("pkexec") or shutil.which("sudo")
                    if not sudo:
                        messagebox.showerror(
                            "Fehler", "Weder pkexec noch sudo verfügbar – "
                            "bitte manuell installieren:\n\n"
                            f"sudo apt install {package}"
                        )
                        return
                    steps.append((f"Installiere {package} …",
                                  [sudo, "apt-get", "install", "-y", package]))
                folder_command = [sys.executable, str(script), "repair",
                                  str(self.current_file), "--yes"]
                if self.is_folder:
                    if self.recursive_var.get():
                        folder_command.append("-r")
                    steps.append((f"Repariere Ordner {target_name} …",
                                  folder_command))
                else:
                    steps.append((f"Repariere {target_name} …", folder_command))
            self.running_analyze = analyze_only
            self.set_busy(True, "Läuft …")
            self.log("\n" + "─" * 56 + "\n")
            threading.Thread(target=self.worker, args=(steps,), daemon=True).start()

        def missing_package(self, path):
            if is_block_device(path) or is_disk_image(path):
                for tool in ("sfdisk", "fsck.fat", "e2fsck"):
                    if not shutil.which(tool):
                        return DEVICE_PACKAGES[tool]
                return None
            if path.is_dir():
                for candidate in iter_supported_files(path, recursive=True):
                    tool, package = tool_for(category_of(candidate))
                    if tool == "magick":
                        if not magick_bin():
                            return package
                    elif not shutil.which(tool):
                        return package
                return None
            mime, _ = file_info(path)
            category = detect_category(path, mime)
            if not category:
                return None
            tool, package = tool_for(category)
            if tool == "magick":
                return None if magick_bin() else package
            return None if shutil.which(tool) else package

        def worker(self, steps):
            failed = False
            total = len(steps)
            for index, (label, step) in enumerate(steps, 1):
                self.queue.put(("STEP", label, index, total))
                self.proc = subprocess.Popen(
                    step, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, start_new_session=True,
                )
                for line in self.proc.stdout:
                    clean = sanitize_output(line)
                    if clean.strip():
                        self.queue.put(clean)
                    percent = progress_from_output(line)
                    if percent is not None:
                        self.queue.put(("PROGRESS", percent))
                        continue
                    folder_match = FOLDER_RE.match(clean.strip())
                    if folder_match:
                        self.queue.put((
                            "FOLDER",
                            int(folder_match.group(1)),
                            int(folder_match.group(2)),
                            folder_match.group(3),
                        ))
                code = self.proc.wait()
                if self.cancel_requested:
                    self.queue.put("\n⏹ Vorgang wurde abgebrochen.\n")
                    self.queue.put(("DONE", False))
                    return
                if code != 0:
                    self.queue.put(
                        f"\n(Schritt beendet mit Exit-Code {code})\n"
                    )
                    failed = True
                    break
            self.queue.put(("DONE", failed))

        def cancel(self):
            if not (self.proc and self.proc.poll() is None):
                return
            self.cancel_requested = True
            self.cancel_button.configure(state="disabled")
            self.status_var.set("Abbrechen …")
            self.log("\n⏹ Abbrechen angefordert – Vorgang wird beendet …\n")
            threading.Thread(target=self.cancel_worker, daemon=True).start()

        def kill_process_tree(self, sig):
            proc = self.proc
            if not proc:
                return
            try:
                pgid = os.getpgid(proc.pid)
            except (ProcessLookupError, OSError):
                pgid = None
            if pgid:
                try:
                    os.killpg(pgid, sig)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                return
            if pgid:
                helper = self.privilege_helper()
                if helper:
                    name = "KILL" if sig == signal.SIGKILL else "TERM"
                    subprocess.Popen(
                        [helper, "kill", "-s", name, str(-pgid)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )

        def cancel_worker(self):
            self.kill_process_tree(signal.SIGTERM)
            for _ in range(30):
                if not self.proc or self.proc.poll() is not None:
                    return
                time.sleep(0.2)
            self.kill_process_tree(signal.SIGKILL)

        def poll(self):
            try:
                while True:
                    item = self.queue.get_nowait()
                    if isinstance(item, tuple):
                        tag, value = item[0], item[1]
                        if tag == "DONE":
                            self.finish(value)
                        elif tag == "UPDATE_DONE":
                            self.finish_update(value)
                        elif tag == "STEP":
                            self.set_step(item[1], item[2], item[3])
                        elif tag == "PROGRESS":
                            self.set_progress(item[1])
                        elif tag == "FOLDER":
                            self.status_var.set(
                                f"Repariere {item[3]} ({item[1]}/{item[2]})"
                            )
                            self.set_progress(
                                100.0 * item[1] / item[2] if item[2] else 0
                            )
                    else:
                        self.log(item)
            except queue.Empty:
                pass
            self.root.after(100, self.poll)

        def finish(self, failed):
            if self.cancel_requested:
                self.status_var.set("⏹ Abgebrochen – Vorgang wurde beendet")
                self.set_busy(False, self.status_var.get())
                return
            if failed:
                self.status_var.set("Fehler – Details im Protokoll")
            elif self.running_analyze:
                self.status_var.set("Analyse abgeschlossen")
            elif self.running_carve:
                dest = self.recovered_dir()
                if dest.is_dir() and any(dest.iterdir()):
                    self.result_file = dest
                    self.open_button.configure(state="normal")
                    self.status_var.set(f"Datenrettung beendet – {dest}")
                else:
                    self.status_var.set("Beendet – keine Dateien gefunden")
            elif self.is_device:
                backup_dir = self.device_backup_dir()
                if backup_dir.is_dir() and any(backup_dir.iterdir()):
                    self.result_file = backup_dir
                    self.open_button.configure(state="normal")
                    self.status_var.set(f"Fertig – Backup in {backup_dir}")
                else:
                    self.status_var.set("Beendet – kein Backup erstellt")
            elif self.is_folder:
                self.result_file = self.current_file
                self.open_button.configure(state="normal")
                self.status_var.set(
                    f"Fertig – reparierte Kopien in {self.current_file}"
                )
            else:
                suffix = self.current_file.suffix.lower() or ""
                candidate = self.current_file.parent / (
                    f"{self.current_file.stem}_repaired{suffix}"
                )
                if candidate.exists():
                    self.result_file = candidate
                    self.open_button.configure(state="normal")
                    self.status_var.set(f"Fertig – {candidate.name}")
                else:
                    self.status_var.set("Beendet – keine Ausgabedatei erstellt")
            self.set_busy(False, self.status_var.get())

        def open_result(self):
            if self.result_file:
                target = self.result_file \
                    if (self.is_device or self.result_file.is_dir()) \
                    else self.result_file.parent
                opener = shutil.which("xdg-open")
                if opener:
                    subprocess.Popen([opener, str(target)])

        def update_app(self):
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            if not (script.parent / ".git").exists():
                messagebox.showinfo(
                    "Update nicht verfügbar",
                    "Diese Installation wurde ohne Git-Repository eingerichtet.\n"
                    "Bitte mit install.sh neu installieren.",
                )
                return
            git = shutil.which("git")
            if not git:
                messagebox.showerror("Git fehlt", "git wurde nicht gefunden.")
                return
            self.set_busy(True, "Suche nach Updates …")
            self.log("\n" + "─" * 56 + "\n$ git pull\n")
            threading.Thread(target=self.update_worker, daemon=True).start()

        def update_worker(self):
            self.proc = subprocess.Popen(
                ["git", "-C", str(script.parent), "pull", "--ff-only"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, start_new_session=True,
            )
            for line in self.proc.stdout:
                self.queue.put(line)
            code = self.proc.wait()
            self.queue.put(("UPDATE_DONE", code))

        def finish_update(self, code):
            if code == 0 and self.ask_restart():
                return
            status = "Update abgeschlossen" if code == 0 else "Update fehlgeschlagen"
            self.set_busy(False, status)

        def ask_restart(self):
            if not messagebox.askyesno(
                "Update abgeschlossen", "Repair Tool wurde aktualisiert.\n\n"
                "Jetzt neu starten?"
            ):
                return False
            import os
            self.root.destroy()
            os.execv(sys.executable, [sys.executable, str(script)])
            return True

        def on_close(self):
            if self.proc and self.proc.poll() is None:
                if not messagebox.askyesno(
                    "Läuft noch", "Eine Aktion läuft noch. Trotzdem beenden?"
                ):
                    return
                self.cancel_requested = True
                self.cancel_button.configure(state="disabled")
                self.kill_process_tree(signal.SIGTERM)
                for _ in range(25):
                    if self.proc.poll() is not None:
                        break
                    self.root.update()
                    time.sleep(0.2)
                if self.proc.poll() is None:
                    self.kill_process_tree(signal.SIGKILL)
            self.root.destroy()

    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) <= 1:
        run_gui()
        sys.exit(0)
    sys.exit(cli(sys.argv[1:]))
