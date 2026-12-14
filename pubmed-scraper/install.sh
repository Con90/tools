#!/usr/bin/env bash
# Install the PubMed scraper: its Python environment, plus a "PubMed Scraper"
# launcher in the applications menu and on the desktop. The launcher opens a
# terminal and asks what to search for (see run.sh). Safe to re-run.
set -euo pipefail

cd "$(dirname "$0")"
HERE="$PWD"
APP_ID="pubmed-scraper"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APPS_DIR/$APP_ID.desktop"

./run.sh --setup

echo "Installing launcher..."
mkdir -p "$APPS_DIR"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=PubMed Scraper
Comment=Find new PubMed articles and save them as CSV and text
Exec="$HERE/run.sh"
Path=$HERE
Icon=system-search
Terminal=true
Categories=Science;Utility;
Keywords=pubmed;papers;articles;literature;
EOF
chmod +x "$DESKTOP_FILE"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

# Desktop shortcut, marked trusted so Nemo/Nautilus run it without a prompt.
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESKTOP_DIR" ]; then
    cp "$DESKTOP_FILE" "$DESKTOP_DIR/$APP_ID.desktop"
    chmod +x "$DESKTOP_DIR/$APP_ID.desktop"
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/$APP_ID.desktop" metadata::trusted true 2>/dev/null || true
    fi
fi

echo "Done. Launch it from the menu (search \"PubMed\") or the desktop icon."
