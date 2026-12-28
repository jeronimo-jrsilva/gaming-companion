#!/usr/bin/env python3
"""
chat_server.py — Servidor Local do Companion (Salas Multi-Sessão + Modo Banter + Auto-Detecção de Jogo)
Porta: 127.0.0.1:18765
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image

from rack_ui import RACK_HTML, get_rack_state, save_rack_state
from sessions_store import (
    clear_room,
    create_room,
    delete_room,
    detect_running_steam_game,
    ensure_store,
    find_matching_room_for_game,
    list_rooms,
    load_room,
    rename_room,
    set_active_room,
    set_room_play_style,
)

APP_DIR = Path(__file__).resolve().parent
CHAT_UI_FILE = APP_DIR / "chat_ui.html"
VENV_PY = APP_DIR / ".venv/bin/python"
ENV_FILE = APP_DIR / ".env"
CACHE_DIR = Path.home() / ".cache/gaming-companion"
THUMBS_DIR = CACHE_DIR / "thumbs"
STATE_FILE = Path("/tmp/gaming_companion_state.txt")
PID_FILE = Path("/tmp/gaming_companion_rec.pid")
BUSY_LOCK_FILE = Path("/tmp/gaming_companion_busy.lock")
BANTER_IMG_FILE = Path("/tmp/gaming_companion_banter.jpg")
TEXT_IMG_FILE = Path("/tmp/gaming_companion_text_screen.jpg")
BANTER_STATUS_FILE = Path("/tmp/gaming_companion_banter.json")
PORT = 18765

VOICES = [
    ("pt-BR-AntonioNeural", "Antonio (Masc)"),
    ("pt-BR-ThalitaMultilingualNeural", "Thalita (Fem)"),
    ("pt-BR-FranciscaNeural", "Francisca (Fem)"),
]

BANTER_LOCK = threading.Lock()
BANTER_WAKE = threading.Event()
BANTER_STATE = {
    "enabled": False,
    "interval_min": 5,
    "next_trigger_ts": 0.0,
    "last_event": "Desligado",
    "last_sig": None,
    "running": False,
}

# Cache leve da detecção automática de jogos Steam (atualizado a cada ~4s)
GAME_WATCH_LOCK = threading.Lock()
GAME_WATCH_STATE = {
    "last_check_ts": 0.0,
    "detected": None,  # {"steam_app_id": "...", "name": "..."} | None
    "dismissed_app_ids": set(),
    "notified_pairs": set(),  # (active_room_id, steam_app_id)
}


# ---------------------------------------------------------------------------
# Utilitários .env e Estado
# ---------------------------------------------------------------------------


def read_env_value(key: str, default: str = "") -> str:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith(f"{key}="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    return default


def write_env_value(key: str, value: str) -> str:
    if not ENV_FILE.exists():
        ENV_FILE.write_text(f"{key}={value}\n", encoding="utf-8")
        return value
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    found = False
    out = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    tmp = ENV_FILE.with_suffix(".env.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, ENV_FILE)
    return value


def read_voice() -> str:
    return read_env_value("COMPANION_VOICE", "pt-BR-AntonioNeural") or "pt-BR-AntonioNeural"


def write_voice(new_voice: str) -> str:
    return write_env_value("COMPANION_VOICE", new_voice)


def _signal_waybar() -> None:
    try:
        subprocess.run(["pkill", "-RTMIN+10", "waybar"], check=False, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def get_state() -> str:
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            os.kill(pid, 0)
            return "recording"
        except Exception:
            pass
    if STATE_FILE.exists():
        s = STATE_FILE.read_text(encoding="utf-8").strip()
        if s in {"recording", "thinking", "speaking", "idle"}:
            return s
    return "idle"


# ---------------------------------------------------------------------------
# Detecção Automática de Troca de Jogo (Niri -> Banner + Notificação Única)
# ---------------------------------------------------------------------------


def get_game_suggestion(active_room: dict, rooms: list[dict]) -> dict | None:
    now = time.time()
    with GAME_WATCH_LOCK:
        need_poll = (now - GAME_WATCH_STATE["last_check_ts"]) >= 4.0
    if need_poll:
        detected = detect_running_steam_game()
        with GAME_WATCH_LOCK:
            GAME_WATCH_STATE["detected"] = detected
            GAME_WATCH_STATE["last_check_ts"] = now
            if detected is None:
                GAME_WATCH_STATE["dismissed_app_ids"].clear()
    else:
        with GAME_WATCH_LOCK:
            detected = GAME_WATCH_STATE["detected"]

    if not detected:
        return None

    app_id = detected["steam_app_id"]
    game_name = detected["name"]

    with GAME_WATCH_LOCK:
        if app_id in GAME_WATCH_STATE["dismissed_app_ids"]:
            return None

    # Já estamos numa sala correspondente a esse jogo?
    if active_room.get("steam_app_id") == app_id:
        return None
    matched = find_matching_room_for_game(app_id, game_name, rooms)
    if matched and matched["id"] == active_room["id"]:
        return None

    # Dispara no máximo 1 notificação discreta por par (sala_ativa, jogo_detectado)
    pair = (active_room["id"], app_id)
    should_notify = False
    with GAME_WATCH_LOCK:
        if pair not in GAME_WATCH_STATE["notified_pairs"]:
            GAME_WATCH_STATE["notified_pairs"].add(pair)
            should_notify = True

    if should_notify and read_env_value("COMPANION_NOTIFY", "1") != "0":
        body = (
            f"Detectei {game_name} aberto (sala atual: {active_room['name']}). "
            "Abra o chat do Companion para trocar ou criar a sala."
        )
        try:
            subprocess.Popen(
                ["notify-send", "-t", "5500", "-a", "Gaming Companion", "🎮 Troca de jogo detectada", body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    return {
        "steam_app_id": app_id,
        "name": game_name,
        "existing_room_id": matched["id"] if matched else None,
        "existing_room_name": matched["name"] if matched else None,
    }


# ---------------------------------------------------------------------------
# Modo Banter (Thread Background + Detector Perceptual de Tela Parada)
# ---------------------------------------------------------------------------


def _sync_banter_status_file() -> None:
    payload = get_banter_public_state()
    try:
        tmp = BANTER_STATUS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, BANTER_STATUS_FILE)
    except Exception:
        pass


def get_banter_public_state() -> dict:
    with BANTER_LOCK:
        enabled = bool(BANTER_STATE["enabled"])
        interval_min = int(BANTER_STATE["interval_min"])
        nxt = float(BANTER_STATE["next_trigger_ts"])
        next_in = max(0, int(nxt - time.time())) if (enabled and nxt > 0) else 0
        return {
            "enabled": enabled,
            "interval_min": interval_min,
            "next_in_sec": next_in,
            "last_event": str(BANTER_STATE["last_event"]),
            "running": bool(BANTER_STATE["running"]),
        }


def init_banter_from_env() -> None:
    enabled = read_env_value("COMPANION_BANTER_ENABLED", "0") == "1"
    try:
        interval = int(read_env_value("COMPANION_BANTER_INTERVAL_MIN", "5"))
    except ValueError:
        interval = 5
    if interval not in {1, 3, 5, 10, 15}:
        interval = 5
    with BANTER_LOCK:
        BANTER_STATE["enabled"] = enabled
        BANTER_STATE["interval_min"] = interval
        BANTER_STATE["next_trigger_ts"] = time.time() + interval * 60 if enabled else 0.0
        BANTER_STATE["last_event"] = f"Ativo (a cada {interval} min)" if enabled else "Desligado"
    _sync_banter_status_file()


def set_banter_config(enabled: bool | None = None, interval_min: int | None = None) -> dict:
    with BANTER_LOCK:
        if interval_min is not None and interval_min in {1, 3, 5, 10, 15}:
            BANTER_STATE["interval_min"] = interval_min
            write_env_value("COMPANION_BANTER_INTERVAL_MIN", str(interval_min))
        if enabled is not None:
            BANTER_STATE["enabled"] = bool(enabled)
            write_env_value("COMPANION_BANTER_ENABLED", "1" if enabled else "0")
            if enabled:
                BANTER_STATE["last_sig"] = None
                BANTER_STATE["next_trigger_ts"] = time.time() + BANTER_STATE["interval_min"] * 60
                BANTER_STATE["last_event"] = f"Ligado ({dt.datetime.now().strftime('%H:%M')}) — aguardando {BANTER_STATE['interval_min']}m"
            else:
                BANTER_STATE["next_trigger_ts"] = 0.0
                BANTER_STATE["last_event"] = "Desligado"
        elif BANTER_STATE["enabled"] and interval_min is not None:
            BANTER_STATE["next_trigger_ts"] = time.time() + BANTER_STATE["interval_min"] * 60
            BANTER_STATE["last_event"] = f"Intervalo ajustado para {BANTER_STATE['interval_min']}m"
    _sync_banter_status_file()
    _signal_waybar()
    BANTER_WAKE.set()
    return get_banter_public_state()


def _is_screen_locked() -> bool:
    try:
        res = subprocess.run(["pgrep", "-x", "swaylock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return res.returncode == 0
    except Exception:
        return False


def _capture_screen(dest: Path = BANTER_IMG_FILE) -> Path | None:
    try:
        dest.unlink(missing_ok=True)
        res = subprocess.run(
            ["grim", "-t", "jpeg", "-q", "75", "-s", "0.5", str(dest)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and dest.exists() and dest.stat().st_size > 1500:
            return dest
    except Exception:
        pass
    return None


def _compute_frame_signature(img_path: Path) -> tuple[bytes, float]:
    """Assinatura 48x27 em tons de cinza ignorando a faixa superior da Waybar (top 4%)."""
    with Image.open(img_path) as im:
        w, h = im.size
        top_crop = max(1, int(h * 0.04))
        cropped = im.crop((0, top_crop, w, h)).convert("L").resize((48, 27), Image.Resampling.BILINEAR)
        raw = cropped.tobytes()
        mean_luma = sum(raw) / float(len(raw))
        return raw, mean_luma


def _frame_mad(sig_a: bytes, sig_b: bytes) -> float:
    if len(sig_a) != len(sig_b) or not sig_a:
        return 255.0
    total = sum(abs(a - b) for a, b in zip(sig_a, sig_b))
    return total / float(len(sig_a))


def _seconds_since_last_chat() -> float:
    room = load_room()
    msgs = room.get("messages") or []
    if not msgs:
        return 999999.0
    ts_str = msgs[-1].get("timestamp") or ""
    if not ts_str:
        return 999999.0
    try:
        last_dt = dt.datetime.fromisoformat(ts_str)
        return max(0.0, (dt.datetime.now() - last_dt).total_seconds())
    except Exception:
        return 999999.0


def run_banter_check(force: bool = False) -> dict:
    now_hhmm = dt.datetime.now().strftime("%H:%M")

    with BANTER_LOCK:
        if BANTER_STATE["running"]:
            return {"ok": False, "reason": "already_running"}
        BANTER_STATE["running"] = True

    try:
        if not force:
            if _is_screen_locked():
                with BANTER_LOCK:
                    BANTER_STATE["last_event"] = f"Pulado ({now_hhmm}): tela bloqueada"
                _sync_banter_status_file()
                return {"ok": True, "skipped": "locked"}

            if get_state() != "idle":
                with BANTER_LOCK:
                    BANTER_STATE["last_event"] = f"Adiado ({now_hhmm}): Companion ocupado"
                _sync_banter_status_file()
                return {"ok": True, "skipped": "busy"}

            with BANTER_LOCK:
                cooldown_sec = min(BANTER_STATE["interval_min"] * 60 * 0.4, 120.0)
            if _seconds_since_last_chat() < cooldown_sec:
                with BANTER_LOCK:
                    BANTER_STATE["last_event"] = f"Pulado ({now_hhmm}): conversa recente"
                _sync_banter_status_file()
                return {"ok": True, "skipped": "recent_chat"}

        img = _capture_screen(BANTER_IMG_FILE)
        if not img:
            with BANTER_LOCK:
                BANTER_STATE["last_event"] = f"Pulado ({now_hhmm}): tela indisponível/desligada"
            _sync_banter_status_file()
            return {"ok": True, "skipped": "no_screen"}

        sig, mean_luma = _compute_frame_signature(img)
        if not force and mean_luma < 5.0:
            with BANTER_LOCK:
                BANTER_STATE["last_event"] = f"Pulado ({now_hhmm}): tela escura/desligada"
            _sync_banter_status_file()
            return {"ok": True, "skipped": "dark_screen"}

        with BANTER_LOCK:
            prev_sig = BANTER_STATE["last_sig"]
        if not force and prev_sig is not None:
            mad = _frame_mad(sig, prev_sig)
            if mad < 2.0:
                with BANTER_LOCK:
                    BANTER_STATE["last_event"] = f"Pulado ({now_hhmm}): tela idêntica (diff={mad:.1f})"
                _sync_banter_status_file()
                return {"ok": True, "skipped": "identical_screen", "mad": round(mad, 2)}

        BUSY_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with BUSY_LOCK_FILE.open("w") as lock_fp:
            try:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                with BANTER_LOCK:
                    BANTER_STATE["last_event"] = f"Adiado ({now_hhmm}): gravação em andamento"
                _sync_banter_status_file()
                return {"ok": True, "skipped": "flock_busy"}

            with BANTER_LOCK:
                BANTER_STATE["last_sig"] = sig
                BANTER_STATE["last_event"] = f"Gerando comentário ({now_hhmm})..."
            _sync_banter_status_file()

            with open("/tmp/gaming_companion.log", "a", encoding="utf-8") as logf:
                res = subprocess.run(
                    [str(VENV_PY), str(APP_DIR / "companion.py"), "--banter", "--image", str(img)],
                    stdout=logf,
                    stderr=logf,
                    timeout=60,
                    check=False,
                )

            with BANTER_LOCK:
                if res.returncode == 0:
                    BANTER_STATE["last_event"] = f"Comentário enviado às {now_hhmm}"
                else:
                    BANTER_STATE["last_event"] = f"Erro no banter às {now_hhmm}"
            _sync_banter_status_file()
            return {"ok": res.returncode == 0, "triggered": True}
    finally:
        with BANTER_LOCK:
            BANTER_STATE["running"] = False
            if BANTER_STATE["enabled"]:
                BANTER_STATE["next_trigger_ts"] = time.time() + BANTER_STATE["interval_min"] * 60
        _sync_banter_status_file()
        _signal_waybar()


def banter_worker_loop() -> None:
    while True:
        BANTER_WAKE.wait(1.0)
        BANTER_WAKE.clear()
        should_fire = False
        with BANTER_LOCK:
            if BANTER_STATE["enabled"] and not BANTER_STATE["running"]:
                if BANTER_STATE["next_trigger_ts"] <= 0:
                    BANTER_STATE["next_trigger_ts"] = time.time() + BANTER_STATE["interval_min"] * 60
                elif time.time() >= BANTER_STATE["next_trigger_ts"]:
                    should_fire = True
        if should_fire:
            run_banter_check(force=False)


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            raw = CHAT_UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path in {"/rack", "/settings"}:
            raw = RACK_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path == "/api/rack":
            self._send_json(get_rack_state())
            return

        if parsed.path == "/api/state":
            active_id, rooms = list_rooms()
            active_room = load_room(active_id)
            suggestion = get_game_suggestion(active_room, rooms)
            self._send_json({
                "state": get_state(),
                "voice": read_voice(),
                "banter": get_banter_public_state(),
                "rooms": rooms,
                "active_room": {
                    "id": active_room["id"],
                    "name": active_room["name"],
                    "kind": active_room.get("kind", "game"),
                    "play_style": active_room.get("play_style", "story"),
                    "steam_app_id": active_room.get("steam_app_id", ""),
                    "custom_prompt": active_room.get("custom_prompt", ""),
                },
                "game_suggestion": suggestion,
                "messages": active_room.get("messages", []),
            })
            return

        if parsed.path.startswith("/thumbs/"):
            fname = Path(parsed.path.replace("/thumbs/", "", 1)).name
            fpath = THUMBS_DIR / fname
            if fpath.exists() and fpath.is_file():
                raw = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_error(404)
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(body) if body else {}
        except Exception:
            payload = {}

        if parsed.path == "/api/rack":
            self._send_json(save_rack_state(payload))
            return

        if parsed.path != "/api/action":
            self.send_error(404)
            return

        action = payload.get("action")

        # --- Salas ---
        if action == "room_select":
            rid = str(payload.get("room_id") or "").strip()
            room = set_active_room(rid)
            if room:
                _signal_waybar()
                self._send_json({"ok": True, "room_id": room["id"]})
                return
            self._send_json({"ok": False, "error": "Sala não encontrada"}, 404)
            return

        if action == "room_create":
            name = str(payload.get("name") or "").strip()
            kind = str(payload.get("kind") or "game").strip()
            play_style = str(payload.get("play_style") or ("tactical" if read_env_value("COMPANION_NO_SPOILER", "1") == "0" else "story")).strip()
            steam_app_id = str(payload.get("steam_app_id") or "").strip()
            custom_prompt = str(payload.get("custom_prompt") or "").strip()
            if not name:
                self._send_json({"ok": False, "error": "Nome obrigatório"}, 400)
                return
            room = create_room(
                name,
                kind=kind,
                steam_app_id=steam_app_id,
                custom_prompt=custom_prompt,
                play_style=play_style,
                activate=True,
            )
            _signal_waybar()
            self._send_json({"ok": True, "room": room})
            return

        if action == "room_rename":
            rid = str(payload.get("room_id") or "").strip()
            name = str(payload.get("name") or "").strip()
            kind = str(payload.get("kind") or "").strip() or None
            play_style = str(payload.get("play_style") or "").strip() or None
            custom_prompt = payload.get("custom_prompt")
            room = rename_room(rid, name, new_kind=kind, custom_prompt=custom_prompt, play_style=play_style)
            if room:
                _signal_waybar()
                self._send_json({"ok": True, "room": room})
                return
            self._send_json({"ok": False}, 404)
            return

        if action == "room_play_style":
            rid = str(payload.get("room_id") or "").strip()
            play_style = str(payload.get("play_style") or "story").strip()
            room = set_room_play_style(rid, play_style)
            if room:
                self._send_json({"ok": True, "room": room})
                return
            self._send_json({"ok": False}, 400)
            return

        if action == "room_clear":
            rid = str(payload.get("room_id") or "").strip() or None
            clear_room(rid)
            _signal_waybar()
            self._send_json({"ok": True})
            return

        if action == "room_delete":
            rid = str(payload.get("room_id") or "").strip()
            ok, msg = delete_room(rid)
            _signal_waybar()
            self._send_json({"ok": ok, "detail": msg}, 200 if ok else 400)
            return

        if action == "accept_suggestion":
            existing_id = str(payload.get("existing_room_id") or "").strip()
            app_id = str(payload.get("steam_app_id") or "").strip()
            name = str(payload.get("name") or "").strip()
            if existing_id and set_active_room(existing_id):
                _signal_waybar()
                self._send_json({"ok": True, "room_id": existing_id})
                return
            if name:
                room = create_room(name, kind="game", steam_app_id=app_id, activate=True)
                _signal_waybar()
                self._send_json({"ok": True, "room_id": room["id"]})
                return
            self._send_json({"ok": False}, 400)
            return

        if action == "dismiss_suggestion":
            app_id = str(payload.get("steam_app_id") or "").strip()
            if app_id:
                with GAME_WATCH_LOCK:
                    GAME_WATCH_STATE["dismissed_app_ids"].add(app_id)
            self._send_json({"ok": True})
            return

        # --- Ações do Companion ---
        if action == "f12":
            subprocess.Popen([str(APP_DIR / "companion_toggle.sh"), "--f12"])
            self._send_json({"ok": True})
            return

        if action == "reset":
            clear_room()
            _signal_waybar()
            self._send_json({"ok": True})
            return

        if action == "voice":
            v = str(payload.get("voice") or "").strip()
            valid = {x[0] for x in VOICES}
            if v in valid:
                write_voice(v)
                self._send_json({"ok": True, "voice": v})
                return
            self._send_json({"ok": False}, 400)
            return

        if action == "text":
            txt = str(payload.get("text") or "").strip()
            attach_screen = bool(payload.get("attach_screen", False))
            if txt:
                cmd = [str(VENV_PY), str(APP_DIR / "companion.py"), "--text", txt]
                if attach_screen:
                    img = _capture_screen(TEXT_IMG_FILE)
                    if img:
                        cmd.extend(["--image", str(img)])
                subprocess.Popen(cmd)
                self._send_json({"ok": True})
                return
            self._send_json({"ok": False}, 400)
            return

        # --- Banter ---
        if action == "banter_toggle":
            enabled = bool(payload.get("enabled", False))
            st = set_banter_config(enabled=enabled)
            self._send_json({"ok": True, "banter": st})
            return

        if action == "banter_interval":
            try:
                iv = int(payload.get("interval_min", 5))
            except Exception:
                iv = 5
            st = set_banter_config(interval_min=iv)
            self._send_json({"ok": True, "banter": st})
            return

        if action == "banter_now":
            threading.Thread(target=run_banter_check, kwargs={"force": True}, daemon=True).start()
            self._send_json({"ok": True})
            return

        self._send_json({"ok": False}, 400)


def game_watch_loop() -> None:
    """Thread leve em background para detectar troca de jogo mesmo com o Chat HTML fechado."""
    while True:
        try:
            active_id, rooms = list_rooms()
            active_room = load_room(active_id)
            get_game_suggestion(active_room, rooms)
        except Exception:
            pass
        time.sleep(5.0)


def main() -> int:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_store()
    init_banter_from_env()
    threading.Thread(target=banter_worker_loop, daemon=True).start()
    threading.Thread(target=game_watch_loop, daemon=True).start()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
