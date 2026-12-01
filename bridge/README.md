# bridge

OpenAI-совместимый шлюз к `https://api.sandbase.ai`.

- `GET /v1/models`, `POST /v1/chat/completions` и любые `/v1/...` пути,
  включая data-API (`/v1/api/twitter/...`, `/v1/api/exa/search`).
- Пул `keys.jsonl` (hot-reload), ротация на 401/402/429, кулдауны.
- Стриминг SSE проходит без буферизации.

```bash
cp config.example.json config.json
pip install -r requirements.txt
python3 server.py        # 127.0.0.1:12062
sudo ./install.sh 12062  # systemd-сервис
```
