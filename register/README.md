# register

```
gitaccs.txt         email:password:TOTP_SECRET (по строке на аккаунт)
main.py             Turnstile (Camoufox) → GitHub OAuth по HTTP → ключ
urnet.py            свежий residential-прокси URnetwork на аккаунт
data/accounts.jsonl результат: email, key, статусы проверки
```

Переменные: `START`, `COUNT`, `GH_ACCS`, `OUT_FILE`, `PROXY`, `URNET_KEY`.

Turnstile всегда проходится напрямую (через P2P-прокси Cloudflare часто
не пускает), прокси используется для OAuth и создания ключа.
