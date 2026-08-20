# Deployment and Operations

## 1. Requirements

| Component  | Minimum | Notes |
|------------|---------|-------|
| Python     | 3.10    | Verified on 3.10, 3.11 and 3.12. Not 3.13+ (no psycopg2/prophet wheels) |
| PostgreSQL | 14      | Required; JSONB, partial indexes and window functions are used |
| RAM        | 2 GB    | Model training is the peak consumer |
| Disk       | 2 GB    | Plus roughly 1 MB per stored model artefact |

## 2. Installation

### Docker

```bash
cp .env.example .env       # set SECRET_KEY
docker compose up --build
docker compose exec web flask bootstrap
```

### Manual

```bash
sudo -u postgres createuser zampredict --pwprompt
sudo -u postgres createdb zampredict -O zampredict

python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env       # set DATABASE_URL and SECRET_KEY
flask bootstrap            # tables + reference data; no accounts are created
python run.py
```

`flask bootstrap` leaves the instance empty by design: the first administrator is
created either through the sign-up page or with `flask create-admin`. Add
`--demo` only if you deliberately want sample businesses.

## 3. Configuration reference

See `.env.example`. The settings that matter most in production:

```env
APP_ENV=production
SECRET_KEY=<64 hex characters>
DATABASE_URL=postgresql+psycopg2://user:pass@host:5432/zampredict
SESSION_COOKIE_SECURE=True
RATELIMIT_STORAGE_URI=redis://localhost:6379/0
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=you@gmail.com
MAIL_PASSWORD=<16-character App Password, no spaces>
MAIL_DEFAULT_SENDER=ZamPredict <you@gmail.com>
MAIL_SUPPRESS_SEND=false
```

The application refuses to start without a PostgreSQL `DATABASE_URL`, and
`ProductionConfig` refuses to start with the development `SECRET_KEY`.

`MAIL_SUPPRESS_SEND` must be `false` or nothing is delivered — messages are
written to the log and the application still reports success. Verify the SMTP
path after every deployment with `flask mail-test --to you@example.com`;
`flask doctor` reports the same diagnosis without sending anything. Gmail needs a
16-character App Password rather than the account password — see
[`EMAIL_SETUP.md`](EMAIL_SETUP.md).

## 4. Running in production

```bash
gunicorn --workers 4 --threads 2 --timeout 180 \
         --access-logfile - --bind 0.0.0.0:8000 wsgi:application
```

The 180-second timeout matters: training a demand model and a survival model in
one request can take 20–30 seconds on a small instance, and the default 30-second
timeout would kill it.

### systemd

```ini
[Unit]
Description=ZamPredict
After=network.target postgresql.service

[Service]
User=zampredict
WorkingDirectory=/opt/zampredict
EnvironmentFile=/opt/zampredict/.env
ExecStart=/opt/zampredict/.venv/bin/gunicorn --workers 4 --threads 2 \
          --timeout 180 --bind 127.0.0.1:8000 wsgi:application
Restart=always

[Install]
WantedBy=multi-user.target
```

### nginx

```nginx
server {
    listen 443 ssl http2;
    server_name zampredict.example.zm;

    client_max_body_size 32m;   # matches MAX_CONTENT_LENGTH

    location /static/ {
        alias /opt/zampredict/app/static/;
        expires 7d;
        add_header Cache-Control "public, immutable";
    }
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 200s;
    }
}
```

## 5. Operations

### Health

`GET /healthz` returns `200` with `{"status":"ok","database":"up","prophet":true}`
or `503` when the database is unreachable. The container healthcheck uses it.

### Scheduled analytics

```cron
0 2 * * *  cd /opt/zampredict && .venv/bin/flask run-analytics >> var/logs/analytics.log 2>&1
```

Retrains models, regenerates forecasts, rescores viability and refreshes alerts for
every business. Failures for one business do not stop the others.

### Backup

```bash
pg_dump -Fc zampredict > zampredict-$(date +%F).dump
tar czf models-$(date +%F).tar.gz var/models/
```

Model artefacts are regenerable with `flask run-analytics`, but restoring them is
faster than retraining.

### Upgrading

```bash
git pull
pip install -r requirements.txt
flask db upgrade
systemctl restart zampredict
```

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `ConfigurationError: DATABASE_URL is not set` | No `.env`, or the variable is missing | Copy `.env.example` and set `DATABASE_URL` |
| `Unsupported database backend` | A non-PostgreSQL DSN | PostgreSQL 14+ is required |
| Forecasts say "statistical" kernel | Prophet did not import or initialise | `pip install prophet==1.1.6 cmdstanpy==1.2.4`. Forecasting is fully functional either way |
| `No CmdStan installation found` | cmdstanpy newer than 1.2.4 rejects the CmdStan tree prophet ships | `pip install cmdstanpy==1.2.4` |
| PDF has no charts | Kaleido missing or sandboxed | `pip install kaleido==0.2.1`. The PDF still generates, without images |
| "needs at least 24 labelled windows" | Too little history for the survival classifier | Import more history. The rubric-only score remains valid |
| Worker timeout during training | Gunicorn timeout too low | Raise `--timeout` to 180 or move training to the cron job |
| Rate limit warning on boot | In-memory limiter with multiple workers | Set `RATELIMIT_STORAGE_URI` to Redis |

## 7. Security checklist

- [ ] Strong `SECRET_KEY`, not in version control
- [ ] `APP_ENV=production`
- [ ] TLS terminated, `SESSION_COOKIE_SECURE=True`
- [ ] PostgreSQL not exposed publicly; least-privilege role
- [ ] `RATELIMIT_STORAGE_URI` shared across workers
- [ ] Backups scheduled and a restore rehearsed
- [ ] `var/` excluded from version control (already in `.gitignore`)
- [ ] Administrator accounts reviewed in the admin console
