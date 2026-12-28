#!/usr/bin/env bash
# open_rack.sh — Sobe chat_server.py (se necessário) e abre o painel VC-02 // VOICE RACK

APP_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
URL="http://127.0.0.1:18765/rack"

if ! ss -tln 2>/dev/null | grep -q ":18765 "; then
    setsid -f /usr/bin/python3 "$APP_DIR/chat_server.py" >/tmp/gaming_companion_chat.log 2>&1
    sleep 0.35
fi

xdg-open "$URL" >/dev/null 2>&1 &
