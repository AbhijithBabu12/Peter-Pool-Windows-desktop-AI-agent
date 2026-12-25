<p align="center">
  <img src="frontend/public/logo.png" alt="Peter Pool Logo" width="120" />
</p>

<h1 align="center">Peter Pool</h1>

<p align="center">
  <strong>Lightweight, voice-first Windows desktop AI agent — powered by your phone, your own PC, or fast cloud brains.</strong>
</p>

<p align="center">
  <a href="#what-you-can-do-with-it">Features</a> •
  <a href="#screenshots">Screenshots</a> •
  <a href="#all-33-built-in-functions">33 Functions</a> •
  <a href="#architecture--how-we-made-it">Architecture</a> •
  <a href="#how-to-run-it">How to Run</a>
</p>

---

## Why Peter Pool?

Most desktop AI assistants either force you to run heavy 7B–14B models directly on your laptop GPU/RAM or act as passive chatbots that cannot touch your desktop safely.

**Peter Pool splits intelligence from execution:**
- **Zero local GPU required:** Offload LLM inference to an Android phone over Wi-Fi/USB (Termux + `llama.cpp`), use **Groq / Google Gemini** cloud APIs, or optionally run a local model on the same PC (**Ollama / LM Studio**).
- **Predictable Python execution:** The LLM never executes raw shell/PowerShell commands. Every request is routed through instant deterministic fast-paths (`<5ms`) or validated against **33 allowlisted desktop tools**.
- **Built for daily Windows workflow:** Always-accessible **Dynamic Island**, **Dark Floating Overlay**, **Full Console**, live streaming voice recognition with silence auto-stop, screen understanding, WhatsApp & Spotify automation, Chrome profile switching, local media playback, and persistent SQLite memory/reminders.

---

## Screenshots

### Pure-Black Dynamic Island
Compact floating top-center pill (`New Chat`, live animated `Mic` with auto-stop VAD, `Overlay`, close to tray) plus a live transparent output bubble underneath:

![Peter Pool Dynamic Island](docs/screenshots/dynamic-island.jpg)

### Dark Floating Overlay (`Ctrl+Shift+Space`)
Instant provider & model switcher (**Note 9 / Groq / Gemini**), voice & command bar, speech mute toggle, one-click copy on prompts & replies, and smooth switching between **Island ↔ Overlay ↔ Full UI**:

![Peter Pool Floating Overlay](docs/screenshots/floating-overlay.jpg)

### Full Console Workspace
Session history sidebar, live multi-agent step stream, **Workspace** drawer (**Reminders**, **Memories**, **Task Logs**), and **Pause / Resume** control:

![Peter Pool Full Console](docs/screenshots/full-console.jpg)

---

## How It Benefits Others

- **Low-spec & battery-friendly:** Designed to run cleanly on everyday 8 GB RAM laptops with no dedicated GPU.
- **Drop-in `.env` BYOK (Bring Your Own Key / Model):** Anyone can clone the repo, add their own free-tier **Groq** / **Google AI Studio** keys in `.env` (or leave keys blank and point `MOBILE_LLM_URL` to Ollama, LM Studio, or an Android Termux `llama.cpp` server).
- **Automatic multi-key failover:** Supports rotating across multiple backup keys (`GROQ_API_KEY`, `GROQ_API_KEY_2`, `GROQ_API_KEY_3`, and `GOOGLE_AI_STUDIO_API_KEY` / `2` / `3`) before seamlessly falling back to local inference.
- **Safety boundaries by design:** Blocked system binaries (`cmd.exe`, `powershell.exe`, `regedit.exe`, `diskpart.exe`), write-sandboxed workspaces (`ALLOWED_DIRECTORIES`), verified WhatsApp contact matching (won't silently message groups or non-existent contacts), and explicit user confirmation before destructive actions like deleting sent WhatsApp messages.

---

## What You Can Do With It

| Goal | Example Voice / Text Command |
| :--- | :--- |
| **Apps & Browsers** | `"open brave"`, `"open youtube.com in brave"`, `"open chrome"` → `"Mclovin"` |
| **Local Folders & Movies** | `"go to videos folder"`, `"play hail mary movie from the videos folder"` |
| **Spotify & YouTube** | `"play blinding lights on spotify"`, `"search youtube for tanmay bhat"` → `"play the video"` |
| **WhatsApp Automation** | `"message abid saying hi on whatsapp"`, `"select message saying hi"`, `"delete my last message on whatsapp"` |
| **Screen Understanding** | `"what's on my screen?"`, `"read the screen and tell me what this error says"` |
| **Files & Multi-Agent Notes** | `"open notepad and write a summary of Kakarot"`, `"create folder AI Projects"` |
| **Reminders & Memory** | `"remind me to study Python at 7 PM"`, `"remember that I prefer Python"` |
| **System & Media Keys** | `"what time is it and how is my battery?"`, `"pause it"`, `"volume up"`, `"take a screenshot"` |

---

## All 33 Built-In Functions

Peter Pool exposes **33 validated desktop tools** in [`backend/tools/registry.py`](backend/tools/registry.py):

| Category | Tools (`33` total) |
| :--- | :--- |
| **Applications & Profiles (4)** | `open_application`, `open_chrome_profile`, `close_application`, `list_known_apps` |
| **Web & Streaming Media (3)** | `open_url`, `web_search`, `play_youtube` |
| **Spotify & WhatsApp (4)** | `play_spotify`, `send_whatsapp_message`, `select_whatsapp_message`, `delete_whatsapp_message` |
| **Screen, UI & Capture (3)** | `read_screen`, `click_screen_element`, `take_screenshot` |
| **Folders, Local Media & Files (8)** | `open_folder`, `play_local_media`, `create_folder`, `create_file`, `write_file`, `read_file`, `list_files`, `search_files` |
| **Keyboard, Clipboard & Audio (5)** | `type_text`, `press_hotkey`, `media_control`, `get_clipboard`, `set_clipboard` |
| **Windows & System Info (3)** | `switch_window`, `get_current_time`, `get_system_info` |
| **Reminders (3)** | `create_reminder`, `list_reminders`, `cancel_reminder` |

---

## Architecture & How We Made It

```mermaid
flowchart TD
    UI["Win32 Per-Pixel ARGB Dynamic Island + Edge WebView2 React UI"] --> API["FastAPI Backend (127.0.0.1:8000)"]
    Voice["sounddevice + Adaptive RMS VAD + Groq Whisper / faster-whisper"] --> API
    API --> Triage["Triage Fast-Paths (<5ms deterministic routing + session memory)"]
    Triage --> Researcher["ResearcherAgent (SQLite Memory + Workspace Files)"]
    Researcher --> Router["ModelRouter (Note 9 Termux / PC Local / Groq / Gemini + Key Failover)"]
    Router --> Planner["PlannerAgent (Structured JSON ActionPlan)"]
    Planner --> Writer["WriterAgent (Grounded Note/Document Composition)"]
    Writer --> Executor["ToolExecutor (33 Validated Python + Windows UIA Tools)"]
    API --> DB["SQLite (data/agent.db: Conversations, Memories, Tasks, Reminders)"]
    DB --> Scheduler["APScheduler Background Windows Notification Loop"]
```

### Tech Stack
- **Desktop UI:** React 19, TypeScript, Vite, Tailwind CSS, Motion (`motion/react`), React Bits components (`Aurora`, `BlurText`, `SpecularButton`), Uiverse animated mic toggle, Edge **WebView2** (`pywebview` + WinForms Container Transform morphing), and a native Win32 layered per-pixel alpha **Dynamic Island** (`dynamic_island_win32.py`).
- **Backend & Orchestration:** **FastAPI** + Uvicorn streaming Server-Sent Events (`POST /agent/stream`) for real-time stage and tool-step updates across `Triage`, `Researcher`, `Planner`, `Writer`, and `Executor`.
- **Voice Pipeline:** `sounddevice` 16 kHz capture, adaptive RMS **Voice Activity Detection** (auto-stops after ~0.95s of trailing silence), live partial streaming transcription every ~0.85s, **Groq `whisper-large-v3-turbo`** with Chrome-profile & app vocabulary hints, and local `faster-whisper` (`tiny.en` / `int8`) offline fallback.
- **Windows Automation:** Direct Win32 `SendInput`, `UIAutomationCore.dll` via `comtypes` (with WebView2 COM retry resilience), `psutil`, Pillow screen grab, and **Gemini Vision** (`read_screen`) for visual screen understanding.
- **Persistence & Scheduling:** Zero-server **SQLite** (`data/agent.db`) for multi-turn chat sessions, durable preferences/facts, task execution logs, and **APScheduler** for due reminder toast notifications.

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

### Choosing Your AI Brain (`.env`)

You can switch freely inside the UI (**Note 9 / Groq / Gemini**) or run completely offline:

1. **Cloud API Keys (Fastest, Recommended):**
   Add keys from [Groq Console](https://console.groq.com/) and/or [Google AI Studio](https://aistudio.google.com/) in `.env`:
   ```env
   GROQ_API_KEY=your_groq_key
   GROQ_API_KEY_2=optional_backup_groq_key
   GROQ_API_KEY_3=optional_third_groq_key
   GOOGLE_AI_STUDIO_API_KEY=your_gemini_key
   ```
   *(Google AI Studio keys also power `read_screen` visual screen understanding.)*

2. **Local Model on the *Same PC* (Optional, 100% Offline):**
   Run **Ollama**, **LM Studio**, or `llama-server` on your laptop and point `MOBILE_LLM_URL` to localhost:
   ```env
   MOBILE_LLM_URL=http://127.0.0.1:11434/v1
   MOBILE_LLM_MODEL=qwen2.5:3b
   ```

3. **Android Phone Inference Server via Termux (Optional):**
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
- Clicking the **`×` (Close)** button in the Dynamic Island, Overlay, or Full UI minimizes Peter Pool cleanly into the **Windows System Tray** so `Ctrl+Shift+Space`, instant voice activation, and background reminder notifications stay alive.
- To exit both the UI and background `uvicorn` server completely, right-click the **Peter Pool** icon in the Windows System Tray and click **Quit Peter Pool**.

### Running Tests
```powershell
python -m pytest -v
```

---

## License
Released under the [MIT License](LICENSE).
