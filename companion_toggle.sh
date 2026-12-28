#!/usr/bin/env bash
# companion_toggle.sh — Gatilho headless anti-duplicação e anti-truncamento (MOD+G / Tecla 17)
# - Trava atômica (flock) impede 100% execuções simultâneas ou respostas sobrepostas
# - Print direto em JPEG leve (grim -t jpeg -q 75 -s 0.5 -> ~80 KB em <80ms)
# - SoX rec (--buffer 2048) com highpass 100, silêncio folgado (4.0s) e janela de 60s
# - 2º toque na Tecla 17 muda ícone na hora (⏳) e aplica margem de 2.0s p/ não cortar o fim da frase
# - Audio ducking suave (wpctl) com restauração garantida por trap EXIT

set -u

APP_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ENV_FILE="$APP_DIR/.env"
if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE" 2>/dev/null || true
    set +a
fi
VENV_PY="$APP_DIR/.venv/bin/python"
PID_FILE="/tmp/gaming_companion_rec.pid"
STOPPING_FILE="/tmp/gaming_companion_stopping"
BUSY_LOCK="/tmp/gaming_companion_busy.lock"
STATE_FILE="/tmp/gaming_companion_state.txt"
VOL_FILE="/tmp/gaming_companion_pre_dip_vol"
AUDIO_FILE="/tmp/gaming_companion_voice.wav"
IMG_FILE="/tmp/gaming_companion_screen.jpg"
DUCKING_RATIO="${COMPANION_DUCKING_RATIO:-0.25}"
MAX_REC_SEC="${COMPANION_MAX_REC_SEC:-0}"
SILENCE_SEC="${COMPANION_SILENCE_SEC:-4.0}"
STOP_MARGIN_SEC="${COMPANION_STOP_MARGIN_SEC:-2.5}"
PTT_MARGIN_SEC="${COMPANION_PTT_MARGIN_SEC:-2.5}"

set_state() {
    printf "%s" "$1" > "$STATE_FILE"
    pkill -RTMIN+10 waybar >/dev/null 2>&1 || true
}

beep() {
    local freq="$1"
    local dur="${2:-0.06}"
    local vol="${3:-35}"
    ffplay -nodisp -autoexit -loglevel quiet -volume "$vol" -f lavfi "sine=frequency=${freq}:duration=${dur}" >/dev/null 2>&1 &
}

apply_volume_ducking() {
    if command -v wpctl >/dev/null 2>&1; then
        # Nunca sobrescreve VOL_FILE se ja existir (evita cascata de atenuacao)
        if [[ ! -f "$VOL_FILE" ]]; then
            CURRENT_VOL=$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null | awk '{print $2}')
            if [[ -n "${CURRENT_VOL:-}" ]]; then
                echo "$CURRENT_VOL" > "$VOL_FILE"
            fi
        fi
        BASE_VOL=$(cat "$VOL_FILE" 2>/dev/null || true)
        if [[ -n "${BASE_VOL:-}" ]]; then
            DIP_VOL=$(LC_ALL=C awk -v v="$BASE_VOL" -v r="$DUCKING_RATIO" 'BEGIN {printf "%.2f", v * r}')
            wpctl set-volume @DEFAULT_AUDIO_SINK@ "$DIP_VOL" >/dev/null 2>&1 || true
        fi
    fi
}

restore_volume() {
    if [[ -f "$VOL_FILE" ]]; then
        ORIGINAL_VOL=$(cat "$VOL_FILE" 2>/dev/null || true)
        if [[ -n "${ORIGINAL_VOL:-}" ]] && command -v wpctl >/dev/null 2>&1; then
            wpctl set-volume @DEFAULT_AUDIO_SINK@ "$ORIGINAL_VOL" >/dev/null 2>&1 || true
        fi
        rm -f "$VOL_FILE"
    fi
}

# Modo F12 espontâneo
if [[ "${1:-}" == "--f12" ]]; then
    exec 9>"$BUSY_LOCK"
    flock -n 9 || exit 0
    beep 740 0.06 30
    set_state "thinking"
    "$VENV_PY" "$APP_DIR/companion.py" --f12 >> /tmp/gaming_companion.log 2>&1
    exit 0
fi

# Modo reset de sessão
if [[ "${1:-}" == "--reset" ]]; then
    "$VENV_PY" "$APP_DIR/companion.py" --reset >> /tmp/gaming_companion.log 2>&1 &
    exit 0
fi

# Modo Push-to-Talk: soltar a Tecla 17 encerra a gravação com margem curta (0.45s) e envia
if [[ "${1:-}" == "--ptt-stop" ]]; then
    if [[ -f "$PID_FILE" ]] && [[ ! -f "$STOPPING_FILE" ]]; then
        REC_PID=$(cat "$PID_FILE" 2>/dev/null || true)
        if [[ -n "${REC_PID:-}" ]] && kill -0 "$REC_PID" 2>/dev/null; then
            touch "$STOPPING_FILE"
            set_state "thinking"
            beep 600 0.05 30
            sleep "$PTT_MARGIN_SEC"
            kill -SIGINT "$REC_PID" 2>/dev/null || true
            rm -f "$STOPPING_FILE"
        else
            rm -f "$PID_FILE" "$STOPPING_FILE"
        fi
    fi
    exit 0
fi

PTT_MODE=0
if [[ "${1:-}" == "--ptt-start" ]]; then
    PTT_MODE=1
    # Se já estiver gravando, não duplica
    if [[ -f "$PID_FILE" ]]; then
        exit 0
    fi
fi

# Se JÁ está gravando (modo toggle) -> 2º toque finaliza com margem de segurança de 2.0s (sem cortar o final!)
if [[ -f "$PID_FILE" ]]; then
    if [[ -f "$STOPPING_FILE" ]]; then
        exit 0
    fi
    REC_PID=$(cat "$PID_FILE" 2>/dev/null || true)
    if [[ -n "$REC_PID" ]] && kill -0 "$REC_PID" 2>/dev/null; then
        touch "$STOPPING_FILE"
        set_state "thinking"
        beep 600 0.05 30
        sleep "$STOP_MARGIN_SEC"
        kill -SIGINT "$REC_PID" 2>/dev/null || true
        rm -f "$STOPPING_FILE"
        exit 0
    else
        rm -f "$PID_FILE" "$STOPPING_FILE"
    fi
fi

# Trava exclusiva atômica: impede qualquer disparo duplicado enquanto grava/processa
exec 9>"$BUSY_LOCK"
flock -n 9 || exit 0

trap 'restore_volume; rm -f "$PID_FILE" "$STOPPING_FILE"' EXIT

rm -f "$AUDIO_FILE" "$IMG_FILE" "$STOPPING_FILE"
set_state "recording"
beep 880 0.06 35

# Print direto em JPEG reduzido (50% escala, ~80 KB em <80ms — sem PNG gigante!)
grim -t jpeg -q 75 -s 0.5 "$IMG_FILE" >/dev/null 2>&1 || grim "$IMG_FILE" >/dev/null 2>&1 || true

sleep 0.10
apply_volume_ducking

if (( PTT_MODE == 1 )); then
    notify-send -t 2000 -a "Gaming Companion" "🎙️ Push-to-Talk ativo..." "Segure a Tecla 17 enquanto fala; solte para enviar." >/dev/null 2>&1 &
    # Grava continuamente enquanto a tecla estiver pressionada (sem corte por silêncio nem teto)
    rec --buffer 2048 -q -c 1 -r 16000 "$AUDIO_FILE" highpass 100 >/dev/null 2>&1 &
elif [[ "$MAX_REC_SEC" =~ ^[0-9]+$ ]] && (( MAX_REC_SEC > 0 )); then
    notify-send -t 2000 -a "Gaming Companion" "🎙️ Companion ouvindo..." "Até ${MAX_REC_SEC}s (envia após ${SILENCE_SEC}s de silêncio ou Tecla 17)." >/dev/null 2>&1 &
    rec --buffer 2048 -q -c 1 -r 16000 "$AUDIO_FILE" highpass 100 silence 0 1 "$SILENCE_SEC" 3% trim 0 "$MAX_REC_SEC" >/dev/null 2>&1 &
else
    notify-send -t 2000 -a "Gaming Companion" "🎙️ Companion ouvindo..." "Sem limite de tempo (envia após ${SILENCE_SEC}s de silêncio ou Tecla 17)." >/dev/null 2>&1 &
    rec --buffer 2048 -q -c 1 -r 16000 "$AUDIO_FILE" highpass 100 silence 0 1 "$SILENCE_SEC" 3% >/dev/null 2>&1 &
fi
REC_PID=$!
echo "$REC_PID" > "$PID_FILE"

wait "$REC_PID" 2>/dev/null || true
sleep 0.10

restore_volume
rm -f "$PID_FILE" "$STOPPING_FILE"

set_state "thinking"
beep 520 0.06 35

"$VENV_PY" "$APP_DIR/companion.py" --audio "$AUDIO_FILE" --image "$IMG_FILE" >> /tmp/gaming_companion.log 2>&1
exit 0
