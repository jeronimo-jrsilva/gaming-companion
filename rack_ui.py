"""
rack_ui.py — Backend + Interface VC-02 // VOICE RACK (Estética Hardware / Mesa de Áudio)
Lê e grava de forma atômica as configurações reais do Whisper Assistant e do Gaming Companion,
e atualiza ambos os módulos da Waybar (SIGRTMIN+8 e SIGRTMIN+10).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List

WHISPER_DIR = Path(os.getenv("WHISPER_DIR", str(Path.home() / "AI_Skills" / "whisper-assistant")))
WHISPER_CFG = WHISPER_DIR / "whisper_config.json"
WHISPER_PROFILE = WHISPER_DIR / "user_profile.json"
TARGET_FILE = Path("/tmp/whisper_target_window")

COMP_DIR = Path(__file__).resolve().parent
COMP_ENV = COMP_DIR / ".env"

PRESET_MAP = {
    "fast": ("small", 1),
    "balanced": ("large-v3-turbo", 1),
    "accurate": ("large-v3-turbo", 3),
}


def _read_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(default)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                out.update(loaded)
        except Exception:
            pass
    return out


def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_env(path: Path) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _update_env_atomic(path: Path, updates: Dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = set()
    out: List[str] = []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                out.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    tmp = path.with_suffix(".env.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def list_live_targets() -> List[Dict[str, str]]:
    targets: List[Dict[str, str]] = [
        {"id": "active", "label": "ACTIVE WIN", "sub": "CURSOR ATUAL"},
    ]
    # Sessões tmux (garante TMUX:AGY sempre visível como destino padrão zero-foco)
    seen_tmux = set()
    try:
        out = subprocess.check_output(["tmux", "list-sessions", "-F", "#S"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        for sess in [x.strip() for x in out.splitlines() if x.strip()]:
            seen_tmux.add(sess)
            targets.append({"id": f"tmux:{sess}", "label": f"TMUX:{sess.upper()}", "sub": "BG • ZERO FOCO"})
    except Exception:
        pass
    if "agy" not in seen_tmux:
        targets.insert(1, {"id": "tmux:agy", "label": "TMUX:AGY", "sub": "BG • ZERO FOCO"})

    # Janelas abertas no Niri
    try:
        raw = subprocess.check_output(["niri", "msg", "-j", "windows"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        wins = json.loads(raw)
        if isinstance(wins, list):
            for w in wins[:6]:
                wid = str(w.get("id", "")).strip()
                app = (w.get("app_id") or w.get("title") or "APP").split(".")[-1][:14].upper()
                if wid:
                    targets.append({"id": wid, "label": app, "sub": f"NIRI ID:{wid}"})
    except Exception:
        pass
    return targets[:6]


def get_rack_state() -> Dict[str, Any]:
    wcfg = _read_json(WHISPER_CFG, {
        "model": "cloud",
        "clipboard": True,
        "primary": True,
        "auto_type": True,
        "auto_send": True,
        "ducking_ratio": 0.70,
    })
    wprof = _read_json(WHISPER_PROFILE, {
        "server_model": "large-v3-turbo",
        "beam_size": 1,
        "language": "pt",
    })
    cenv = _read_env(COMP_ENV)

    srv_m = str(wprof.get("server_model", "large-v3-turbo")).lower()
    beam = int(wprof.get("beam_size", 1))
    if srv_m == "small":
        preset = "fast"
    elif beam >= 3:
        preset = "accurate"
    else:
        preset = "balanced"

    current_target = str(wcfg.get("target") or "tmux:agy").strip()

    return {
        "engine": wcfg.get("model", "cloud"),
        "preset": preset,
        "clipboard": bool(wcfg.get("clipboard", True)),
        "primary": bool(wcfg.get("primary", True)),
        "auto_type": bool(wcfg.get("auto_type", True)),
        "auto_send": bool(wcfg.get("auto_send", True)),
        "ducking_pct": int(round(float(wcfg.get("ducking_ratio", 0.70)) * 100)),
        "target": current_target,
        "targets": list_live_targets(),
        "voice": cenv.get("COMPANION_VOICE", "pt-BR-AntonioNeural"),
        "tts_enabled": cenv.get("COMPANION_TTS_ENABLED", "1") != "0",
        "tts_min": int(cenv.get("COMPANION_TTS_MIN", "0")),
        "tts_max": int(cenv.get("COMPANION_TTS_MAX", "420")),
        "no_spoiler": cenv.get("COMPANION_NO_SPOILER", "1") != "0",
        "no_name": cenv.get("COMPANION_NO_NAME", "1") != "0",
        "comp_max_rec": int(cenv.get("COMPANION_MAX_REC_SEC", "0")),
        "comp_silence": float(cenv.get("COMPANION_SILENCE_SEC", "4.0")),
        "comp_margin": float(cenv.get("COMPANION_STOP_MARGIN_SEC", "2.0")),
    }


def save_rack_state(payload: Dict[str, Any]) -> Dict[str, Any]:
    # 1. whisper_config.json
    wcfg = _read_json(WHISPER_CFG, {})
    eng = str(payload.get("engine", wcfg.get("model", "cloud")))
    if eng in {"cloud", "instant", "precise"}:
        wcfg["model"] = eng
    for bkey in ("clipboard", "primary", "auto_type", "auto_send"):
        if bkey in payload:
            wcfg[bkey] = bool(payload[bkey])
    if "ducking_pct" in payload:
        pct = max(0, min(100, int(payload["ducking_pct"])))
        wcfg["ducking_ratio"] = round(pct / 100.0, 2)
    _write_json_atomic(WHISPER_CFG, wcfg)

    # 2. user_profile.json (local fallback preset)
    preset = str(payload.get("preset", ""))
    if preset in PRESET_MAP:
        srv_m, beam = PRESET_MAP[preset]
        wprof = _read_json(WHISPER_PROFILE, {})
        wprof["server_model"] = srv_m
        wprof["beam_size"] = beam
        _write_json_atomic(WHISPER_PROFILE, wprof)

    # 3. Destino persistente em whisper_config.json (sobrevive a reboots)
    if "target" in payload:
        tgt = str(payload["target"] or "active").strip()
        wcfg["target"] = tgt or "active"
        _write_json_atomic(WHISPER_CFG, wcfg)
        TARGET_FILE.unlink(missing_ok=True)

    # 4. gaming-companion/.env (sem tocar na GEMINI_API_KEY)
    env_upd: Dict[str, str] = {}
    valid_voices = {
        "pt-BR-AntonioNeural",
        "pt-BR-ThalitaMultilingualNeural",
        "pt-BR-FranciscaNeural",
    }
    if payload.get("voice") in valid_voices:
        env_upd["COMPANION_VOICE"] = str(payload["voice"])
    if "tts_enabled" in payload:
        env_upd["COMPANION_TTS_ENABLED"] = "1" if payload["tts_enabled"] else "0"
    if "tts_min" in payload:
        env_upd["COMPANION_TTS_MIN"] = str(max(0, min(300, int(payload["tts_min"]))))
    if "tts_max" in payload:
        env_upd["COMPANION_TTS_MAX"] = str(max(60, min(2000, int(payload["tts_max"]))))
    if "no_spoiler" in payload:
        env_upd["COMPANION_NO_SPOILER"] = "1" if payload["no_spoiler"] else "0"
    if "no_name" in payload:
        env_upd["COMPANION_NO_NAME"] = "1" if payload["no_name"] else "0"
    if "comp_max_rec" in payload:
        val_rec = int(payload["comp_max_rec"])
        env_upd["COMPANION_MAX_REC_SEC"] = "0" if val_rec <= 0 else str(max(15, min(600, val_rec)))
    if "comp_silence" in payload:
        env_upd["COMPANION_SILENCE_SEC"] = f"{max(1.5, min(8.0, float(payload['comp_silence']))):.1f}"
    if "comp_margin" in payload:
        env_upd["COMPANION_STOP_MARGIN_SEC"] = f"{max(0.5, min(3.5, float(payload['comp_margin']))):.1f}"
    if env_upd:
        _update_env_atomic(COMP_ENV, env_upd)

    # 5. Atualiza Waybar imediatamente
    subprocess.run(["pkill", "-RTMIN+8", "waybar"], check=False, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-RTMIN+10", "waybar"], check=False, stderr=subprocess.DEVNULL)
    return get_rack_state()


RACK_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>VC-02 // VOICE RACK — CachyOS</title>
  <style>
    :root {
      --chassis: #151618;
      --plate: #1e2023;
      --bay: #111214;
      --line: #30343a;
      --line-soft: #26292e;
      --ink: #ecebe6;
      --ink-dim: #8f959e;
      --ink-faint: #585e67;
      --orange: #ff5a1f;
      --amber: #f5b025;
      --led-on: #35d483;
      --led-off: #2c3035;
      --mono: "JetBrains Mono", "MesloLGS Nerd Font Mono", ui-monospace, monospace;
      --sans: "Inter", system-ui, -apple-system, sans-serif;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: #0d0e10;
      color: var(--ink);
      font-family: var(--sans);
      min-height: 100vh;
      padding: 24px 18px 48px;
      display: flex;
      justify-content: center;
      align-items: flex-start;
    }
    .unit {
      width: 100%;
      max-width: 1080px;
      background: var(--chassis);
      border: 1px solid #383c44;
      border-radius: 6px;
      box-shadow: 0 24px 60px rgba(0,0,0,0.7), inset 0 1px 0 rgba(255,255,255,0.05);
      overflow: hidden;
    }
    .face-top {
      background: var(--plate);
      border-bottom: 1px solid var(--line);
      padding: 13px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
    }
    .model-stamp { display: flex; align-items: center; gap: 13px; }
    .screw {
      width: 10px; height: 10px; border-radius: 50%;
      background: radial-gradient(circle at 35% 35%, #4b5058, #1c1e22);
      border: 1px solid #0c0d0f; position: relative;
    }
    .screw:after {
      content: ""; position: absolute; width: 6px; height: 1px;
      background: #0c0d0f; top: 4px; left: 1px; transform: rotate(-30deg);
    }
    .brand-code { font-family: var(--mono); font-size: 13px; font-weight: 700; letter-spacing: 0.14em; }
    .brand-sub { font-family: var(--mono); font-size: 10px; letter-spacing: 0.12em; color: var(--ink-dim); text-transform: uppercase; }
    .lcd {
      background: #0b0e0d; border: 1px solid #2a302d; border-radius: 3px;
      padding: 6px 12px; font-family: var(--mono); font-size: 11.5px; color: #8ee6b7;
      display: flex; align-items: center; gap: 12px;
      box-shadow: inset 0 2px 6px rgba(0,0,0,0.7);
    }
    .lcd span.dim { color: #47785e; }
    .top-btns { display: flex; gap: 8px; align-items: center; }

    .rack-grid { display: grid; grid-template-columns: 1.15fr 1fr 1.05fr; border-bottom: 1px solid var(--line); }
    @media (max-width: 900px) { .rack-grid { grid-template-columns: 1fr; } }
    .module { padding: 18px; border-right: 1px solid var(--line); display: flex; flex-direction: column; gap: 15px; }
    .module:last-child { border-right: none; }
    @media (max-width: 900px) { .module { border-right: none; border-bottom: 1px solid var(--line); } }

    .mod-hd {
      display: flex; justify-content: space-between; align-items: center;
      padding-bottom: 8px; border-bottom: 1px solid var(--line-soft);
    }
    .mod-id { font-family: var(--mono); font-size: 10.5px; font-weight: 700; letter-spacing: 0.14em; color: var(--ink-dim); text-transform: uppercase; }
    .mod-tag { font-family: var(--mono); font-size: 10px; color: var(--orange); letter-spacing: 0.08em; }

    .pad-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 7px; }
    .pad-row.two { grid-template-columns: repeat(2, 1fr); }
    .pad {
      background: linear-gradient(180deg, #272a2f 0%, #1c1e22 100%);
      border: 1px solid #353941; border-bottom-color: #111214; border-radius: 4px;
      padding: 10px 9px 9px; color: var(--ink-dim); font-family: var(--mono);
      font-size: 11px; font-weight: 600; letter-spacing: 0.04em; cursor: pointer;
      text-align: left; display: flex; flex-direction: column; gap: 7px;
      transition: transform 0.06s, border-color 0.12s; box-shadow: 0 2px 0 #0a0b0d;
    }
    .pad:active { transform: translateY(1px); box-shadow: 0 1px 0 #0a0b0d; }
    .pad:hover { border-color: #4f5560; color: var(--ink); }
    .pad-top { display: flex; justify-content: space-between; align-items: center; gap: 4px; }
    .led { width: 7px; height: 7px; border-radius: 50%; background: var(--led-off); box-shadow: inset 0 1px 2px rgba(0,0,0,0.8); flex-shrink: 0; }
    .pad.on { border-color: #4c525c; color: var(--ink); background: linear-gradient(180deg, #2c3036 0%, #202327 100%); }
    .pad.on .led { background: var(--led-on); box-shadow: 0 0 8px rgba(53,212,131,0.75); }
    .pad.on.orange .led { background: var(--orange); box-shadow: 0 0 9px rgba(255,90,31,0.85); }
    .pad.on.amber .led { background: var(--amber); box-shadow: 0 0 8px rgba(245,176,37,0.8); }
    .pad-sub { font-size: 9.5px; color: var(--ink-faint); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .pad.on .pad-sub { color: var(--ink-dim); }

    .fader-group {
      background: var(--bay); border: 1px solid var(--line-soft); border-radius: 4px;
      padding: 11px 12px; display: flex; flex-direction: column; gap: 11px;
    }
    .fader-row { display: flex; flex-direction: column; gap: 5px; }
    .fader-hd {
      display: flex; justify-content: space-between; font-family: var(--mono);
      font-size: 10.5px; letter-spacing: 0.06em; color: var(--ink-dim); text-transform: uppercase;
    }
    .fader-val { color: var(--amber); font-weight: 700; }
    input[type="range"] {
      -webkit-appearance: none; appearance: none; width: 100%; height: 6px;
      background: #23262b; border-radius: 2px; border: 1px solid #090a0c; outline: none; cursor: pointer;
    }
    input[type="range"]::-webkit-slider-thumb {
      -webkit-appearance: none; width: 14px; height: 18px; border-radius: 2px;
      background: linear-gradient(180deg, #d8d8d4 0%, #9b9ea3 100%); border: 1px solid #0c0d0f;
      box-shadow: 0 2px 4px rgba(0,0,0,0.6);
    }
    input[type="range"]::-moz-range-thumb {
      width: 14px; height: 18px; border-radius: 2px;
      background: linear-gradient(180deg, #d8d8d4 0%, #9b9ea3 100%); border: 1px solid #0c0d0f;
    }
    .ticks { display: flex; justify-content: space-between; font-family: var(--mono); font-size: 9px; color: var(--ink-faint); }
    .gate-bar { height: 10px; background: #1b1d21; border: 1px solid #2b2f36; border-radius: 2px; position: relative; overflow: hidden; }
    .gate-window { position: absolute; top: 0; bottom: 0; background: rgba(53,212,131,0.35); border-left: 2px solid var(--led-on); border-right: 2px solid var(--led-on); }

    .face-bottom {
      background: var(--plate); padding: 12px 20px;
      display: flex; justify-content: space-between; align-items: center; gap: 14px; flex-wrap: wrap;
    }
    .key-map { font-family: var(--mono); font-size: 11px; color: var(--ink-dim); display: flex; gap: 16px; flex-wrap: wrap; }
    .key-map b { color: var(--ink); }

    .hw-btn {
      background: #282b30; border: 1px solid #40454e; color: var(--ink);
      font-family: var(--mono); font-size: 11px; font-weight: 700; letter-spacing: 0.08em;
      text-transform: uppercase; padding: 7px 13px; border-radius: 3px; cursor: pointer; text-decoration: none;
    }
    .hw-btn:hover { border-color: var(--ink-dim); }
    .hw-btn.commit { background: var(--orange); border-color: #ff7a4a; color: #110804; }
    .hw-btn.commit:hover { filter: brightness(1.08); }

    .toast {
      position: fixed; bottom: 18px; right: 20px; background: #1b1d21;
      border: 1px solid var(--led-on); color: var(--ink); font-family: var(--mono);
      font-size: 11.5px; padding: 9px 14px; border-radius: 4px; opacity: 0;
      pointer-events: none; transition: opacity 0.16s;
    }
    .toast.show { opacity: 1; }
  </style>
</head>
<body>
  <div class="unit">
    <div class="face-top">
      <div class="model-stamp">
        <span class="screw"></span>
        <div>
          <div class="brand-code">VC-02 // VOICE RACK</div>
          <div class="brand-sub">CACHYOS PIPEWIRE • WHISPER + COMPANION (LIVE)</div>
        </div>
      </div>

      <div class="lcd">
        <span>ENG:<b id="lcd-eng">...</b></span>
        <span class="dim">|</span>
        <span>OUT:<b id="lcd-out">...</b></span>
        <span class="dim">|</span>
        <span>VOX:<b id="lcd-vox">...</b></span>
        <span class="dim">|</span>
        <span>GATE:<b id="lcd-gate">...</b></span>
      </div>

      <div class="top-btns">
        <a class="hw-btn" href="/">CHAT</a>
        <button class="hw-btn" onclick="loadState()">RELOAD</button>
        <button class="hw-btn commit" onclick="commit()">WRITE</button>
        <span class="screw"></span>
      </div>
    </div>

    <div class="rack-grid">
      <section class="module">
        <div class="mod-hd">
          <span class="mod-id">CH-01 // STT ENGINE</span>
          <span class="mod-tag">KEY 18 • MOD+R</span>
        </div>
        <div class="pad-row" id="eng-pads">
          <button class="pad orange" data-v="cloud" onclick="pickEngine('cloud')">
            <div class="pad-top"><span>GEMINI</span><span class="led"></span></div>
            <span class="pad-sub">CLOUD • 0% GPU</span>
          </button>
          <button class="pad" data-v="instant" onclick="pickEngine('instant')">
            <div class="pad-top"><span>DAEMON</span><span class="led"></span></div>
            <span class="pad-sub">LOCAL SOCKET</span>
          </button>
          <button class="pad" data-v="precise" onclick="pickEngine('precise')">
            <div class="pad-top"><span>CPU</span><span class="led"></span></div>
            <span class="pad-sub">OFFLINE SOLO</span>
          </button>
        </div>

        <div class="pad-row two">
          <button class="pad on" title="Ativo automaticamente no modo Gemini">
            <div class="pad-top"><span>AUTO FALLBACK</span><span class="led"></span></div>
            <span class="pad-sub">LOCAL SE 429/OFF</span>
          </button>
          <button class="pad on amber" onclick="cyclePreset()">
            <div class="pad-top"><span id="preset-txt">TURBO B1</span><span class="led"></span></div>
            <span class="pad-sub">PERFIL LOCAL</span>
          </button>
        </div>

        <div class="fader-group">
          <div class="fader-row">
            <div class="fader-hd"><span>DUCKING LEVEL</span><span class="fader-val" id="v-duck">70%</span></div>
            <input type="range" id="r-duck" min="0" max="100" step="5" value="70" oninput="syncFaders()" />
            <div class="ticks"><span>0</span><span>25</span><span>50</span><span>75</span><span>100</span></div>
          </div>
          <div class="fader-row">
            <div class="fader-hd"><span>COMPANION TAIL MARGIN</span><span class="fader-val" id="v-tail">2.0s</span></div>
            <input type="range" id="r-tail" min="0.5" max="3.0" step="0.1" value="2.0" oninput="syncFaders()" />
            <div class="ticks"><span>0.5s</span><span>1.5s</span><span>2.5s</span><span>3.0s</span></div>
          </div>
        </div>
      </section>

      <section class="module">
        <div class="mod-hd">
          <span class="mod-id">CH-02 // ROUTE &amp; PASTE</span>
          <span class="mod-tag">NIRI / TMUX</span>
        </div>
        <div class="pad-row two" id="route-pads"></div>

        <div class="mod-hd" style="margin-top:2px;">
          <span class="mod-id">OUTPUT BUS</span>
        </div>
        <div class="pad-row two">
          <button class="pad" id="p-clip" onclick="toggleBool('clipboard')"><div class="pad-top"><span>CLIPBOARD</span><span class="led"></span></div><span class="pad-sub">CTRL+V</span></button>
          <button class="pad" id="p-prim" onclick="toggleBool('primary')"><div class="pad-top"><span>PRIMARY</span><span class="led"></span></div><span class="pad-sub">MID CLICK</span></button>
          <button class="pad" id="p-type" onclick="toggleBool('auto_type')"><div class="pad-top"><span>AUTO PASTE</span><span class="led"></span></div><span class="pad-sub">WTYPE / TMUX</span></button>
          <button class="pad orange" id="p-send" onclick="toggleBool('auto_send')"><div class="pad-top"><span>AUTO ENTER</span><span class="led"></span></div><span class="pad-sub">SEND RETURN</span></button>
        </div>
      </section>

      <section class="module">
        <div class="mod-hd">
          <span class="mod-id">CH-03 // TTS &amp; COMPANION</span>
          <span class="mod-tag">KEY 17 • MOD+G</span>
        </div>
        <div class="pad-row" id="vox-pads">
          <button class="pad" data-v="pt-BR-AntonioNeural" onclick="pickVoice('pt-BR-AntonioNeural')">
            <div class="pad-top"><span>ANTONIO</span><span class="led"></span></div>
            <span class="pad-sub">MASC BR</span>
          </button>
          <button class="pad" data-v="pt-BR-ThalitaMultilingualNeural" onclick="pickVoice('pt-BR-ThalitaMultilingualNeural')">
            <div class="pad-top"><span>THALITA</span><span class="led"></span></div>
            <span class="pad-sub">MULTI BR</span>
          </button>
          <button class="pad" data-v="pt-BR-FranciscaNeural" onclick="pickVoice('pt-BR-FranciscaNeural')">
            <div class="pad-top"><span>FRANC.</span><span class="led"></span></div>
            <span class="pad-sub">FEM BR</span>
          </button>
        </div>

        <div class="fader-group">
          <div class="fader-row">
            <div class="fader-hd"><span>TTS CHAR GATE (MIN / MAX)</span><span class="fader-val" id="v-gate">0 – 420</span></div>
            <div class="gate-bar"><div class="gate-window" id="gate-win"></div></div>
            <input type="range" id="r-min" min="0" max="150" step="5" value="0" oninput="syncFaders()" />
            <input type="range" id="r-max" min="80" max="1000" step="20" value="420" oninput="syncFaders()" />
          </div>
          <div class="fader-row">
            <div class="fader-hd"><span>COMPANION MAX REC / SILENCE</span><span class="fader-val" id="v-comp">60s / 4.0s</span></div>
            <input type="range" id="r-sil" min="1.5" max="6.0" step="0.5" value="4.0" oninput="syncFaders()" />
          </div>
        </div>

        <div class="pad-row">
          <button class="pad" id="p-tts" onclick="toggleBool('tts_enabled')"><div class="pad-top"><span>TTS ON</span><span class="led"></span></div><span class="pad-sub">STREAM</span></button>
          <button class="pad" id="p-spoil" onclick="toggleBool('no_spoiler')"><div class="pad-top"><span>NO SPOIL</span><span class="led"></span></div><span class="pad-sub">GUARD</span></button>
          <button class="pad" id="p-name" onclick="toggleBool('no_name')"><div class="pad-top"><span>NO NAME</span><span class="led"></span></div><span class="pad-sub">CLEAN</span></button>
        </div>
      </section>
    </div>

    <div class="face-bottom">
      <div class="key-map">
        <span>ORBWEAVER [MAIN]:</span>
        <span><b>16</b> C-c</span>
        <span><b>17</b> M-g (COMPANION)</span>
        <span><b>18</b> M-r (WHISPER)</span>
        <span><b>19</b> C-v</span>
      </div>
      <div class="key-map">
        <span id="live-status">CONNECTED // 127.0.0.1:18765</span>
      </div>
    </div>
  </div>
  <div id="toast" class="toast"></div>

  <script>
    let st = {};
    let saveTimer = null;
    const PRESET_ORDER = ['fast', 'balanced', 'accurate'];
    const PRESET_NAMES = { fast: 'SMALL B1', balanced: 'TURBO B1', accurate: 'TURBO B3' };

    async function loadState() {
      const r = await fetch('/api/rack', { cache: 'no-store' });
      st = await r.json();
      render();
    }
    function scheduleAutoSave(delay = 0) {
      if (saveTimer) clearTimeout(saveTimer);
      if (delay <= 0) {
        commit(true);
      } else {
        saveTimer = setTimeout(() => commit(true), delay);
      }
    }
    function pickEngine(v) { st.engine = v; render(); scheduleAutoSave(0); }
    function pickVoice(v) { st.voice = v; render(); scheduleAutoSave(0); }
    function pickTarget(v) { st.target = v; render(); scheduleAutoSave(0); }
    function toggleBool(k) { st[k] = !st[k]; render(); scheduleAutoSave(0); }
    function cyclePreset() {
      const i = PRESET_ORDER.indexOf(st.preset || 'balanced');
      st.preset = PRESET_ORDER[(i + 1) % PRESET_ORDER.length];
      render();
      scheduleAutoSave(0);
    }
    function syncFaders() {
      st.ducking_pct = Number(document.getElementById('r-duck').value);
      st.comp_margin = Number(document.getElementById('r-tail').value);
      st.tts_min = Number(document.getElementById('r-min').value);
      st.tts_max = Number(document.getElementById('r-max').value);
      st.comp_silence = Number(document.getElementById('r-sil').value);
      render();
      scheduleAutoSave(300);
    }

    function render() {
      document.querySelectorAll('#eng-pads .pad').forEach(p => p.classList.toggle('on', p.dataset.v === st.engine));
      document.querySelectorAll('#vox-pads .pad').forEach(p => p.classList.toggle('on', p.dataset.v === st.voice));
      document.getElementById('preset-txt').textContent = PRESET_NAMES[st.preset] || 'TURBO B1';

      document.getElementById('p-clip').classList.toggle('on', !!st.clipboard);
      document.getElementById('p-prim').classList.toggle('on', !!st.primary);
      document.getElementById('p-type').classList.toggle('on', !!st.auto_type);
      document.getElementById('p-send').classList.toggle('on', !!st.auto_send);
      document.getElementById('p-tts').classList.toggle('on', !!st.tts_enabled);
      document.getElementById('p-spoil').classList.toggle('on', !!st.no_spoiler);
      document.getElementById('p-name').classList.toggle('on', !!st.no_name);

      const rp = document.getElementById('route-pads');
      rp.innerHTML = (st.targets || []).map(t => `
        <button class="pad ${st.target === t.id ? 'on' : ''}" onclick="pickTarget('${t.id.replace(/'/g, "\\'")}')">
          <div class="pad-top"><span>${t.label}</span><span class="led"></span></div>
          <span class="pad-sub">${t.sub}</span>
        </button>
      `).join('');

      document.getElementById('r-duck').value = st.ducking_pct ?? 70;
      document.getElementById('r-tail').value = st.comp_margin ?? 2.0;
      document.getElementById('r-min').value = st.tts_min ?? 0;
      document.getElementById('r-max').value = st.tts_max ?? 420;
      document.getElementById('r-sil').value = st.comp_silence ?? 4.0;

      document.getElementById('v-duck').textContent = (st.ducking_pct ?? 70) + '%';
      document.getElementById('v-tail').textContent = Number(st.comp_margin ?? 2.0).toFixed(1) + 's';
      document.getElementById('v-gate').textContent = `${st.tts_min ?? 0} – ${st.tts_max ?? 420}`;
      const maxRecLabel = (!st.comp_max_rec || Number(st.comp_max_rec) <= 0) ? '∞' : `${st.comp_max_rec}s`;
      document.getElementById('v-comp').textContent = `${maxRecLabel} / ${Number(st.comp_silence ?? 4.0).toFixed(1)}s`;

      const lPct = Math.min(95, ((st.tts_min ?? 0) / 1000) * 100);
      const rPct = Math.min(100, ((st.tts_max ?? 420) / 1000) * 100);
      const gw = document.getElementById('gate-win');
      gw.style.left = lPct + '%';
      gw.style.width = Math.max(4, rPct - lPct) + '%';

      document.getElementById('lcd-eng').textContent = (st.engine || 'cloud').toUpperCase();
      document.getElementById('lcd-out').textContent = (st.target || 'active').toUpperCase();
      const vShort = (st.voice || 'Antonio').split('-')[2]?.replace('Neural', '').replace('Multilingual', '').toUpperCase() || 'ANTONIO';
      document.getElementById('lcd-vox').textContent = vShort;
      document.getElementById('lcd-gate').textContent = `${st.tts_min ?? 0}-${st.tts_max ?? 420}`;
    }

    let toastTimer = null;
    async function commit(auto = false) {
      const r = await fetch('/api/rack', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(st)
      });
      if (r.ok) {
        st = await r.json();
        render();
        const t = document.getElementById('toast');
        t.textContent = auto
          ? 'AUTO-SAVED // APLICADO & WAYBAR ATUALIZADA'
          : 'WRITE OK // CONFIG SALVA & WAYBAR ATUALIZADA';
        t.classList.add('show');
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(() => t.classList.remove('show'), 1800);
      }
    }
    loadState();
  </script>
</body>
</html>
"""
