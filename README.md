# 🎛️ Gaming Companion · Voice Rack (VC-02)

**Assistente multimodal de voz e chat em tempo real para desktop Linux (Wayland / Niri) com interface estilo rack de áudio, salas persistentes por jogo, audio ducking PipeWire e integração Waybar.**

<p align="left">
  <img src="https://img.shields.io/badge/Status-Ativo-22c55e?style=flat-square" alt="Status"/>
  <img src="https://img.shields.io/badge/Stack-Python%20%2B%20Gemini%20%2B%20Edge--TTS-ff5c1a?style=flat-square" alt="Stack"/>
  <img src="https://img.shields.io/badge/OS-Linux%20Wayland%20(PipeWire)-1b1e24?style=flat-square" alt="Linux Wayland"/>
  <a href="https://github.com/jeronimo-jrsilva"><img src="https://img.shields.io/badge/Jero%20Labs-@jero.labs-121316?style=flat-square&logo=github&logoColor=white" alt="Jero Labs"/></a>
  <img src="https://img.shields.io/badge/License-MIT-2c313b?style=flat-square" alt="License MIT"/>
</p>

---

## 🎯 Problema & Solução

Alternar janelas (`Alt+Tab`) durante uma partida ou fluxo intenso no desktop Linux para consultar dicas, lore ou conversar com uma IA quebra completamente a imersão.

O **Gaming Companion · Voice Rack** resolve isso em 1 atalho de teclado: captura **áudio + screenshot leve da tela (`grim` JPEG ~80 KB)** com **audio ducking automático via PipeWire (`wpctl`)**, envia para o **Gemini multimodal**, responde em **voz neural (`edge-tts`)** e sincroniza tudo num **Chat Web multi-sala** + painel de controle **VC-02 // Voice Rack** com visual inspirado em mesas/racks de áudio.

---

## 🏗️ Arquitetura

```mermaid
flowchart LR
    Key["⌨️ Atalho / Tecla PTT\n(companion_toggle.sh · flock)"] --> Capture["🎙️ SoX + 📸 grim JPEG\n(+ PipeWire Ducking wpctl)"]
    Capture --> Core["🧠 companion.py\n(Gemini Multimodal API)"]
    Core --> TTS["🔊 Edge-TTS Neural\n(ffplay resposta em voz)"]
    Core --> Store["💾 sessions_store.py\n(Salas por Jogo Steam / Niri)"]
    Store <--> Server["🌐 chat_server.py\n(127.0.0.1:18765)"]
    Server --> ChatUI["💬 Chat UI\n(chat_ui.html)"]
    Server --> RackUI["🎛️ Voice Rack VC-02\n(rack_ui.py)"]
    Core -.->|SIGRTMIN+10| Waybar["📊 Waybar Status"]
```

---

## ✨ Funcionalidades Principais

- **Gatilho Headless Blindado (`flock`):** modo **Push-to-Talk** ou **Toggle** com margem anti-truncamento no fim das frases e proteção contra disparos simultâneos.
- **Audio Ducking Automático (PipeWire / `wpctl`):** reduz o volume do jogo/sistema enquanto você fala e restaura exatamente o volume anterior via `trap EXIT` (zero queda cumulativa).
- **Visão de Tela Leve + Modo F12 Steam:** captura JPEG compacto (`<80ms`) da tela atual ou comenta automaticamente a última screenshot F12 da Steam.
- **Salas Multi-Sessão (`sessions_store.py`):** detecta automaticamente o jogo Steam ativo (via `niri msg -j windows`) e separa o histórico por sala em `~/.cache/gaming-companion/`.
- **Painel `VC-02 // VOICE RACK` (`/rack`):** interface web de estética hardware para ajustar voz neural, velocidade, volume, ducking, timeouts e perfil do Whisper em tempo real.
- **Integração Waybar & Wofi:** indicador de estado vivo (`idle` / `recording` / `thinking`) e menu rápido de alternância de voz e reset de sessão.

---

## 🚀 Instalação & Uso Rápido

### Pré-requisitos (Linux / Arch / CachyOS)
```bash
sudo pacman -S python sox grim ffmpeg wireplumber libnotify
# Opcional: waybar, wofi (atalhos e barra de status)
```

### Setup
```bash
git clone https://github.com/jeronimo-jrsilva/gaming-companion.git
cd gaming-companion
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Edite .env e preencha sua GEMINI_API_KEY
```

### Uso
```bash
./companion_toggle.sh          # Inicia/encerra gravação com visão de tela + resposta por voz
./companion_toggle.sh --f12    # Comenta a última screenshot F12 da Steam
./open_chat.sh                 # Abre o Chat ao Vivo (http://127.0.0.1:18765)
./open_rack.sh                 # Abre o painel VC-02 // Voice Rack (http://127.0.0.1:18765/rack)
```

---

## 📁 Estrutura do Projeto

```text
gaming-companion/
├── companion.py          # Core multimodal (Gemini API + Edge-TTS + memória de sala)
├── companion_toggle.sh   # Gatilho headless (flock, SoX, grim, PipeWire ducking)
├── chat_server.py        # Servidor HTTP local do Chat UI e do Voice Rack (:18765)
├── chat_ui.html          # Interface web multi-sala
├── rack_ui.py            # Painel VC-02 // Voice Rack (backend + UI)
├── sessions_store.py     # Persistência de salas por jogo (Steam / Niri)
├── waybar_companion.py   # Módulo de status JSON para Waybar
├── companion_menu.sh     # Menu rápido Wofi
├── open_chat.sh          # Launcher do Chat UI
├── open_rack.sh          # Launcher do Voice Rack
├── .env.example          # Modelo de configuração (sem segredos)
├── requirements.txt      # Dependências Python
├── LICENSE               # Licença MIT
└── README.md
```

---

## 👤 Autor & Ecossistema

Construído por **Jeronimo Silva** no laboratório **Jero Labs** — automação, IA prática e ferramentas reais no Linux.

- 🌐 **Vitrine Pública:** [jeronimo-jrsilva.github.io/jerolabs](https://jeronimo-jrsilva.github.io/jerolabs/)
- 💼 **LinkedIn:** [linkedin.com/in/jeronimo-jrsilva](https://www.linkedin.com/in/jeronimo-jrsilva/)
- 📸 **Instagram:** [@jero.labs](https://instagram.com/jero.labs)
- 💻 **GitHub:** [github.com/jeronimo-jrsilva](https://github.com/jeronimo-jrsilva)
