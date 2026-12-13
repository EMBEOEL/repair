#!/usr/bin/env python3
"""Repair Tool – unleserliche Dateien analysieren und reparieren.

Unterstützt: Bilder (JPEG, PNG, GIF, BMP, TIFF, WebP, HEIC, AVIF),
PDF, Video/Audio und ZIP/Office-Archive.
Das Original bleibt dabei immer unverändert – repariert wird in eine Kopie.
"""

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
VERSION = "1.0.0"

IMAGE_EXTS = {"jpg", "jpeg", "jfif", "png", "gif", "bmp", "tif", "tiff", "webp", "heic", "avif"}
MEDIA_EXTS = {"mp4", "mkv", "mov", "avi", "webm", "mp3", "flac", "ogg", "wav", "m4a", "aac"}
ZIP_EXTS = {"zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "jar", "apk"}
PDF_EXTS = {"pdf"}

CATEGORY_LABEL = {
    "image": "Bild",
    "pdf": "PDF-Dokument",
    "media": "Video/Audio",
    "zip": "ZIP/Office-Archiv",
}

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
    mime, _ = file_info(path)
    category = detect_category(path, mime)
    if not category:
        emit("✘ Kein unterstütztes Format erkannt.")
        return 1, None
    emit(f"Kategorie: {CATEGORY_LABEL[category]} – {mime or 'anhand der Dateiendung'}")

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
                [magick, str(path), str(out)], capture_output=True, text=True
            )
            if result.returncode != 0 and (result.stderr or "").strip():
                emit("  " + result.stderr.strip().splitlines()[-1][:400])
        elif category == "pdf":
            emit("→ PDF wird mit qpdf repariert …")
            result = subprocess.run(
                ["qpdf", str(path), str(out)], capture_output=True, text=True
            )
            if result.returncode != 0 and shutil.which("gs"):
                emit("→ qpdf fehlgeschlagen – Versuch mit Ghostscript …")
                result = subprocess.run(
                    ["gs", "-o", str(out), "-sDEVICE=pdfwrite", "-dBATCH", "-dNOPAUSE",
                     "-dQUIET", str(path)],
                    capture_output=True, text=True,
                )
        elif category == "media":
            emit("→ Container wird mit ffmpeg neu geschrieben (Stream-Kopie) …")
            result = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-c", "copy", str(out)],
                capture_output=True, text=True,
            )
            if result.returncode != 0:
                emit("→ Stream-Kopie fehlgeschlagen – Versuch mit Neu-Kodierung …")
                result = subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-i", str(path), str(out)],
                    capture_output=True, text=True,
                )
        else:
            emit("→ Archiv wird mit zip -FF repariert …")
            result = subprocess.run(
                ["zip", "-FF", str(path), "--out", str(out)],
                capture_output=True, text=True,
            )
    except OSError as error:
        emit(f"✘ Werkzeug konnte nicht gestartet werden: {error}")
        return 1, None

    if out.exists() and out.stat().st_size > 0:
        emit(f"✔ Reparierte Datei erstellt: {out}")
        emit(f"  Größe: {out.stat().st_size:,} Bytes".replace(",", "."))
        emit("  Bitte Ergebnis öffnen und prüfen – bei schweren Schäden")
        emit("  kann nur ein Teil der Daten gerettet werden.")
        return 0, out
    emit("✘ Reparatur nicht erfolgreich – Original wurde nicht verändert.")
    return 1, None


def cli(argv) -> int:
    parser = argparse.ArgumentParser(
        prog="repair-tool",
        description="Repair Tool – unleserliche Dateien analysieren und reparieren.",
    )
    parser.add_argument("--version", action="version", version=f"Repair Tool {VERSION}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="Grafische Oberfläche starten")
    p_repair = sub.add_parser("repair", help="Datei analysieren und reparieren")
    p_repair.add_argument("file", help="Zu untersuchende Datei")
    p_repair.add_argument("--out", default=None, help="Zielordner für die reparierte Kopie")
    p_repair.add_argument("--analyze", action="store_true",
                          help="Nur analysieren, nichts schreiben")
    p_repair.add_argument("--yes", action="store_true",
                          help="Rückfragen automatisch bestätigen")
    args = parser.parse_args(argv)

    if args.command == "repair":
        path = Path(args.file).expanduser()
        if not path.is_file():
            print(f"✘ Datei nicht gefunden: {path}")
            return 1
        for line in analyze(path):
            print(line)
        if args.analyze:
            return 0
        code, _ = repair(path, args.out, assume_yes=args.yes)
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
            self.current_file = None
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

            body = ttk.Frame(root, padding=(10, 0, 10, 5))
            body.pack(fill="both", expand=True)

            panel = ttk.Frame(body)
            panel.pack(side="left", fill="y", padx=(0, 10))
            self.choose_button = ttk.Button(
                panel, text="📂 Datei wählen …", width=34, command=self.choose_file
            )
            self.choose_button.pack(fill="x", pady=(0, 6))
            self.file_var = tk.StringVar(value="Keine Datei ausgewählt")
            ttk.Label(panel, textvariable=self.file_var, wraplength=250,
                      foreground="#555555").pack(anchor="w", pady=(0, 10))
            self.repair_button = ttk.Button(
                panel, text="🔧 Reparieren", width=34, state="disabled",
                command=lambda: self.start(False),
            )
            self.repair_button.pack(fill="x", pady=2)
            self.open_button = ttk.Button(
                panel, text="📁 Ergebnisordner öffnen", width=34, state="disabled",
                command=self.open_result,
            )
            self.open_button.pack(fill="x", pady=2)
            self.action_buttons = [self.choose_button, self.repair_button, self.update_button]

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
            self.status_var.set(status)

        def choose_file(self):
            path = filedialog.askopenfilename(
                title="Zu reparierende Datei auswählen", parent=self.root
            )
            if not path:
                return
            self.current_file = Path(path)
            self.result_file = None
            self.open_button.configure(state="disabled")
            self.file_var.set(path)
            self.repair_button.configure(state="normal")
            self.start(analyze_only=True)

        def start(self, analyze_only):
            if self.proc and self.proc.poll() is None:
                messagebox.showwarning("Läuft bereits", "Es läuft bereits eine Aktion.")
                return
            steps = []
            if analyze_only:
                steps.append([sys.executable, str(script), "repair",
                              str(self.current_file), "--analyze"])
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
                    steps.append([sudo, "apt-get", "install", "-y", package])
                steps.append([sys.executable, str(script), "repair",
                              str(self.current_file), "--yes"])
            self.running_analyze = analyze_only
            self.set_busy(True, "Läuft …")
            self.log("\n" + "─" * 56 + "\n")
            threading.Thread(target=self.worker, args=(steps,), daemon=True).start()

        def missing_package(self, path):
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
            for step in steps:
                self.proc = subprocess.Popen(
                    step, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1,
                )
                for line in self.proc.stdout:
                    self.queue.put(line)
                code = self.proc.wait()
                if code != 0:
                    self.queue.put(f"\n(Schritt beendet mit Exit-Code {code})\n")
                    failed = True
                    break
            self.queue.put(("DONE", failed))

        def poll(self):
            try:
                while True:
                    item = self.queue.get_nowait()
                    if isinstance(item, tuple):
                        tag, value = item
                        if tag == "DONE":
                            self.finish(value)
                        elif tag == "UPDATE_DONE":
                            self.finish_update(value)
                    else:
                        self.log(item)
            except queue.Empty:
                pass
            self.root.after(100, self.poll)

        def finish(self, failed):
            if failed:
                self.status_var.set("Fehler – Details im Protokoll")
            elif self.running_analyze:
                self.status_var.set("Analyse abgeschlossen")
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
                opener = shutil.which("xdg-open")
                if opener:
                    subprocess.Popen([opener, str(self.result_file.parent)])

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
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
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
                self.proc.terminate()
            self.root.destroy()

    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) <= 1:
        run_gui()
        sys.exit(0)
    sys.exit(cli(sys.argv[1:]))
