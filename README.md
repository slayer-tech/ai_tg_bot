# AI Telegram Autoposting SaaS

Гибридная платформа автопостинга на базе ИИ и контент-планировщика.

## Стек

- **Python 3.10+**, **Aiogram 3.x** (бот — только каналы + кнопка Mini App)
- **FastAPI** + **uvicorn** (REST API для Mini App)
- **React + Vite** Mini App — отдельный репозиторий `ai-tg-bot-miniapp` (GitHub Pages)
- **TGData.io** (парсинг публичных каналов)
- **PostgreSQL** + **SQLAlchemy async** + **asyncpg** + **pgvector**
- **APScheduler** (планировщик)
- **Claude Sonnet 4.6** — рерайт · **DeepSeek v4 flash** — реклама + категории · **GPT 5.4 nano** — vision/fallback · **GPT Image 2** — картинки

## Быстрый старт

### 1. PostgreSQL

```bash
docker compose up -d
```

### 2. Окружение

```bash
cp .env.example .env
# BOT_TOKEN, MINI_APP_URL, CORS_ORIGINS, API-ключи
```

### 3. Зависимости

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 4. Запуск (бот + API)

```bash
python main.py
```

API слушает `API_HOST:API_PORT` (по умолчанию `0.0.0.0:8080`).

### 5. Tunnel для Mini App (dev / без домена)

```bash
./scripts/tunnel.sh
```

Скопируйте HTTPS URL:

- `.env` → `API_PUBLIC_URL=https://xxxx.trycloudflare.com`
- `.env` → `CORS_ORIGINS=https://youruser.github.io,http://localhost:5173`
- Mini App `.env.production` → `VITE_API_URL=<тот же URL>`

### 6. Mini App (фронтенд)

Репозиторий рядом: `../ai-tg-bot-miniapp/`. Сборка и GitHub Pages — см. README там.

В BotFather укажите URL Mini App → `MINI_APP_URL` в `.env`.

## Архитектура

```
Telegram Chat          GitHub Pages (Mini App)         VPS / local
─────────────────      ───────────────────────         ─────────────
/start, каналы    →    React UI  ──HTTPS──►  FastAPI /api/*
WebApp кнопка          initData auth              Aiogram bot + scheduler
                                              PostgreSQL
```

```
app/
├── admin_bot/      # Aiogram: каналы, WebApp-кнопка
├── api/            # FastAPI: auth initData, REST для Mini App
├── parser/         # TGData.io: виральность, фильтры, pipeline
├── autopilot/      # Очередь, генерация, дедуп, batch API
├── ai/             # Текст, Vision, DeepSeek категории, картинки
├── scheduler/      # APScheduler: публикация, autopilot, автудаление
├── billing/        # Кредиты, подписки, заглушки оплаты
├── database/       # PostgreSQL модели + retry при deadlock
└── utils/          # Retry, вотермарки
```

## PostgreSQL

По умолчанию:

```
postgresql+asyncpg://postgres:postgres@localhost:5432/ai_tg_bot
```

Таблицы создаются автоматически при старте (`create_tables`).

## MVP-ограничения

- Платежи (Tribute / CryptoBot) — заглушки
- `FREE_TRIAL_UNLIMITED=true` — dev-тариф без лимитов
- Парсинг каналов — **TGData.io** (`TGDATA_API_KEY`)
- Часть UX ещё переносится в Mini App (старые handlers на диске, но не в боте)

## Команды бота (чат)

- `/start` — приветствие + меню
- `/menu` — каналы и кнопка «Открыть приложение»
- `/help` — справка

Весь функционал (планировщик, autopilot, настройки) — в **Mini App**.

## TGData.io

```
TGDATA_API_KEY=your_key
TGDATA_API_BASE=https://tgdata-io.p.rapidapi.com
TGDATA_RAPIDAPI_HOST=tgdata-io.p.rapidapi.com
```

Ключ: [tgdata.io](https://tgdata.io) или RapidAPI.
