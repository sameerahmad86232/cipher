# Uqab AI — Vercel Chat App (`koshurquran.my.id` Companion)

A standalone, zero-dependency Vercel web chat styled in the same **Emerald Atelier** palette and editorial layout as [`koshurquran.my.id`](https://koshurquran.my.id), powered by your live **Uqab 1.0 (9B)** and **Uqab 0.1 (4B)** Modal serverless endpoints.

## What's Included

- **Koshur Quran–inspired UI:** Warm illuminated paper, forest-green enamel, antique brass accents, full dark mode, responsive sidebar + mobile bottom navigation, and bidirectional RTL/LTR Kashmiri typography with a **Naskh / Nastaliq** script switcher.
- **Kashmiri Speech-to-Text (STT):** Built-in **Voice** microphone recording (up to 30s) and **Audio** clip upload (up to 2.8 MB) right inside the chat composer, powered by `IndicConformer 600M · RNNT` on your public Hugging Face Space (`Sameer0313/cipher-kashmiri-stt`) via `/api/stt` — drops editable Perso-Arabic Kashmiri directly into the prompt box without deducting a chat slot until you press Send.
- **Model switcher:** Defaults to **Uqab 1.0 (9B)** (`Qwen3.5-9B`), with one-click switching to **Uqab 0.1 (4B)**.
- **Server-side API key protection:** `UQAB_API_KEY` stays strictly inside Vercel serverless function `api/chat.js` and is never exposed to the browser.
- **Strict 3 chats/user/day limit:**
  - Enforced **server-side** in `api/chat.js` (never relies on browser `localStorage`).
  - Tracks both a signed `HttpOnly` cookie (`uqab_uid`) **and** a hashed client IP so clearing cookies alone cannot bypass the daily cap.
  - Resets daily at **00:00 IST (`Asia/Kolkata`)** with a live countdown in the UI.
  - Automatically refunds a slot if the Modal GPU returns a `5xx`/network/timeout error.
  - Supports **Upstash Redis / Vercel KV** automatically when configured (recommended for multi-instance Vercel production), with an in-memory fallback for local testing.

## Deploy on Vercel (3 Minutes)

1. Push this repo (or copy `uqab-chat/` into its own GitHub repo).
2. In Vercel: **Add New → Project**, select the repo, and set **Root Directory** to `uqab-chat` (leave Framework Preset as **Other**).
3. Add these **Environment Variables** in **Project Settings → Environment Variables**:
   - `UQAB_API_KEY` *(required)* — your Modal secret key for `uqab-api-secret`
   - `RATE_LIMIT_SECRET` *(recommended)* — any long random string used to sign user cookies & hash IPs
   - `DAILY_CHAT_LIMIT` *(optional, defaults to `3`)*
   - `UPSTASH_REDIS_REST_URL` & `UPSTASH_REDIS_REST_TOKEN` *(recommended for persistent global 3/day enforcement across Vercel serverless instances — free tier via Vercel Storage → Upstash Redis)*
   - `KV_REST_API_URL` & `KV_REST_API_TOKEN` are also auto-detected if you use Vercel KV naming.
4. Click **Deploy**.
5. Optional: Attach a subdomain under **Project Settings → Domains** (e.g., `chat.koshurquran.my.id`), then link to it from your main `koshurquran.my.id` sidebar.

> **Security note:** Without Upstash Redis / Vercel KV connected, serverless cold starts reset the in-memory counter. Connect the free Upstash Redis integration before sharing publicly.
