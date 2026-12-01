# sandbase-bridge

Регистрация аккаунтов **SandBase** (`sandbase.ai`) через GitHub и
OpenAI-совместимый шлюз к пулу их ключей.

```
sandbase-bridge/
├── register/   ← реггер: Turnstile в Camoufox + OAuth по HTTP → ключ
└── bridge/     ← шлюз (:12062), пул ключей с hot-reload
```

## Как устроено

1. `register/main.py` открывает `https://www.sandbase.ai/login` в Camoufox.
   Cloudflare Turnstile у SandBase в режиме `interaction-only` проходит сам за
   несколько секунд и ставит cookie `sandbase_turnstile_qualification` —
   без неё сервер не пускает в OAuth.
2. Дальше OAuth идёт по HTTP: GitHub-логин (пароль + TOTP), consent
   `authorize=1`, SandBase возвращает JWT в `/auth/callback?token=…`.
3. По JWT создаётся ключ `POST /default/v1/keys`; ключ проверяется
   `GET /v1/models` и живым `POST /v1/chat/completions`.
4. Ключи пишутся в `register/data/accounts.jsonl`; `bridge/` читает этот же
   файл (hot-reload) и раздаёт `/v1/chat/completions`, `/v1/models` и любые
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
# ключи: register/data/accounts.jsonl

# 2) мост
cd ../bridge
cp config.example.json config.json
pip install -r requirements.txt
python3 server.py                      # http://127.0.0.1:12062
```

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
