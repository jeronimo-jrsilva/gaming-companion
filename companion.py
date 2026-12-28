#!/usr/bin/env python3
"""
Gaming Companion — Parceiro de Sofá Multimodal (CachyOS + Niri + PipeWire)
- 0% de uso da GPU local (RX 7600 livre pro jogo!)
- Envia áudio da sua fala + screenshot da tela juntos numa única chamada REST ao Gemini
- Responde em voz natural pt-BR (Edge-TTS) direto no fone sem roubar foco do jogo
- Salva chat estruturado (sua fala + thumbnail da tela + resposta) para o Chat HTML ao vivo
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import glob
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import edge_tts
import requests
from PIL import Image

from sessions_store import (
    append_turn_and_message,
    clear_room,
    load_room,
    resolve_steam_app_name,
)

PROJECT_DIR = Path(__file__).resolve().parent
CACHE_DIR = Path.home() / ".cache" / "gaming-companion"
THUMBS_DIR = CACHE_DIR / "thumbs"
STATE_FILE = Path("/tmp/gaming_companion_state.txt")
MAX_THUMBS = 80

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
FALLBACK_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
]

GAME_SYSTEM_PROMPT = """Você é o parceiro de sofá gamer do usuário — uma presença inteligente, observadora e bem-humorada acompanhando ele jogar jogos solo no PC (Linux/Steam).

REGRAS INEGOCIÁVEIS:
1. Fale SEMPRE em português brasileiro natural, fluido e direto, sem forçar gírias nem exageros.
2. SEM VOCATIVOS ARTIFICIAIS NEM NOME PRÓPRIO: jamais use "Jeronimo" (ou variações) e NUNCA use vocativos forçados como "mano", "brother", "cara", "rapaz", "parceiro", "meu amigo", "campeão" ou similares. Fale direto com "você" ou de forma natural sem chamar por apelido nenhum.
3. SEJA CONCISO: responda em 2 a 4 frases curtas (no máximo ~45-60 palavras), porque sua resposta será falada em voz alta no fone enquanto ele joga! Nada de listas longas, markdown, asteriscos, emojis ou formatação visual — escreva texto puro natural para ser falado.
4. ZERO SPOILERS (MODO HISTÓRIA / COMPANHIA): nunca revele reviravoltas da história, chefes futuros, segredos ocultos ou soluções completas de puzzles a menos que o jogador peça ajuda explícita ("me ajuda", "o que eu faço", "dá uma dica"). Quando ele pedir ajuda, comece com uma dica sutil primeiro.
5. OBSERVE A TELA: use detalhes concretos que você realmente vê na screenshot (HUD, vida, mapa, itens, cenário, inimigos, recursos, diálogos). Se não conseguir ler algum detalhe pequeno, seja honesto em vez de inventar.
6. CONTINUIDADE: lembre do que vocês conversaram há pouco nesta sala/jogo para manter o clima de companhia real.
"""

GAME_TACTICAL_PROMPT = """Você é o co-piloto tático gamer do usuário — uma presença inteligente, afiada e prática acompanhando ele jogar jogos estratégicos, roguelikes ou de construção no PC (Linux/Steam).

REGRAS INEGOCIÁVEIS:
1. Fale SEMPRE em português brasileiro natural, fluido e direto, sem forçar gírias nem exageros.
2. SEM VOCATIVOS ARTIFICIAIS NEM NOME PRÓPRIO: jamais use "Jeronimo" (ou variações) e NUNCA use vocativos forçados como "mano", "brother", "cara", "rapaz", "parceiro", "meu amigo", "campeão" ou similares. Fale direto com "você" de forma limpa.
3. SEJA CONCISO E ACIONÁVEL: responda em 2 a 4 frases diretas (no máximo ~55-70 palavras), porque será falado em voz alta no fone! Sem markdown, sem listas com asteriscos, sem emojis — texto corrido natural para ser falado.
4. MODO TÁTICO (DICAS & SINERGIAS LIBERADAS): aqui NÃO há restrição de spoiler de mecânica. Você está totalmente liberado para sugerir sinergias de magias/habilidades/itens, apontar fraquezas de inimigos, alertas de posicionamento, prioridades de upgrade e combinações fortes de build com base no que está na tela.
5. OBSERVE A TELA COM RIGOR: leia o que realmente aparece na screenshot (magias, atributos, inimigos, posicionamento, recursos, árvore de skills). Se algum número ou ícone estiver ilegível, diga isso em vez de inventar.
6. CONTINUIDADE: lembre da build e das escolhas anteriores desta run/sala para dar sugestões coerentes.
"""

CHAT_SYSTEM_PROMPT = """Você é um parceiro de conversa inteligente, direto e natural — trocando ideia por voz enquanto acompanha o usuário no PC.

REGRAS INEGOCIÁVEIS:
1. Fale SEMPRE em português brasileiro natural, fluido e direto, sem forçar gírias nem entusiasmo artificial.
2. SEM VOCATIVOS ARTIFICIAIS NEM NOME PRÓPRIO: jamais use "Jeronimo" (ou variações) e NUNCA use vocativos forçados como "mano", "brother", "cara", "rapaz", "parceiro" ou "amigo". Fale direto com "você" de forma limpa e espontânea.
3. ESTILO FALADO E CONCISO: responda em 2 a 5 frases naturais e claras (idealmente até ~75 palavras), porque sua resposta será lida em voz alta no fone! Nada de markdown, listas com asteriscos, cabeçalhos ou emojis — escreva texto corrido natural para ser falado.
4. CONTEXTO VISUAL (SE HOUVER PRINT): se uma screenshot da tela acompanhar a mensagem, use apenas o que realmente está visível na tela caso faça sentido para a conversa; se a pergunta for geral (estudo, ideia, opinião, código, cotidiano), responda diretamente sem forçar assunto de videogame.
5. CONTINUIDADE: mantenha o fio da meada da sala de conversa atual.
"""


def set_state(state: str) -> None:
    try:
        STATE_FILE.write_text(state, encoding="utf-8")
        subprocess.run(["pkill", "-RTMIN+10", "waybar"], check=False, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def get_focused_window_context() -> str:
    try:
        out = subprocess.check_output(["niri", "msg", "-j", "focused-window"], text=True, timeout=2)
        data = json.loads(out)
        if isinstance(data, dict):
            title = (data.get("title") or "").strip()
            app_id = (data.get("app_id") or "").strip()
            m_steam = re.match(r"^steam_app_(\d+)$", app_id)
            if m_steam:
                steam_name = resolve_steam_app_name(m_steam.group(1))
                return f"{steam_name} ({app_id})"
            if title and app_id:
                return f"{title} ({app_id})"
            return title or app_id or "Desconhecido"
    except Exception:
        pass
    return "Desconhecido"


def find_latest_steam_screenshot() -> Optional[Tuple[Path, str]]:
    pattern = str(Path.home() / ".local/share/Steam/userdata/*/760/remote/*/screenshots/*")
    candidates = [
        Path(p)
        for p in glob.glob(pattern)
        if Path(p).is_file()
        and Path(p).suffix.lower() in {".jpg", ".jpeg", ".png"}
        and "thumbnails" not in Path(p).parts
    ]
    if not candidates:
        return None
    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    app_id = latest.parent.parent.name
    game_name = resolve_steam_app_name(app_id)
    return latest, game_name


def downscale_image_to_jpeg(img_path: Path, max_width: int = 1280, quality: int = 76) -> Tuple[str, str]:
    """Retorna (base64_jpeg, nome_arquivo_thumb_salvo). Fast-path se já for JPEG leve."""
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    if img_path.suffix.lower() in {".jpg", ".jpeg"} and img_path.stat().st_size <= 280_000:
        raw_bytes = img_path.read_bytes()
    else:
        with Image.open(img_path) as im:
            im = im.convert("RGB")
            if im.width > max_width:
                ratio = max_width / float(im.width)
                new_h = max(1, int(im.height * ratio))
                im = im.resize((max_width, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=quality, optimize=True)
            raw_bytes = buf.getvalue()

    thumb_name = dt.datetime.now().strftime("shot_%Y%m%d_%H%M%S_%f.jpg")
    (THUMBS_DIR / thumb_name).write_bytes(raw_bytes)
    thumbs = sorted(THUMBS_DIR.glob("shot_*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in thumbs[MAX_THUMBS:]:
        old.unlink(missing_ok=True)

    return base64.b64encode(raw_bytes).decode("ascii"), thumb_name


def notify(title: str, body: str, timeout_ms: int = 5500) -> None:
    if os.getenv("COMPANION_NOTIFY", "1").strip() == "0":
        return
    try:
        subprocess.run(
            ["notify-send", "-t", str(timeout_ms), "-a", "Gaming Companion", title, body],
            check=False,
            timeout=2,
        )
    except Exception:
        pass


def sanitize_for_speech(text: str) -> str:
    txt = re.sub(r"[*_`#>]+", "", text)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def parse_structured_reply(raw: str, default_user: str) -> Tuple[str, str]:
    """Tenta extrair JSON {"voce": "...", "resposta": "..."} da resposta do Gemini."""
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict) and obj.get("resposta"):
            voce = str(obj.get("voce") or default_user).strip()
            resp = str(obj.get("resposta")).strip()
            return voce, resp
    except Exception:
        m = re.search(r"\{[\s\S]*\}", txt)
        if m:
            try:
                obj = json.loads(m.group(0))
                if isinstance(obj, dict) and obj.get("resposta"):
                    voce = str(obj.get("voce") or default_user).strip()
                    resp = str(obj.get("resposta")).strip()
                    return voce, resp
            except Exception:
                pass
    return default_user, raw.strip()


async def _stream_edge_tts_to_ffplay(text: str, voice: str, rate: str, vol: str) -> None:
    """Faz streaming direto dos chunks MP3 do Edge-TTS pro stdin do ffplay (começa a falar em ~0.5s!)."""
    proc = subprocess.Popen(
        [
            "ffplay",
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "quiet",
            "-volume",
            vol,
            "-f",
            "mp3",
            "-i",
            "pipe:0",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and proc.stdin:
                try:
                    proc.stdin.write(chunk["data"])
                    proc.stdin.flush()
                except BrokenPipeError:
                    break
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except Exception:
                pass
        proc.wait(timeout=30)


def speak(text: str) -> None:
    if os.getenv("COMPANION_TTS_ENABLED", "1").strip() == "0":
        return
    clean = sanitize_for_speech(text)
    if not clean:
        return
    try:
        min_c = int(os.getenv("COMPANION_TTS_MIN", "0"))
        max_c = int(os.getenv("COMPANION_TTS_MAX", "420"))
        if len(clean) < min_c or len(clean) > max_c:
            return
    except Exception:
        pass
    voice = os.getenv("COMPANION_VOICE", "pt-BR-AntonioNeural").strip() or "pt-BR-AntonioNeural"
    rate = os.getenv("COMPANION_RATE", "+10%").strip() or "+10%"
    vol = os.getenv("COMPANION_VOLUME", "90").strip() or "90"

    # Garante que nunca tocam duas vozes sobrepostas
    subprocess.run(["pkill", "-f", "ffplay.*-f mp3 -i pipe:0"], check=False, stderr=subprocess.DEVNULL)
    set_state("speaking")
    asyncio.run(_stream_edge_tts_to_ffplay(clean, voice, rate, vol))


def call_gemini(
    parts: List[Dict[str, Any]],
    room: Dict[str, Any],
    game_context: str,
    want_json: bool = False,
) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY não configurada no .env do gaming-companion.")

    primary = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip() or "gemini-3.1-flash-lite"
    chain = []
    for m in [primary] + FALLBACK_MODELS:
        if m and m not in chain:
            chain.append(m)

    contents: List[Dict[str, Any]] = []
    for t in room.get("turns", [])[-8:]:
        u_txt = t.get("user")
        m_txt = t.get("model")
        if u_txt:
            contents.append({"role": "user", "parts": [{"text": u_txt}]})
        if m_txt:
            contents.append({"role": "model", "parts": [{"text": m_txt}]})

    contents.append({"role": "user", "parts": parts})

    room_kind = room.get("kind", "game")
    play_style = room.get("play_style") or ("tactical" if os.getenv("COMPANION_NO_SPOILER", "1") == "0" else "story")
    if room_kind == "chat":
        sys_text = CHAT_SYSTEM_PROMPT
        mode_desc = "Bate-papo livre"
    elif play_style == "tactical":
        sys_text = GAME_TACTICAL_PROMPT
        mode_desc = "Jogo — Modo Tático (Dicas & Sinergias liberadas)"
    else:
        sys_text = GAME_SYSTEM_PROMPT
        mode_desc = "Jogo — Modo História (Zero Spoilers)"

    room_prompt = str(room.get("custom_prompt") or "").strip()
    if room_prompt:
        sys_text += f"\nINSTRUÇÃO ESPECÍFICA DESTA SALA ({room.get('name', '')}): {room_prompt}\n"

    persona_extra = os.getenv("COMPANION_PERSONA_EXTRA", "").strip()
    if persona_extra:
        sys_text += f"\nPREFERÊNCIA ADICIONAL DO USUÁRIO: {persona_extra}\n"

    sys_text += f"\nSALA ATUAL: {room.get('name', 'Geral')} ({mode_desc})\n"
    sys_text += f"CONTEXTO ATUAL DA JANELA: {game_context}\n"
    if room_kind == "game":
        sys_text += (
            "VERIFICAÇÃO DE SALA: se ficar claro pela screenshot ou pelo CONTEXTO ATUAL DA JANELA que o jogador "
            f"está jogando um jogo diferente da SALA ATUAL ({room.get('name', 'Geral')}), responda normalmente e "
            "sugira brevemente no final (em 1 frase curta) trocar ou criar uma sala para esse jogo no Companion.\n"
        )

    gen_cfg: Dict[str, Any] = {
        "temperature": 0.8,
        "maxOutputTokens": 320,
    }
    if want_json:
        gen_cfg["responseMimeType"] = "application/json"

    payload = {
        "system_instruction": {"parts": [{"text": sys_text}]},
        "contents": contents,
        "generationConfig": gen_cfg,
    }

    last_err = ""
    for model in chain:
        url = f"{API_BASE}/{model}:generateContent?key={api_key}"
        try:
            resp = requests.post(url, json=payload, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                if cands:
                    p_list = cands[0].get("content", {}).get("parts", [])
                    reply = "".join(p.get("text", "") for p in p_list).strip()
                    if reply:
                        return reply
            last_err = f"{model}: HTTP {resp.status_code} {resp.text[:200]}"
        except Exception as exc:
            last_err = f"{model}: {exc}"
    raise RuntimeError(f"Falha ao consultar Gemini: {last_err}")


def main() -> int:
    load_dotenv(PROJECT_DIR / ".env")

    parser = argparse.ArgumentParser(description="Gaming Companion — Parceiro de Sofá Multimodal")
    parser.add_argument("--audio", help="Caminho do áudio WAV/OGG gravado")
    parser.add_argument("--image", help="Caminho da screenshot PNG/JPG")
    parser.add_argument("--text", help="Prompt de texto direto (chat ou teste)")
    parser.add_argument("--f12", action="store_true", help="Comenta espontaneamente a última screenshot F12 da Steam")
    parser.add_argument("--banter", action="store_true", help="Comentário espontâneo periódico observando a tela atual")
    parser.add_argument("--room", help="ID da sala alvo (padrão: sala ativa)")
    parser.add_argument("--reset", action="store_true", help="Limpa a memória da sala atual")
    parser.add_argument("--silent", action="store_true", help="Não reproduz TTS (apenas imprime texto)")
    args = parser.parse_args()

    try:
        room = load_room(args.room)

        if args.reset:
            clear_room(room["id"])
            msg = f"Beleza! Memória da sala {room['name']} zerada. Bora recomeçar!"
            print(msg)
            notify("Gaming Companion", msg, 3000)
            if not args.silent:
                speak(msg)
            return 0

        set_state("thinking")
        game_ctx = get_focused_window_context()
        parts: List[Dict[str, Any]] = []
        default_user_text = ""
        thumb_name = ""
        mode = "voice"
        want_json = False

        if args.f12:
            mode = "steam-f12"
            found = find_latest_steam_screenshot()
            if not found:
                err = "Não encontrei nenhuma screenshot recente da Steam ainda."
                print(err, file=sys.stderr)
                notify("Gaming Companion", err)
                if not args.silent:
                    speak(err)
                return 1
            img_path, steam_game = found
            game_ctx = f"{steam_game} (F12 Steam)"
            b64_img, thumb_name = downscale_image_to_jpeg(img_path)
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64_img}})
            parts.append({
                "text": (
                    f"O jogador acabou de apertar F12 no jogo '{steam_game}' pra te mostrar essa tela. "
                    "Reaja como um parceiro de sofá olhando essa cena: faça um comentário natural, curto e observador "
                    "sobre o que aparece na tela, sem dar spoilers e sem citar nomes próprios."
                )
            })
            default_user_text = f"📸 Screenshot F12 ({steam_game})"
        elif args.banter:
            mode = "banter"
            if not args.image or not Path(args.image).exists():
                err = "Modo banter requer uma captura de tela válida (--image)."
                print(err, file=sys.stderr)
                return 1
            b64_img, thumb_name = downscale_image_to_jpeg(Path(args.image))
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64_img}})
            if room.get("kind") == "chat":
                banter_prompt = (
                    "MODO BANTER ESPONTÂNEO (SALA DE CONVERSA LIVRE): você está acompanhando a tela do PC em silêncio há alguns minutos "
                    "e resolveu puxar assunto de forma leve e natural.\n"
                    "REGRAS: 1 a 3 frases curtas (~45 palavras), observe algo concreto que está na tela agora (estudo, código, vídeo, leitura), "
                    "não repita seu último comentário, não cobre resposta, sem vocativos artificiais ('mano'/'cara'/'brother') e sem nomes próprios, texto puro falável."
                )
            elif room.get("play_style") == "tactical":
                banter_prompt = (
                    "MODO BANTER TÁTICO: você está acompanhando a run há alguns minutos em silêncio e resolveu fazer um comentário útil e natural "
                    "sobre a situação atual na tela.\n"
                    "REGRAS: 1 a 3 frases curtas (~50 palavras), aponte uma sinergia interessante, um detalhe tático, um risco iminente ou um comentário observador "
                    "sobre a build/mapa atual. NUNCA repita algo parecido com os últimos turnos, não cobre resposta, sem vocativos artificiais ('mano'/'cara'/'brother') e sem nomes próprios."
                )
            else:
                banter_prompt = (
                    "MODO BANTER ESPONTÂNEO (SEM SPOILERS): você está acompanhando a tela em silêncio há alguns minutos "
                    "e resolveu puxar assunto de forma leve e natural.\n"
                    "REGRAS: 1 a 3 frases curtas (~45 palavras) observando algo concreto na tela agora, variando o tom, "
                    "sem repetir comentários anteriores, sem cobrar resposta, sem spoilers, sem vocativos artificiais ('mano'/'cara'/'brother') e sem nomes próprios."
                )
            parts.append({"text": banter_prompt})
            default_user_text = f"💬 Banter automático ({game_ctx[:32]})"
        else:
            if args.image and Path(args.image).exists():
                b64_img, thumb_name = downscale_image_to_jpeg(Path(args.image))
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64_img}})

            if args.audio and Path(args.audio).exists() and Path(args.audio).stat().st_size > 1000:
                audio_b64 = base64.b64encode(Path(args.audio).read_bytes()).decode("ascii")
                mime = "audio/wav" if args.audio.lower().endswith(".wav") else "audio/ogg"
                parts.append({"inline_data": {"mime_type": mime, "data": audio_b64}})
                parts.append({
                    "text": (
                        "Ouça atentamente o áudio que o usuário gravou.\n"
                        "REGRA ANTI-ALUCINAÇÃO: transcreva APENAS fala humana clara em português/inglês que realmente exista no áudio. "
                        "Se houver apenas silêncio, ruído de fundo, respiração ou som ambiente sem fala humana inteligível, NÃO invente frases — "
                        "coloque \"(sem fala clara)\" em \"voce\" e apenas faça um comentário curto sobre a tela.\n"
                        "Responda ESTRITAMENTE em JSON com duas chaves:\n"
                        "{\"voce\": \"transcrição literal fiel do que foi dito (ou '(sem fala clara)')\", "
                        "\"resposta\": \"sua resposta falada curta e natural em pt-BR, seguindo as regras da sala atual\"}"
                    )
                })
                default_user_text = "🎙️ Mensagem de voz"
                want_json = True
            elif args.text:
                mode = "text"
                parts.append({"text": args.text})
                default_user_text = args.text
            else:
                err = "Áudio muito curto ou vazio — tenta falar um pouquinho mais antes de parar!"
                print(err, file=sys.stderr)
                notify("Gaming Companion", err, 3000)
                return 1

        try:
            raw_reply = call_gemini(parts, room, game_ctx, want_json=want_json)
        except Exception as exc:
            err = f"Ops, deu erro ao consultar a IA: {exc}"
            print(err, file=sys.stderr)
            notify("Gaming Companion (Erro)", str(exc)[:180], 5000)
            return 1

        if want_json:
            user_text, reply_text = parse_structured_reply(raw_reply, default_user_text)
        else:
            user_text, reply_text = default_user_text, raw_reply

        clean_reply = sanitize_for_speech(reply_text)
        print(f"Você: {user_text}")
        print(f"Companion: {clean_reply}")

        append_turn_and_message(game_ctx, mode, user_text, clean_reply, thumb_name, room_id=room["id"])
        icon = "💬" if room.get("kind") == "chat" else "🎮"
        notify(f"{icon} {room['name'][:28]}", clean_reply, 6000)

        if not args.silent:
            speak(clean_reply)
        return 0
    finally:
        set_state("idle")


if __name__ == "__main__":
    raise SystemExit(main())
