#!/usr/bin/env bash
# Публикует локальный API (порт 8080) в HTTPS для Mini App.
# Требует: brew install cloudflare/cloudflare/cloudflared
set -euo pipefail

PORT="${API_PORT:-8080}"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "Установите cloudflared: brew install cloudflare/cloudflare/cloudflared"
  exit 1
fi

echo "Tunnel → http://127.0.0.1:${PORT}"
echo "Скопируйте HTTPS URL в .env:"
echo "  API_PUBLIC_URL=<url>"
echo "  CORS_ORIGINS=<your-github-pages-url>,http://localhost:5173"
echo ""
echo "И VITE_API_URL в репо mini app (.env.production)"
echo ""

cloudflared tunnel --url "http://127.0.0.1:${PORT}"
