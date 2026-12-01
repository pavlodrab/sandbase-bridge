# sandbase-bridge

Регистрация аккаунтов **SandBase** (`sandbase.ai`) через GitHub и
OpenAI-совместимый шлюз к пулу их ключей.

```
sandbase-bridge/
├── register/   ← реггер: Turnstile в Camoufox + OAuth по HTTP → ключ
└── bridge/     ← шлюз (:12062), пул ключей с hot-reload
```

## Что даёт SandBase

| Что | Сколько |
|---|---|
| Стартовый кредит новому аккаунту | **$1** (начисляют не всем — чаще на чистый residential-IP; на «грязном» IP приходит $0) |
| Бесплатные вызовы data-API | **100 в день** на организацию (общий пул, сброс в 00:00 UTC) |
| Бесплатная модель | `deepseek/deepseek-v4.1-flash:free` — **$0**, **30 запросов/мин** |
| Оплата моделей | по ценам провайдеров, с баланса; подписки нет |
| Бонус первого пополнения | +25% (до $1000) |
| Лимиты после пополнения | 60/мин после $10 (Silver), 200/мин после $100 (Gold), 500/мин после $500 (Platinum) |

Бесплатная модель работает только при ненулевом балансе: на аккаунте с $0
даже `:free` отвечает `402 insufficient credit`.

## Каталог моделей (131)

Полный список отдаёт `GET /v1/models`. По провайдерам:

- **OpenAI (40):** `gpt-4.1`, `gpt-4.1-mini`, `gpt-4.1-nano`, `gpt-4o`, `gpt-4o-mini`, `gpt-5`, `gpt-5-mini`, `gpt-5.1`, `gpt-5.1-codex`, `gpt-5.2`, `gpt-5.3-codex`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.4-nano`, `gpt-5.5`, `gpt-5.5-pro`, `gpt-5.6-luna`, `gpt-5.6-luna-pro`, `gpt-5.6-sol`, `gpt-5.6-sol-pro`, `gpt-5.6-terra`, `gpt-5.6-terra-pro`, `gpt-6-astra`, `gpt-6-astra-pro`, `gpt-6-luna`, `gpt-6-luna-pro`, `gpt-6-sol`, `gpt-6-sol-pro`, `gpt-6.1-sol`, `gpt-6.1-sol-pro`, `gpt-6.1-terra`, `gpt-6.1-terra-pro`, `gpt-6.2-astra`, `gpt-6.2-astra-pro`, `gpt-6.2-sol`, `gpt-6.2-sol-pro`, `gpt-oss-120b`
- **Anthropic (15):** `claude-fable-5`, `claude-fable-5.1`, `claude-fable-5.2`, `claude-haiku-4.5`, `claude-haiku-5.5`, `claude-opus-4.5`, `claude-opus-4.6`, `claude-opus-4.7`, `claude-opus-4.8`, `claude-opus-5`, `claude-opus-5.5`, `claude-sonnet-4.5`, `claude-sonnet-4.6`, `claude-sonnet-5`, `claude-sonnet-5.5`
- **Google (20):** `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.5-pro`, `gemini-3-flash-preview`, `gemini-3-pro-image`, `gemini-3.1-flash-image`, `gemini-3.1-flash-lite`, `gemini-3.1-pro-preview`, `gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.6-flash`, `gemini-3.7-flash`, `gemini-3.8-flash`, `gemini-4-argon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-nano-banana-2.1`
- **DeepSeek (10):** `deepseek-chat`, `deepseek-v3.2`, `deepseek-v4-flash`, `deepseek-v4-flash-vision-exp`, `deepseek-v4-pro`, `deepseek-v4.1-flash`, `deepseek-v4.1-flash-economy`, `deepseek-v4.1-flash:free`
- **Alibaba Qwen (18):** `qwen3.8-max`, `qwen3.8-max-prime`, `qwen3.8-2.4t-a95b`, `qwen3.8-27b`, `qwen3.7-max`, `qwen3.7-plus`, `qwen3.7-flash`, `qwen3.6-plus`, `qwen3.6-27b`, `qwen3.5-35b-a3b`, `qwen4-max`, `qwen2.5-vl-72b-instruct`, `qwen3-vl-235b-a22b-instruct` и др.
- **Moonshot (4):** `kimi-k2.5`, `kimi-k2.6`, `kimi-k3`, `kimi-k3.1-pro`
- **Z-AI (5):** `glm-4.5-air`, `glm-5.2`, `glm-5.3`, `glm-5.3-flash`, `glm-5.3-flashx`
- **MiniMax (4):** `minimax-m2.5`, `minimax-m2.7`, `minimax-m3`, `minimax-m3.1-flash`
- **xAI (4):** `grok-4.3`, `grok-4.5`, `grok-4.6`, `grok-4.7`
- **Tencent (4):** `hy3`, `hy4`, `hy4-flash`, `hy4-preview`
- **Прочие:** `llama-3.3-70b-instruct` (Meta), `seed-2.1-pro` (ByteDance), `step-5-preview` (StepFun), `mimo-v2.6-flash` / `mimo-v2.6-pro` (Xiaomi), `jev-1.13` / `jev-1.14` (Typesafe)

Плюс data-API (search/social/commerce/SEO): `POST /v1/api/exa/search`,
`/v1/api/twitter/web/search-timeline` и другие — на них действуют 100
бесплатных вызовов в день.

## Как устроено

1. `register/main.py` открывает `https://www.sandbase.ai/login` в Camoufox.
   Cloudflare Turnstile у SandBase в режиме `interaction-only` проходит сам за
   несколько секунд и ставит cookie `sandbase_turnstile_qualification` —
   без неё сервер не пускает в OAuth.
2. Дальше OAuth идёт по HTTP: GitHub-логин (пароль + TOTP), consent
   `authorize=1`, SandBase возвращает JWT в `/auth/callback?token=…`.
3. По JWT создаётся ключ `POST /default/v1/keys`; ключ проверяется
   `GET /v1/models` и живым `POST /v1/chat/completions`.
4. Ключи с кредитом пишутся в `register/data/accounts.jsonl`, нулевые — в
   `register/data/archive.jsonl` (архив, нигде не используется). `bridge/`
   читает только рабочий пул (hot-reload) и раздаёт `/v1/chat/completions`, `/v1/models` и любые
   data-API пути (`/v1/api/exa/search`, `/v1/api/twitter/...`).

Новому аккаунту SandBase начисляет стартовый кредит. На практике он приходит
не на каждый аккаунт: чистый residential-IP заметно повышает шанс, поэтому
реггер умеет брать свежий прокси URnetwork на каждый аккаунт
(`URNET_KEY=urn_...`).

## Быстрый старт

```bash
# 0) GitHub-пул
cp register/gitaccs.example.txt register/gitaccs.txt   # email:password:TOTP_SECRET

# 1) реггер
cd register
pip install -r requirements.txt
URNЕT_KEY=urn_... python3 main.py      # или PROXY=http://user:pass@host:port
# ключи: register/data/accounts.jsonl (с кредитом), archive.jsonl (без)

# 2) мост
cd ../bridge
cp config.example.json config.json
pip install -r requirements.txt
python3 server.py                      # http://127.0.0.1:12062
```

## Мост только для free DeepSeek

Для раздачи одной бесплатной модели есть отдельный шлюз `bridge-free/`
(порт 12063): он всегда ходит в `deepseek/deepseek-v4.1-flash:free`,
держит по каждому ключу окно **30 запросов/мин**, ротирует ключи и отдаёт
429 с `Retry-After`, когда весь пул упёрся в лимит. Клиенты авторизуются
токеном из `api_keys` в `config.json`.

5 ключей ≈ 150 запросов/мин суммарно, без расхода баланса.

## Free-модель

У SandBase есть отдельная бесплатная модель `deepseek/deepseek-v4.1-flash:free`
($0, 30 запросов/мин на аккаунт). Она работает только на аккаунтах с
ненулевым балансом; на нулевых API отвечает `402 insufficient credit`.
Шлюз по умолчанию маппит платный `deepseek/deepseek-v4.1-flash` на free-вариант
(`config.json` → `model_map`), чтобы кредит не тратился. При 429 ключ уходит
в кулдаун, запрос уходит на следующий аккаунт.

## Клиент

```bash
curl -s http://127.0.0.1:12062/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"deepseek/deepseek-v4.1-flash","messages":[{"role":"user","content":"hi"}]}'
```

Ключ клиента любой, если в `config.json` не задан `api_key`.
`GET /health` и `GET /pool` показывают состояние пула без самих ключей.

---

🔥 Telegram: [@antivibedrake](https://t.me/antivibedrake) · [@zakurulife](https://t.me/zakurulife)
