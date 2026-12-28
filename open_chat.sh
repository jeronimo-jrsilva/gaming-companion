#!/usr/bin/env bash
# open_chat.sh — Garante que o chat_server.py está rodando na porta 18765 e abre no navegador

APP_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
URL="http://127.0.0.1:18765"

if ! ss -tln 2>/dev/null | grep -q ":18765 "; then
    nohup /usr/bin/python3 "$APP_DIR/chat_server.py" >/tmp/gaming_companion_chat.log 2>&1 &
    sleep 0.35
fi

xdg-open "$URL" >/dev/null 2>&1 &
