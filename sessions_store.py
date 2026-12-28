#!/usr/bin/env python3
"""
sessions_store.py — Gerenciador de Salas Multi-Sessão (Jogos & Conversas Livres)
para o Gaming Companion.

- Armazena cada sala em ~/.cache/gaming-companion/rooms/<room_id>.json
- Índice mestre em ~/.cache/gaming-companion/rooms_index.json
- Migra automaticamente session.json + chat_history.json legados sem perder histórico
- Detecta jogos Steam abertos via Niri (niri msg -j windows) com cache de AppIDs
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

CACHE_DIR = Path.home() / ".cache" / "gaming-companion"
ROOMS_DIR = CACHE_DIR / "rooms"
INDEX_FILE = CACHE_DIR / "rooms_index.json"
APPID_CACHE_FILE = CACHE_DIR / "steam_appids.json"
LEGACY_SESSION_FILE = CACHE_DIR / "session.json"
LEGACY_CHAT_FILE = CACHE_DIR / "chat_history.json"
HISTORY_LOG = CACHE_DIR / "history.log"

MAX_TURNS = 14
MAX_MESSAGES = 80


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", norm.lower()).strip("-")
    return slug[:48] or "sala"


def resolve_steam_app_name(app_id: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache: Dict[str, str] = _read_json(APPID_CACHE_FILE, {})
    if not isinstance(cache, dict):
        cache = {}
    if app_id in cache and cache[app_id]:
        return str(cache[app_id])
    try:
        r = requests.get(
            f"https://store.steampowered.com/api/appdetails?appids={app_id}",
            timeout=5,
        )
        if r.ok:
            payload = r.json().get(str(app_id), {})
            if payload.get("success") and payload.get("data", {}).get("name"):
                name = str(payload["data"]["name"])
                cache[app_id] = name
                _write_json_atomic(APPID_CACHE_FILE, cache)
                return name
    except Exception:
        pass
    return f"Steam App {app_id}"


def _room_path(room_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "", room_id) or "geral"
    return ROOMS_DIR / f"{safe_id}.json"


def _default_room(
    room_id: str,
    name: str,
    kind: str = "game",
    steam_app_id: str = "",
    custom_prompt: str = "",
    play_style: str = "story",
) -> Dict[str, Any]:
    now = _now_iso()
    return {
        "id": room_id,
        "name": name,
        "kind": "chat" if kind == "chat" else "game",
        "play_style": "tactical" if play_style == "tactical" else "story",
        "steam_app_id": steam_app_id,
        "custom_prompt": custom_prompt,
        "created_at": now,
        "updated_at": now,
        "turns": [],
        "messages": [],
    }


def ensure_store() -> Dict[str, Any]:
    """Garante o índice de salas, migrando o histórico legado na primeira execução."""
    ROOMS_DIR.mkdir(parents=True, exist_ok=True)
    index = _read_json(INDEX_FILE, None)
    if isinstance(index, dict) and isinstance(index.get("rooms"), list) and index["rooms"]:
        # Garante que active_id aponta para sala existente
        ids = {r["id"] for r in index["rooms"] if isinstance(r, dict) and r.get("id")}
        if index.get("active_id") not in ids:
            index["active_id"] = index["rooms"][0]["id"]
            _write_json_atomic(INDEX_FILE, index)
        return index

    # Migração inicial do legado
    legacy_sess = _read_json(LEGACY_SESSION_FILE, {})
    legacy_msgs = _read_json(LEGACY_CHAT_FILE, [])
    if not isinstance(legacy_msgs, list):
        legacy_msgs = []
    legacy_turns = legacy_sess.get("turns", []) if isinstance(legacy_sess, dict) else []

    rooms_meta: List[Dict[str, Any]] = []

    if legacy_msgs or legacy_turns:
        inferred_name = "Sessão Anterior"
        if isinstance(legacy_sess, dict) and legacy_sess.get("game"):
            g = str(legacy_sess["game"]).split("(")[0].strip()
            if g and g.lower() not in {"sistema", "desconhecido"}:
                inferred_name = g[:42]
        elif legacy_msgs:
            g = str(legacy_msgs[-1].get("game") or "").split("(")[0].strip()
            if g and g.lower() not in {"sistema", "desconhecido"}:
                inferred_name = g[:42]

        rid = slugify(inferred_name)
        r_data = _default_room(rid, inferred_name, kind="game")
        r_data["turns"] = legacy_turns[-MAX_TURNS:]
        r_data["messages"] = legacy_msgs[-MAX_MESSAGES:]
        _write_json_atomic(_room_path(rid), r_data)
        rooms_meta.append(_extract_meta(r_data))
        active_id = rid
    else:
        r_game = _default_room("jogos-geral", "Sessão Gamer", kind="game")
        _write_json_atomic(_room_path(r_game["id"]), r_game)
        rooms_meta.append(_extract_meta(r_game))
        active_id = r_game["id"]

    # Já cria também uma sala de Troca de Ideia Livre pronta para usar!
    if not any(r["id"] == "troca-de-ideia" for r in rooms_meta):
        r_chat = _default_room("troca-de-ideia", "Troca de Ideia", kind="chat")
        _write_json_atomic(_room_path(r_chat["id"]), r_chat)
        rooms_meta.append(_extract_meta(r_chat))

    index = {"active_id": active_id, "rooms": rooms_meta}
    _write_json_atomic(INDEX_FILE, index)
    return index


def _extract_meta(room: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": room["id"],
        "name": room["name"],
        "kind": room.get("kind", "game"),
        "play_style": room.get("play_style", "story"),
        "steam_app_id": room.get("steam_app_id", ""),
        "custom_prompt": room.get("custom_prompt", ""),
        "msg_count": len(room.get("messages", [])),
        "updated_at": room.get("updated_at") or _now_iso(),
    }


def list_rooms() -> Tuple[str, List[Dict[str, Any]]]:
    idx = ensure_store()
    rooms = sorted(idx["rooms"], key=lambda r: r.get("updated_at", ""), reverse=True)
    return idx["active_id"], rooms


def load_room(room_id: Optional[str] = None) -> Dict[str, Any]:
    idx = ensure_store()
    target_id = room_id or idx["active_id"]
    p = _room_path(target_id)
    data = _read_json(p, None)
    if not isinstance(data, dict):
        # Recupera metadados se existir no índice
        meta = next((r for r in idx["rooms"] if r["id"] == target_id), None)
        data = _default_room(
            target_id,
            meta["name"] if meta else target_id,
            kind=meta.get("kind", "game") if meta else "game",
            steam_app_id=meta.get("steam_app_id", "") if meta else "",
        )
        _write_json_atomic(p, data)
    return data


def save_room(room: Dict[str, Any]) -> Dict[str, Any]:
    idx = ensure_store()
    room["turns"] = (room.get("turns") or [])[-MAX_TURNS:]
    room["messages"] = (room.get("messages") or [])[-MAX_MESSAGES:]
    room["updated_at"] = _now_iso()
    _write_json_atomic(_room_path(room["id"]), room)

    meta = _extract_meta(room)
    updated = False
    for i, r in enumerate(idx["rooms"]):
        if r["id"] == room["id"]:
            idx["rooms"][i] = meta
            updated = True
            break
    if not updated:
        idx["rooms"].append(meta)
    _write_json_atomic(INDEX_FILE, idx)
    return room


def set_active_room(room_id: str) -> Optional[Dict[str, Any]]:
    idx = ensure_store()
    if not any(r["id"] == room_id for r in idx["rooms"]):
        return None
    idx["active_id"] = room_id
    _write_json_atomic(INDEX_FILE, idx)
    return load_room(room_id)


def create_room(
    name: str,
    kind: str = "game",
    steam_app_id: str = "",
    custom_prompt: str = "",
    play_style: str = "story",
    activate: bool = True,
) -> Dict[str, Any]:
    idx = ensure_store()
    clean_name = name.strip()[:60] or "Nova Sala"
    base_id = slugify(clean_name)
    existing_ids = {r["id"] for r in idx["rooms"]}
    rid = base_id
    n = 2
    while rid in existing_ids:
        rid = f"{base_id}-{n}"
        n += 1

    room = _default_room(
        rid,
        clean_name,
        kind=kind,
        steam_app_id=steam_app_id,
        custom_prompt=custom_prompt.strip(),
        play_style=play_style,
    )
    save_room(room)
    if activate:
        set_active_room(rid)
    return room


def rename_room(
    room_id: str,
    new_name: str,
    new_kind: Optional[str] = None,
    custom_prompt: Optional[str] = None,
    play_style: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    idx = ensure_store()
    if not any(r["id"] == room_id for r in idx["rooms"]):
        return None
    room = load_room(room_id)
    if new_name.strip():
        room["name"] = new_name.strip()[:60]
    if new_kind in {"game", "chat"}:
        room["kind"] = new_kind
    if play_style in {"story", "tactical"}:
        room["play_style"] = play_style
    if custom_prompt is not None:
        room["custom_prompt"] = custom_prompt.strip()
    return save_room(room)


def set_room_play_style(room_id: str, play_style: str) -> Optional[Dict[str, Any]]:
    if play_style not in {"story", "tactical"}:
        return None
    idx = ensure_store()
    if not any(r["id"] == room_id for r in idx["rooms"]):
        return None
    room = load_room(room_id)
    room["play_style"] = play_style
    return save_room(room)


def clear_room(room_id: Optional[str] = None) -> Dict[str, Any]:
    room = load_room(room_id)
    room["turns"] = []
    room["messages"] = []
    return save_room(room)


def delete_room(room_id: str) -> Tuple[bool, str]:
    idx = ensure_store()
    if len(idx["rooms"]) <= 1:
        return False, "Mantenha pelo menos uma sala ativa."
    new_rooms = [r for r in idx["rooms"] if r["id"] != room_id]
    if len(new_rooms) == len(idx["rooms"]):
        return False, "Sala não encontrada."
    idx["rooms"] = new_rooms
    if idx["active_id"] == room_id:
        idx["active_id"] = new_rooms[0]["id"]
    _write_json_atomic(INDEX_FILE, idx)
    _room_path(room_id).unlink(missing_ok=True)
    return True, idx["active_id"]


def append_turn_and_message(
    game_ctx: str,
    mode: str,
    user_text: str,
    reply: str,
    thumb_name: str = "",
    room_id: Optional[str] = None,
) -> Dict[str, Any]:
    room = load_room(room_id)
    now = dt.datetime.now()
    ts_iso = now.isoformat(timespec="seconds")
    ts_human = now.strftime("%Y-%m-%d %H:%M:%S")

    room.setdefault("turns", []).append({"user": user_text, "model": reply})
    room.setdefault("messages", []).append(
        {
            "id": now.strftime("%Y%m%d%H%M%S%f"),
            "timestamp": ts_iso,
            "time_short": now.strftime("%H:%M:%S"),
            "date_short": now.strftime("%d/%m"),
            "mode": mode,
            "game": game_ctx,
            "user_text": user_text,
            "reply": reply,
            "thumb": thumb_name,
        }
    )
    save_room(room)

    # Log texto plano append-only
    try:
        with HISTORY_LOG.open("a", encoding="utf-8") as f:
            f.write(f"[{ts_human}] ({room['name']} | {mode} | {game_ctx})\n  Você: {user_text}\n  Companion: {reply}\n")
    except Exception:
        pass
    return room


# ---------------------------------------------------------------------------
# Detecção Automática de Jogo Rodando via Niri (0% GPU/CPU)
# ---------------------------------------------------------------------------

def _detect_steam_appids_from_proc() -> List[str]:
    """Detecta AppIDs de jogos Steam (nativos Linux e Proton) via processo `reaper SteamLaunch AppId=<id>`."""
    found: List[str] = []
    seen: set[str] = set()
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except Exception:
        return found

    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except Exception:
            continue
        if b"SteamLaunch" not in raw or b"AppId=" not in raw:
            continue
        txt = raw.decode("utf-8", errors="ignore").replace("\x00", " ")
        m = re.search(r"AppId=(\d+)", txt)
        if m:
            sid = m.group(1)
            if sid and sid not in seen:
                seen.add(sid)
                found.append(sid)
    return found


def detect_running_steam_game() -> Optional[Dict[str, str]]:
    """Inspeciona janelas Niri + processos Steam `reaper` (Proton e nativos Linux) e retorna o jogo ativo."""
    wins: List[Dict[str, Any]] = []
    try:
        raw = subprocess.check_output(["niri", "msg", "-j", "windows"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            wins = [w for w in parsed if isinstance(w, dict)]
    except Exception:
        wins = []

    # 1. Caminho direto: janela Niri com app_id `steam_app_<id>` (Proton / XWayland padrão)
    candidates: List[Tuple[int, str, str]] = []
    seen_ids: set[str] = set()
    for w in wins:
        app_id = str(w.get("app_id") or "").strip()
        m = re.match(r"^steam_app_(\d+)$", app_id)
        if not m:
            continue
        steam_id = m.group(1)
        seen_ids.add(steam_id)
        is_focused = 1 if w.get("is_focused") else 0
        title = str(w.get("title") or "").strip()
        candidates.append((is_focused, steam_id, title))

    # 2. Fallback universal: jogos nativos Linux (ex.: Factorio, Stardew, CS2) cujo app_id não é `steam_app_*`
    for steam_id in _detect_steam_appids_from_proc():
        if steam_id in seen_ids:
            continue
        seen_ids.add(steam_id)
        name_hint = resolve_steam_app_name(steam_id)
        norm_hint = slugify(name_hint)
        is_focused = 0
        matched_title = ""
        for w in wins:
            w_title = str(w.get("title") or "").strip()
            w_app = str(w.get("app_id") or "").strip()
            if norm_hint and (norm_hint in slugify(w_title) or norm_hint in slugify(w_app)):
                matched_title = w_title
                if w.get("is_focused"):
                    is_focused = 1
                break
        candidates.append((is_focused, steam_id, matched_title))

    if not candidates:
        return None

    # Prioriza a janela focada
    candidates.sort(key=lambda x: x[0], reverse=True)
    _, steam_id, win_title = candidates[0]
    name = resolve_steam_app_name(steam_id)
    if name.startswith("Steam App ") and win_title:
        name = win_title
    return {"steam_app_id": steam_id, "name": name}


def find_matching_room_for_game(steam_app_id: str, game_name: str, rooms: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    norm_target = slugify(game_name)
    for r in rooms:
        if steam_app_id and r.get("steam_app_id") == steam_app_id:
            return r
    for r in rooms:
        rn = slugify(r.get("name") or "")
        if rn and norm_target and (rn == norm_target or rn in norm_target or norm_target in rn):
            return r
    return None
