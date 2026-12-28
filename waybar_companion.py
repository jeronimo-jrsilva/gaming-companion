#!/usr/bin/env python3
"""waybar_companion.py — Módulo JSON da Waybar para o Gaming Companion (Multi-Salas + Banter)."""

import json
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from sessions_store import load_room

STATE_FILE = Path("/tmp/gaming_companion_state.txt")
PID_FILE = Path("/tmp/gaming_companion_rec.pid")
BANTER_STATUS_FILE = Path("/tmp/gaming_companion_banter.json")


def is_pid_alive(pid_path: Path) -> bool:
    if not pid_path.exists():
        return False
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return True
    except Exception:
        pid_path.unlink(missing_ok=True)
        return False


def read_banter_info() -> dict:
    if BANTER_STATUS_FILE.exists():
        try:
            d = json.loads(BANTER_STATUS_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"enabled": False, "interval_min": 5, "last_event": "Desligado"}


def main() -> None:
    state = "idle"
    if is_pid_alive(PID_FILE):
        state = "recording"
    elif STATE_FILE.exists():
        raw = STATE_FILE.read_text(encoding="utf-8").strip()
        if raw in {"recording", "thinking", "speaking", "idle"}:
            state = raw
            if state == "recording" and not is_pid_alive(PID_FILE):
                state = "idle"

    room = load_room()
    room_name = room.get("name", "Geral")
    room_kind = room.get("kind", "game")
    room_icon = "💬" if room_kind == "chat" else "🎮"
    items = room.get("messages") or []
    total = len(items)

    last_info = f"Nenhuma mensagem na sala '{room_name}' ainda."
    if items:
        last = items[-1]
        g = (last.get("game") or "")[:36]
        u = (last.get("user_text") or "")[:70]
        r = (last.get("reply") or "")[:140]
        t = last.get("time_short") or ""
        last_info = f"Última ({t} • {g}):\nVocê: {u}\nCompanion: {r}"

    banter = read_banter_info()
    banter_on = bool(banter.get("enabled"))
    banter_line = (
        f"💬 Modo Banter: ATIVO (a cada {banter.get('interval_min', 5)}m) — {banter.get('last_event', '')}"
        if banter_on
        else "💬 Modo Banter: desligado"
    )

    if state == "recording":
        text = "🎙️ REC"
        cls = "recording"
        hdr = f"{room_icon} {room_name} — GRAVANDO (aperte Tecla 17 p/ enviar)"
    elif state == "thinking":
        text = f"{room_icon} ⏳"
        cls = "thinking"
        hdr = f"{room_icon} {room_name} — Analisando..."
    elif state == "speaking":
        text = f"{room_icon} 🔊"
        cls = "speaking"
        hdr = f"{room_icon} {room_name} — Falando..."
    else:
        badge = "⚡" if banter_on else ""
        text = f"{room_icon}{badge}" if total == 0 else f"{room_icon}{badge} {total}"
        cls = "idle"
        hdr = f"{room_icon} Sala ativa: {room_name} ({'Conversa livre' if room_kind == 'chat' else 'Jogo'})"

    tooltip = f"{hdr}\n{banter_line}\n\n{last_info}\n\n[Clique esq.: Salas & Chat HTML | Clique dir.: Rack VC-02]"
    print(json.dumps({"text": text, "tooltip": tooltip, "class": cls}, ensure_ascii=False))


if __name__ == "__main__":
    main()
