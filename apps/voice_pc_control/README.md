# Voice PC Control (Android Hotspot → Windows Laptop)

Control your **Windows laptop** by voice from an **Android APK** connected over your **phone's Wi-Fi hotspot** — no cloud server required, works completely offline for direct commands, and supports **100% free AI tiers** for complex multi-step tasks.

## Folder Structure

- `agent/` — Windows Python control server (FastAPI + WebSocket + UDP auto-discovery + QR pairing + safe OS executor)
- `mobile/` — Flutter Android app (Push-to-Talk voice, clickable 3×3 live screen grid, trackpad/turtle D-Pad, QR scanner, settings)

## 1. Quick Start on Windows

1. Install **Python 3.10+** (check *"Add Python to PATH"*).
2. Turn on your **Android phone's Wi-Fi Hotspot** and connect your **Windows laptop** to it.
3. Double-click **`apps\voice_pc_control\agent\start_windows.bat`**.
   - First run creates a virtual environment and installs dependencies automatically.
   - The terminal prints your **Hotspot IP**, **6-digit PIN**, and a **QR code**.
4. *(One-time Windows Firewall rule — run in Admin Command Prompt if your phone cannot reach the laptop)*:
   ```cmd
   netsh advfirewall firewall add rule name="VoicePCControl-TCP" dir=in action=allow protocol=TCP localport=8765 profile=private
   netsh advfirewall firewall add rule name="VoicePCControl-UDP" dir=in action=allow protocol=UDP localport=8766 profile=private
   ```

## 2. Install & Pair on Android

1. Install the APK (`app-release.apk` from GitHub Actions artifact `voice-pc-control-android-arm64-apk` or built via `flutter build apk --release --target-platform android-arm64`).
2. Open **Voice PC Control** → **Connect** tab.
3. Either tap **Scan Laptop QR Code** (fastest), tap **Scan Hotspot** (auto-discovery), or enter the IP + 6-digit PIN.

## 3. What You Can Say

### Turtle Pointer & Mouse
- *"Move turtle left"*, *"Move pointer up a little"*, *"Move right 250 pixels"*
- *"Move mouse to center / top left / bottom right / taskbar"*
- *"Click"*, *"Double click"*, *"Right click"*, *"Hold mouse"*, *"Release"*
- *"Scroll down"*, *"Scroll up a lot"*
- *"Show grid"* → laptop sends a live screenshot with numbered tiles `1–9` → say *"Click 5"* (or tap a tile on your phone!)

### Windows Search, Apps & UI Clicking
- *"Go to Windows search and search for Calculator"*
- *"Open Chrome / Edge / VS Code / Notepad / File Explorer / Settings / Task Manager"*
- *"Search YouTube for lo-fi beats"*, *"Google python tutorials"*
- *"Click Save button"* / *"Click Search"* (uses Windows UI Automation)

### Keyboard, Media, Volume, Brightness & Power
- *"Type hello world and press enter"*
- *"Copy"*, *"Paste"*, *"Undo"*, *"Select all"*, *"New tab"*, *"Close tab"*, *"Switch window"*, *"Show desktop"*
- *"Set volume to 45%"*, *"Volume up"*, *"Mute"*, *"Play / Pause"*, *"Next song"*, *"Brightness down"*
- *"Lock laptop"* (immediate)
- *"Sleep"*, *"Restart"*, *"Shut down"* (shows a safety confirmation dialog on your phone)

## 4. Optional 100% Free AI Setup (Multi-Step Commands)

Copy `agent/.env.example` to `agent/.env` and pick any zero-cost option:

1. **Ollama (100% Free & Offline on Laptop)** — install [Ollama](https://ollama.com) and run:
   ```cmd
   ollama pull qwen2.5:3b
   ```
2. **Google Gemini Free Tier** — get a free API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and set `GEMINI_API_KEY=...` (no credit card required; also supports optional screenshot vision when enabled in Settings).
3. **Groq Free Tier** — set `GROQ_API_KEY=...` from [console.groq.com/keys](https://console.groq.com/keys).
4. **OpenRouter Free Tier** — set `OPENROUTER_API_KEY=...` with any `:free` model.

By default (`VPC_AI_MODE=auto`), simple commands run via **Tier 1 Offline Rules (0 ms)**, and only complex multi-step commands fall through to Ollama or your configured free cloud key.

## 5. Run Tests

```bash
# Python agent unit tests
cd apps/voice_pc_control
python3 -m unittest discover -s agent/tests -v

# Flutter analyze & tests
cd apps/voice_pc_control/mobile
flutter analyze && flutter test
```
