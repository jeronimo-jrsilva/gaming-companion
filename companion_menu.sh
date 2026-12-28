#!/usr/bin/env bash
# companion_menu.sh — Menu rápido Wofi (clique direito no ícone da Waybar)

APP_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ENV_FILE="$APP_DIR/.env"

CURRENT_VOICE=$(grep -E '^COMPANION_VOICE=' "$ENV_FILE" 2>/dev/null | cut -d= -f2)
[[ -z "$CURRENT_VOICE" ]] && CURRENT_VOICE="pt-BR-AntonioNeural"

CHOICE=$(printf "💬 Abrir Chat ao Vivo (HTML)\n📸 Comentar última F12 da Steam\n🎙️ Alternar Voz (atual: %s)\n🗑️ Zerar Memória da Sessão" "$CURRENT_VOICE" | wofi --dmenu --prompt "🎮 Gaming Companion")

case "$CHOICE" in
    "💬 Abrir Chat"*)
        bash "$APP_DIR/open_chat.sh"
        ;;
    "📸 Comentar"*)
        bash "$APP_DIR/companion_toggle.sh" --f12
        ;;
    "🎙️ Alternar Voz"*)
        if [[ "$CURRENT_VOICE" == "pt-BR-AntonioNeural" ]]; then
            NEXT="pt-BR-ThalitaMultilingualNeural"
        else
            NEXT="pt-BR-AntonioNeural"
        fi
        sed -i "s|^COMPANION_VOICE=.*|COMPANION_VOICE=$NEXT|" "$ENV_FILE"
        notify-send -t 3000 -a "Gaming Companion" "🎙️ Voz alterada" "Nova voz: $NEXT"
        ;;
    "🗑️ Zerar"*)
        bash "$APP_DIR/companion_toggle.sh" --reset
        ;;
esac
