<p align="center">
  <img src="frontend/public/logo.png" alt="Peter Pool Logo" width="120" />
</p>

<h1 align="center">Peter Pool</h1>

<p align="center">
  <strong>Lightweight, voice-first Windows desktop AI agent — powered by your phone, your own PC, or fast cloud brains.</strong>
</p>

<p align="center">
  <a href="#what-you-can-do-with-it">Features</a> •
  <a href="#lightweight-memory--ram-footprint">Low RAM Footprint</a> •
  <a href="#screenshots">Screenshots</a> •
  <a href="#all-37-built-in-functions">37 Functions</a> •
  <a href="#architecture--how-we-made-it">Architecture</a> •
  <a href="#how-to-run-it">How to Run</a>
</p>

---

## Why Peter Pool?

Most desktop AI assistants either force you to run heavy 7B–14B models directly on your laptop GPU/RAM or act as passive chatbots that cannot touch your desktop safely.

**Peter Pool splits intelligence from execution:**
- **Zero local GPU required:** Offload LLM inference to an Android phone over Wi-Fi/USB (Termux + `llama.cpp`), use **Groq / Google Gemini** cloud APIs, or optionally run a local model on the same PC (**Ollama / LM Studio**).
- **Predictable Python execution:** The LLM never executes raw shell/PowerShell commands. Every request is routed through instant deterministic fast-paths (`<5ms`) or validated against **37 allowlisted desktop tools**.
- **Built for daily Windows workflow:** Always-accessible **Dynamic Island & Circular Punch-Hole**, **Dark Floating Overlay**, **Full Console**, live token streaming, **Image/Screenshot Drag-and-Drop & `Ctrl+V` OCR** (including drops straight onto the Punch-Hole / Island), **Hands-Free `"Hey Peter"` / `"Hi Peter"` Wake Word**, **Streaming Neural TTS with 10 Voice Personas & Barge-In**, **Primary-Only Gmail & WhatsApp App Alert Hub**, multi-channel **Reminders**, screen understanding, WhatsApp & Spotify automation, Chrome profile switching, local media playback, auto-organized `Peter_pool_screenshots` capture, File Explorer–aware file/folder creation, and SQLite FTS5 persistent memory.

---

## Lightweight Memory & RAM Footprint

Because LLM inference is offloaded to your **Note 9** or **Groq / Gemini** APIs (and the UI uses Windows' built-in **Edge WebView2** + a native Win32 layered capsule instead of bundling Electron + Chromium), Peter Pool runs comfortably on everyday 8 GB laptops alongside Spotify, Brave/Chrome, and VS Code.

Measured live in Windows 11 **Task Manager** (Private Working Set):

| Component | Task Manager RAM | Role |
| :--- | :---: | :--- |
| **FastAPI Backend (`python.exe` / Uvicorn)** | **~66 MB** | 37 tools, SQLite memory, Reminder Scheduler, WhatsApp & Gmail Alert Watchers |
| **Desktop HUD + Dynamic Island (`pythonw.exe`)** | **~121 MB** | Native Win32 per-pixel alpha Dynamic Island, System Tray, `Ctrl+Shift+Space` hotkey, mic capture |
| **Edge WebView2 UI (`WebView2: Peter Pool`)** | **~94 MB** | Hardware-accelerated React Overlay & Full Console UI |
| **Local LLM on Laptop** | **0 MB RAM / 0 MB VRAM** | Offloaded to Samsung Note 9 (`llama.cpp`) or cloud (**Groq / Gemini**) |
| **Total Active Footprint** | **~281 MB** | Full desktop assistant running continuously (less than Brave Browser) |

> **Fast-path savings:** Common commands (`"open spotify"`, `"play runaway"`, `"check my alerts"`, `"what time is it?"`, `"remind me at 7 PM"`) bypass the LLM completely (`local · fast-path`), taking near-zero CPU and zero API tokens.

---

## Screenshots

### Pure-Black Dynamic Island & Circular Punch-Hole
Compact borderless pure-black top-center capsule (`Hey Peter` wake toggle, live animated `Mic` with auto-stop VAD, `Overlay`, close to tray) that shrinks to a circular **Punch-Hole** logo when clicked—with a smooth 33 FPS mint processing arc spinner and a 6-line scrollable transparent output & alert bubble below both modes:

![Peter Pool Dynamic Island](docs/screenshots/dynamic-island.jpg)

### Dark Floating Overlay (`Ctrl+Shift+Space`)
Instant provider & model switcher (**Note 9 / Groq / Gemini**), live streamed responses, clean bottom command & voice dock (`Command | Voice | Hey Peter | New Chat | Console`), active voice transcription/execution spinner on `SpecularButton`, selectable neural reply voices, one-click copy on prompts & replies, and glitch-free transitions between **Punch-Hole ↔ Island ↔ Overlay ↔ Full UI**:

![Peter Pool Floating Overlay](docs/screenshots/floating-overlay.jpg)

### Spotify Auto-Play from Floating Overlay
Zero-LLM deterministic fast-path launching and playing tracks directly in **Spotify Desktop** with playback verification:

![Peter Pool Spotify Auto-Play](docs/screenshots/spotify-autoplay.jpg)

### YouTube Playback in Brave Browser
Browser-aware routing (`"play linus tech tips video in youtube on brave"`) resolving and starting YouTube playback directly inside **Brave**:

![Peter Pool YouTube on Brave](docs/screenshots/youtube-brave.jpg)

### Full Console Workspace
Session history sidebar, live multi-agent step stream, **Workspace** drawer (**Alerts Hub**, **Reminders**, **Memories**, **Task Logs**), and **Pause / Resume** control:

![Peter Pool Full Console](docs/screenshots/full-console.jpg)

---

## New & Core Features

- **Hands-Free Wake Word (`"Hey Peter"` / `"Hi Peter"` / `"Hey Jarvis"`):**
  - Starts **OFF** by default so the microphone is never held open on launch; toggle anytime from the **Dynamic Island (`• Hey Peter`)**, **Overlay dock**, **Full Console top bar**, or **System Tray** menu.
  - Combines `openwakeword` ONNX, **Silero VAD** neural speech gating, and adaptive room-noise-calibrated `faster-whisper` (`base.en` by default, configurable via `WAKE_WHISPER_MODEL`) without wake-prompt hallucinations, plus `whisper-large-v3` / Gemini audio fallback and `verbose_json` confidence filtering during active transcription.
- **Natural Neural TTS, 10 Voice Personas & Barge-In:**
  - Streams **Edge TTS** MP3 audio progressively into PyAV & callback `sounddevice` at your output device's native sample rate/channels (with LRU caching and offline `pyttsx3` fallback).
  - Switch between **10 Neural Voices** (`Andrew US`, `Oliver British / Jarvis-style`, `Christopher Deep`, `Guy`, `Brian`, `Aria`, `Hollie`, `William`, `Prabhat`, `Neerja`) directly in the Full Console **Top Bar**, **Active Brain** sidebar, or Overlay reply card.
  - **Voice Barge-In:** Talking while Peter Pool is speaking stops TTS playback within `<40 ms` (after speaker-echo gating) and streams straight into capturing your command.
- **Live SSE Streaming & Pure UI Morphs:**
  - Token-by-token LLM streaming (`POST /agent/stream`) updates **Punch-Hole**, **Dynamic Island**, **Overlay**, and **Full Console** in real time with clean Markdown-stripped speech/text output.
- **WhatsApp & Primary-Only Gmail App Alert Hub:**
  - **WhatsApp Watcher:** Reads WhatsApp Desktop's WebView2 UIA tree non-intrusively (works even when closed to the tray, skips WhatsApp-muted chats and outgoing `"You:"` previews, and tracks clock-timestamp + preview changes) alongside Windows `UserNotificationListener` support.
  - **Gmail Watcher (Primary Only by Default):** Persistent IMAP SSL (`UID` + `X-GM-RAW "in:inbox category:primary"` / `X-GM-LABELS`) and optional Gmail OAuth (`category:primary`) filter out Promotions, Social, Updates, and Forums automatically, with a live **`Primary Only / All Emails`** toggle in **Workspace → Alerts → Watchers**.
  - **VIP, Mute & Keyword Rules:** Built-in priority tagging for OTPs, verification codes, security alerts, and interviews, plus custom `vip`, `mute`, and `keyword` rules via UI or voice (`"mute whatsapp alerts from college group"`).
- **Reliable Multi-Channel Reminders:**
  - Handles natural phrasing in any word order (`"remind me at 10:10 am about going outside"`, `"remind me in 15 minutes to stretch"`, `"tomorrow morning"`).
  - Delivers alerts simultaneously via **Dynamic Island pop-up**, **Overlay & Full Console banners**, **System Tray balloons**, gentle **system chime**, and **Windows 11 reminder toasts** — so you never miss an alert even when Windows notifications/DND are muted.
- **Screen Understanding, UI Clicking & Drag-and-Drop Image OCR:**
  - **Drag-and-Drop / Paste / Upload OCR (`POST /vision/analyze`):** Drop an image file directly onto the **Circular Punch-Hole**, **Dynamic Island**, **Overlay**, or **Full Console** (native `WM_DROPFILES` + web dropzone), paste with **`Ctrl+V`**, or click the attach icon. Powered by **`gemini-3-flash-preview`** (`reasoning_effort="low"`) as the default OCR model over lossless high-res PNG encoding, with automatic multi-key failover to `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, and Groq `qwen/qwen3.8-27b`.
  - **`read_screen` & `click_screen_element`:** Masks Peter Pool's own overlay windows before capture, preserves visible window surroundings, and finds/clicks UI buttons, tabs, or top-bar links via Windows UIA + Gemini Vision `[0..1000]` coordinate grounding.
- **Dedicated Screenshots Folder & File Explorer–Aware Creation:**
  - **`Peter_pool_screenshots` Auto-Setup:** Every screenshot captured via `take_screenshot` is saved inside `Peter_pool_screenshots` inside your Windows **Pictures** library (auto-created on startup for any user, including OneDrive-redirected `Pictures`). Ask `"open screenshots folder"` to jump straight to it.
  - **Ask-Where File & Folder Creation:** Saying `"create a folder Demo Work"` or `"create a file todo.txt saying buy milk"` without a destination explicitly asks *"Where in File Explorer should I create ...?"* and executes cleanly once you reply (e.g., `"Desktop"` or `"in Downloads"`), or runs in one step when you name the location upfront — never dumping user files into the Peter Pool repo folder by default.

---

## How It Benefits Others

- **Low-spec & battery-friendly:** ~281 MB total Task Manager RAM with zero local GPU/VRAM requirement.
- **Drop-in `.env` BYOK (Bring Your Own Key / Model):** Clone the repo, add your own free-tier **Groq** / **Google AI Studio** keys and optional **Gmail App Password** in `.env` (or leave cloud keys blank and point `MOBILE_LLM_URL` to Ollama, LM Studio, or an Android Termux `llama.cpp` server).
- **Automatic multi-key failover:** Rotates seamlessly across multiple backup keys (`GROQ_API_KEY`, `GROQ_API_KEY_2`, `GROQ_API_KEY_3`, and `GOOGLE_AI_STUDIO_API_KEY` / `2` / `3`) before falling back to local inference.
- **Safety boundaries by design:** Blocked system binaries (`cmd.exe`, `powershell.exe`, `regedit.exe`, `diskpart.exe`), write-sandboxed workspaces (`ALLOWED_DIRECTORIES`), verified WhatsApp contact matching (won't silently message groups or non-existent contacts), and explicit user confirmation before destructive actions like deleting sent WhatsApp messages.

---

## What You Can Do With It

| Goal | Example Voice / Text Command |
| :--- | :--- |
| **App Alert Hub** | `"check my alerts"`, `"any new whatsapp alerts?"`, `"mute gmail alerts from newsletter"`, `"mark all alerts read"` |
| **Apps & Browsers** | `"open brave"`, `"open youtube.com in brave"`, `"open chrome"` → `"Mclovin"` |
| **Local Folders & Movies** | `"go to videos folder"`, `"play hail mary movie from the videos folder"` |
| **Spotify & YouTube** | `"play runaway"`, `"play linus tech tips video in youtube on brave"` |
| **WhatsApp Automation** | `"message abid saying hi on whatsapp"`, `"select message saying hi"`, `"delete my last message on whatsapp"` |
| **Screen Understanding** | `"what's on my screen?"`, `"click open auctions in the top bar"` |
| **Files & Multi-Agent Notes** | `"open notepad and write a summary of Kakarot"`, `"create folder AI Projects"` |
| **Reminders & Memory** | `"remind me at 7 PM about studying Python"`, `"remember that I prefer Python"` |
| **System & Media Keys** | `"what time is it and how is my battery?"`, `"pause it"`, `"volume up"`, `"take a screenshot"` |

---

## All 37 Built-In Functions

Peter Pool exposes **37 validated desktop tools** in [`backend/tools/registry.py`](backend/tools/registry.py):

| Category | Tools (`37` total) |
| :--- | :--- |
| **App Alert Hub (4)** | `list_alerts`, `check_alerts_now`, `add_alert_rule`, `mark_alerts_read` |
| **Applications & Profiles (4)** | `open_application`, `open_chrome_profile`, `close_application`, `list_known_apps` |
| **Web & Streaming Media (3)** | `open_url`, `web_search`, `play_youtube` |
| **Spotify & WhatsApp (4)** | `play_spotify`, `send_whatsapp_message`, `select_whatsapp_message`, `delete_whatsapp_message` |
| **Screen, UI & Capture (3)** | `read_screen`, `click_screen_element`, `take_screenshot` *(auto-saves to `<Pictures>/Peter_pool_screenshots`)* |
| **Folders, Local Media & Files (8)** | `open_folder`, `play_local_media`, `create_folder` *(File Explorer `location` + ask-where clarify)*, `create_file` *(File Explorer `location` + ask-where clarify)*, `write_file`, `read_file`, `list_files`, `search_files` |
| **Keyboard, Clipboard & Audio (5)** | `type_text`, `press_hotkey`, `media_control`, `get_clipboard`, `set_clipboard` |
| **Windows & System Info (3)** | `switch_window`, `get_current_time`, `get_system_info` |
| **Reminders (3)** | `create_reminder`, `list_reminders`, `cancel_reminder` |

---

## Architecture & How We Made It

```mermaid
flowchart TD
    UI["Win32 Per-Pixel ARGB Dynamic Island + Edge WebView2 React UI"] --> API["FastAPI Backend (127.0.0.1:8000)"]
    Voice["sounddevice + Adaptive RMS VAD + Groq Whisper / faster-whisper"] --> API
    API --> Triage["Triage Fast-Paths (<5ms deterministic routing + session/creation clarification)"]
    Triage --> Researcher["ResearcherAgent (SQLite FTS5 Memory + Workspace Files)"]
    Researcher --> Router["ModelRouter (Note 9 Termux / PC Local / Groq / Gemini + Key Failover)"]
    Router --> Planner["PlannerAgent (Native Cloud Function Calling + Local JSON Plan)"]
    Planner --> Writer["WriterAgent (Grounded Note/Document Composition)"]
    Writer --> Executor["ToolExecutor (37 Validated Python + Windows UIA Tools)"]
    API --> DB["SQLite WAL (data/agent.db: Conversations, FTS5 Memories, Tasks, Reminders, Alerts & Rules)"]
    DB --> Scheduler["ReminderScheduler (5s) + AlertManager (WhatsApp UIA / Gmail IMAP / WinToast)"]
    Scheduler --> UI
```

### Tech Stack
- **Desktop UI:** Modular React 19 + TypeScript components (`IslandView`, `OverlayView`, `ConsoleView`, `WorkspaceDrawer`, `ModelPicker`, `SpecularSendButton`, `StepBadge`) and custom hooks (`useVoiceAndTts`, `useWorkspaceSync`, `useHudBridgeSync`), built with Vite, Tailwind CSS, Motion (`motion/react`), React Bits (`SpecularButton`), Edge **WebView2** (`pywebview` + WinForms), a native Win32 layered capsule (`dynamic_island_win32.py` with `WM_DROPFILES` drag-and-drop), `hud_bridge.py`, and `tray_win32.py`.
- **Backend & Orchestration:** **FastAPI** + Uvicorn streaming Server-Sent Events (`POST /agent/stream`) across `fast_paths.py`, `ResearcherAgent`, `PlannerAgent` (native OpenAI/Groq/Gemini `tools=[...]` function calling + local JSON fallback), `WriterAgent`, `reply_formatter.py`, and `ToolExecutor`, plus `POST /vision/analyze` for OCR/image Q&A.
- **Voice Input, Wake Word & Neural TTS:** `sounddevice` 16 kHz capture, adaptive RMS **Voice Activity Detection**, `openwakeword` + Silero VAD + `base.en` wake-word spotter (`WakeWordListener`), **Groq `whisper-large-v3`** + Gemini audio fallback + local `faster-whisper` fallback, and streaming **Edge TTS** + **PyAV** + `sounddevice` `NeuralSpeaker` (`POST /voice/speak`, `GET /voice/voices`) with `<40 ms` barge-in.
- **Alert Hub & Watchers:** Persistent Gmail IMAP SSL (`imaplib` UID polling + OAuth support), WhatsApp WebView2 UIA scanner + Windows `UserNotificationListener` (`WinToastWatcher`), VIP/Mute/Keyword rules, and live Dynamic Island + Tray + WebView2 banners.
- **Windows Automation:** Direct Win32 `SendInput`, `UIAutomationCore.dll` via `comtypes` (split cleanly across `uia_helpers.py`, `spotify_actions.py`, `whatsapp_actions.py`), Windows `User Shell Folders` known-folder resolution (`files.py`), `psutil`, Pillow screen grab (`Peter_pool_screenshots`), and **Gemini Vision** (`read_screen` / `click_screen_element`) for visual screen understanding.
- **Persistence & Scheduling:** Zero-server **SQLite** in WAL mode (`data/agent.db`) with **FTS5** full-text memory indexing (`memories_fts`), multi-turn chat sessions, task logs, reminders, alerts, and rules.

---

## How to Run It

### Prerequisites (Windows 10 / 11)
- **Python 3.10+** (including `pythonw.exe`)
- **Node.js 18+ & npm** (to compile the React UI into `frontend/dist`)
- **Microsoft Edge WebView2 Runtime** (pre-installed on Windows 11)

### Option A — 1-Click Windows Setup
1. Clone the repository:
   ```powershell
   git clone <your-repo-url>
   cd "Peter Pool"
   ```
2. Run the setup helper (installs Python packages, builds `frontend/dist`, creates `.env` from `.env.example`, and installs Desktop & Start Menu shortcuts):
   ```powershell
   .\setup.bat
   ```
3. Open `.env` and configure **at least one** brain option below, then double-click the **Peter Pool** Desktop icon (`Ctrl+Shift+Space` toggles Overlay/Island anytime).

### Option B — Manual Setup
```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

cd frontend
npm install
npm run build
cd ..

copy .env.example .env
python install_shortcuts.py
pythonw launch_peter_pool.pyw
```

---

### Configuring AI Brains & App Alerts (`.env`)

You can switch brains freely inside the UI (**Note 9 / Groq / Gemini**) or run completely offline:

1. **Cloud API Keys (Fastest, Recommended):**
   Add keys from [Groq Console](https://console.groq.com/) and/or [Google AI Studio](https://aistudio.google.com/) in `.env`:
   ```env
   GROQ_API_KEY=your_groq_key
   GROQ_API_KEY_2=optional_backup_groq_key
   GROQ_API_KEY_3=optional_third_groq_key
   GOOGLE_AI_STUDIO_API_KEY=your_gemini_key
   ```
   *(Google AI Studio keys also power `read_screen` visual screen understanding and vision coordinate clicking.)*

2. **Gmail & WhatsApp Alerts (Optional):**
   - **WhatsApp:** Works automatically whenever WhatsApp Desktop is running (turn **Windows Settings → System → Notifications** ON if you want instant alerts while WhatsApp is closed in the tray).
   - **Gmail:** Add your Gmail address and a 16-character [Google App Password](https://myaccount.google.com/apppasswords) either in **Workspace → Alerts → Watchers** or in `.env` (Primary Inbox filtering is enabled by default and can be toggled live in the UI):
     ```env
     GMAIL_EMAIL=you@gmail.com
     GMAIL_APP_PASSWORD=your_16_char_app_password
     GMAIL_PRIMARY_ONLY=true
     ```

3. **Hands-Free Wake Word, STT & Neural Voice Defaults (Optional):**
   Wake word starts `false` by default and can be toggled anytime from the UI; you can also customize speech & TTS defaults in `.env`:
   ```env
   WAKE_WORD_ENABLED=false
   WAKE_WHISPER_MODEL=base.en
   STT_MODEL=whisper-large-v3
   GEMINI_AUDIO_FALLBACK=true
   OCR_MODEL=gemini-3-flash-preview
   TTS_VOICE=en-US-AndrewNeural
   ```

4. **Local Model on the *Same PC* (Optional, 100% Offline):**
   Run **Ollama**, **LM Studio**, or `llama-server` on your laptop and point `MOBILE_LLM_URL` to localhost:
   ```env
   MOBILE_LLM_URL=http://127.0.0.1:11434/v1
   MOBILE_LLM_MODEL=qwen2.5:3b
   ```

5. **Android Phone Inference Server via Termux (Optional):**
   On your Android phone in Termux (`llama.cpp`):
   ```bash
   termux-wake-lock
   cd ~/llama.cpp
   ./build/bin/llama-server -m ~/models/qwen2.5-1.5b-q4_k_m.gguf -c 2048 -t 4 -tb 4 --host 0.0.0.0 --port 8080
   ```
   - Over Wi-Fi/Hotspot: check `ip -4 addr show wlan0` and set `MOBILE_LLM_URL=http://<PHONE_IP>:8080/v1` in `.env` (or update it live inside **Full UI → Active Brain → ⚙ Connection Settings**).
   - Over USB cable (works anywhere with no IP changes): run `adb forward tcp:8080 tcp:8080` and use `http://127.0.0.1:8080/v1`.

---

### System Tray & Closing Behavior
- Clicking the **`×` (Close)** button in the Dynamic Island, Overlay, or Full UI minimizes Peter Pool cleanly into the **Windows System Tray** so `Ctrl+Shift+Space`, instant voice activation, background WhatsApp/Gmail watchers, and reminder alerts stay alive.
- To exit both the UI and background `uvicorn` server completely, right-click the **Peter Pool** icon in the Windows System Tray and click **Quit Peter Pool**.

### Running Tests
```powershell
python -m pytest -v
```
*(58 automated tests across `tests/test_agent.py`, `tests/test_apps.py`, `tests/test_alerts.py`, and `tests/test_voice_tts.py` covering agent routing, native cloud tool calling, File Explorer–aware creation, `Peter_pool_screenshots` setup, FTS5 memory, streaming, reminders, alert hub, Gmail Primary filtering, Dynamic Island / Punch-Hole & OCR drag-and-drop, wake-word detection, and Neural TTS endpoints.)*

---

## License
Released under the [MIT License](LICENSE).
