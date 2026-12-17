#!/usr/bin/env bash
#
# install.sh – Repair Tool installieren, mit Anwendungsmenü-Eintrag
#
set -euo pipefail

REPO_URL="${REPAIR_TOOL_REPO_URL:-https://github.com/EMBEOEL/repair.git}"
NAME="repair-tool"
CUSTOM_DEST=""

if [[ ${EUID} -eq 0 ]]; then
  DEST="/usr/local/lib/${NAME}"
  BIN_DIR="/usr/local/bin"
  APP_DIR="/usr/local/share/applications"
  ICON_DIR="/usr/local/share/icons/hicolor/scalable/apps"
  MODE="systemweit"
else
  DEST="${HOME}/.local/share/${NAME}"
  BIN_DIR="${HOME}/.local/bin"
  APP_DIR="${HOME}/.local/share/applications"
  ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
  MODE="benutzerweit (ohne Root)"
fi

while (("$#")); do
  case "$1" in
    --dir)
      if (( $# < 2 )); then echo "--dir benötigt einen Pfad" >&2; exit 1; fi
      CUSTOM_DEST="$2"; shift 2 ;;
    --dir=*) CUSTOM_DEST="${1#*=}"; shift ;;
    *) break ;;
  esac
done

SRC="$(cd "$(dirname "$0")" && pwd)"

if [[ -n "${CUSTOM_DEST}" ]]; then
  DEST="${CUSTOM_DEST/#\~/$HOME}"
  mkdir -p "${DEST}"
  DEST="$(cd "${DEST}" && pwd)"
  MODE="benutzerweit, eigener Ordner: ${DEST}"
fi

detect_dest() {
  local wrapper="${BIN_DIR}/${NAME}-gui"
  if [[ -f "${wrapper}" ]]; then
    DEST=$(sed -n 's/^exec python3 "\(.*\)\/repair-tool.py".*/\1/p' "${wrapper}")
  fi
}

uninstall() {
  detect_dest
  rm -f "${BIN_DIR}/${NAME}" "${BIN_DIR}/${NAME}-gui" \
        "${APP_DIR}/${NAME}.desktop" "${ICON_DIR}/repair-tool.svg"
  if [[ -n "${DEST}" && -f "${DEST}/repair-tool.py" \
        && "${DEST}" == "${HOME}/.local/share/${NAME}" ]] \
     || [[ -n "${DEST}" && "${DEST}" == "/usr/local/lib/${NAME}" ]]; then
    rm -rf "${DEST}"
    echo "App-Ordner entfernt: ${DEST}"
  elif [[ -n "${DEST}" ]]; then
    echo "App-Ordner ${DEST} wurde NICHT gelöscht (eigener Ordner – bei Bedarf manuell entfernen)."
  fi
  update-desktop-database "${APP_DIR}" 2>/dev/null || true
  echo "Repair Tool wurde entfernt (Menüeintrag und Befehle)."
}

if [[ "${1:-}" == "--uninstall" || "${1:-}" == "-u" ]]; then
  uninstall
  exit 0
fi

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  cat <<EOF
install.sh – Repair Tool installieren

  ./install.sh                    Installation (systemweit mit sudo, sonst benutzerweit)
  ./install.sh --dir ~/repair     Installation in einen eigenen Ordner
  ./install.sh --uninstall        Deinstallation
EOF
  exit 0
fi

echo "==> Installation (${MODE})"
mkdir -p "${DEST}" "${BIN_DIR}" "${APP_DIR}" "${ICON_DIR}"

if command -v git >/dev/null 2>&1 && git -C "${SRC}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if [[ -d "${DEST}/.git" ]]; then
    git -C "${DEST}" pull --ff-only
  else
    git clone --depth 1 "${REPO_URL}" "${DEST}" 2>/dev/null || git clone "${SRC}" "${DEST}"
    git -C "${DEST}" remote set-url origin "${REPO_URL}"
  fi
else
  echo "    Kein Git-Repository gefunden – kopiere Dateien (Updates dann über Neuinstallation)"
  cp -f "${SRC}/repair-tool.py" "${SRC}/README.md" "${SRC}/LICENSE" "${DEST}/"
fi

chmod +x "${DEST}/repair-tool.py"

cat > "${BIN_DIR}/${NAME}" <<LAUNCHER
#!/bin/bash
exec python3 "${DEST}/repair-tool.py" "\$@"
LAUNCHER
cat > "${BIN_DIR}/${NAME}-gui" <<LAUNCHER
#!/bin/bash
exec python3 "${DEST}/repair-tool.py" gui "\$@"
LAUNCHER
chmod +x "${BIN_DIR}/${NAME}" "${BIN_DIR}/${NAME}-gui"

cp -f "${SRC}/assets/repair-tool.svg" "${ICON_DIR}/repair-tool.svg"

cat > "${APP_DIR}/${NAME}.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Repair Tool
GenericName=Datei-Reparatur
Comment=Unleserliche Dateien analysieren und reparieren
Exec=${BIN_DIR}/${NAME}-gui
Icon=repair-tool
Terminal=false
Categories=Utility;Graphics;
Keywords=reparatur;datei;bild;pdf;archiv;usb;stick;laufwerk;partition;exfat;datenrettung;photorec;
DESKTOP

chmod 644 "${APP_DIR}/${NAME}.desktop" "${ICON_DIR}/repair-tool.svg"
update-desktop-database "${APP_DIR}" 2>/dev/null || true
gtk-update-icon-cache -f -t "$(dirname "$(dirname "${ICON_DIR}")")" 2>/dev/null || true

cat <<EOF

✔ Fertig. Repair Tool wurde installiert:
  - Speicherort:    ${DEST}
  - Anwendungsmenü: „Repair Tool"
  - Kommandozeile:  ${BIN_DIR}/${NAME} bzw. ${BIN_DIR}/${NAME}-gui
EOF
if [[ "${MODE}" == "benutzerweit (ohne Root)" ]] && ! echo "${PATH}" | grep -q "${BIN_DIR}"; then
  echo "  Hinweis: ${BIN_DIR} ist nicht im PATH – Menüeintrag funktioniert trotzdem."
fi
echo "  Deinstallieren:  $(cd "${SRC}" && pwd)/install.sh --uninstall"
