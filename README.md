# Time Tracker

Minimal calendar stopwatch for **Prelist**, **Mercor**, and **Content**, hosted on **Vercel** with **Neon Postgres** and a passcode lock.

## Environment Variables
- `DATABASE_URL` — Neon Postgres connection string (automatically injected by Vercel Neon integration)
- `APP_PASSWORD` — passcode required to unlock the UI and API

## Local Development

```bash
cd ~/Projects/my-github/time-tracker
uv sync
vercel env pull .env.local
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

## Deploy

```bash
vercel --prod
```

## Tests

```bash
uv run pytest
```
