# Voice PC Control (Zero-Install Direct Mode + Hotspot Pro Mode)

Control your **Windows laptop** by voice from an **Android APK** — now with **TWO modes built into the same app**:

## Mode 1 — Direct Bluetooth Mode *(Default — ZERO PC Setup!)*
- **Nothing to install on Windows.** No `.bat`, no Python, no `.exe`, no firewall rules!
- Your Android phone connects as a standard wireless **Keyboard + Mouse + Media Remote** (`BluetoothHidDevice`).
- **Setup (15 seconds):**
  1. Open **Voice PC Control** on Android → **Connect** tab → tap **Pair New Windows PC**.
  2. On Windows: **Settings → Bluetooth & devices → Add device → Bluetooth** → select your phone.
  3. Tap the mic and speak: *"go to Windows search and search for calculator"*, *"move turtle left"*, *"double click"*, *"type hello world and press enter"*, *"volume up"*, *"pause video"*, *"lock laptop"*.

## Mode 2 — Optional Wi-Fi Hotspot Pro Mode *(Single `VoicePCControl.exe`)*
- Unlocks **live 3×3 clickable screen grid**, **Windows UI Automation click-by-label**, **exact volume/brightness %**, guarded **shutdown/restart**, and **free AI multi-step planning** (Ollama local / Gemini / Groq / OpenRouter free tier).
- Download **`VoicePCControl.exe`** from the GitHub Actions artifact (`VoicePCControl-windows-exe`) — no Python or `.bat` script needed! *(Or run `agent/start_windows.bat` if running from source.)*
- Turn on your phone hotspot, connect your laptop to it, launch `VoicePCControl.exe`, and scan the QR code in the app's **Optional: Wi-Fi Hotspot Pro Mode** section.

## Build & Test

```bash
# Python agent unit tests
cd apps/voice_pc_control
python3 -m unittest discover -s agent/tests -v

# Flutter analyze, test & APK build
cd apps/voice_pc_control/mobile
flutter analyze && flutter test
flutter build apk --release --target-platform android-arm64
```
