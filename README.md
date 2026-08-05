# HK Low-Temp Polymarket Bot

A small, safety-first bot that watches **Hong Kong Observatory** temperature
data, spots when a **Hong Kong lowest-temperature** Polymarket market looks
mispriced, and sends you a fast **Telegram** approval message. Tap **Approve**
and it places the trade; ignore it and nothing happens.

> **v1 is deliberately tiny.** Hong Kong only. Lowest-temperature markets only.
> No dashboard. Paper trading by default. One backend service does everything.

---

## How it works

Every `CHECK_INTERVAL_SEC` seconds the bot runs one cycle:

1. **Find markets** — active *Hong Kong lowest-temperature* markets on Polymarket
   (Gamma API, no key needed).
2. **Get weather** — current readings + 9-day forecast from the official HKO
   open-data API (no key needed).
3. **Estimate probability** — models the eventual daily minimum as
   `Normal(forecast_min, sigma)` and computes `P(min < threshold)`.
4. **Read the real order book** — best ask / bid / resting size from the
   Polymarket CLOB (execution depends on the book, not the displayed price).
5. **Check the edge + safety gates** — edge after buffer, spread, liquidity, and
   HKO data freshness must all pass.
6. **Alert you** — a Telegram message with **Approve / Skip** buttons.
7. **Execute on approval** — a **paper** (simulated) fill by default; real
   Polymarket orders only when you deliberately turn on live mode.

Every alert, approval, and trade is logged to a local SQLite DB (`GET /status`).

---

## Quick start (local, ~10 minutes)

```bash
git clone <your-repo-url> weather-bot && cd weather-bot
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 1. Create a Telegram bot

1. In Telegram, message **@BotFather** → `/newbot` → follow prompts.
2. Copy the token into `.env` as `TELEGRAM_BOT_TOKEN`.
3. Send your new bot any message (say "hi").
4. Find your chat id:

   ```bash
   python -m app.tools get_chat_id
   ```

   Put the number into `.env` as `TELEGRAM_CHAT_ID`.

### 2. Send yourself a test alert

```bash
python -m app.tools send_test
```

You should get a Telegram message with **Approve / Skip** buttons.
(Approve/Skip callbacks are handled by the running web service — see below.)

### 3. Run the service

```bash
uvicorn app.main:app --reload --port 8000
```

- `GET  http://localhost:8000/` — status
- `POST http://localhost:8000/run-once` — run one check cycle now
- `POST http://localhost:8000/simulate` — send a fake alert to test Approve→fill
- `GET  http://localhost:8000/status` — recent audit events

To make the **Approve/Skip buttons** work locally, Telegram needs to reach your
service. Easiest is to deploy to Railway (below), or expose port 8000 with a
tunnel (e.g. `ngrok http 8000`) and set `PUBLIC_BASE_URL` + register the webhook:

```bash
curl -X POST "http://localhost:8000/admin/set-webhook?secret=<WEBHOOK_SECRET>"
```

Without a public URL, use the **approve link** in the message instead of the
buttons — it works over any browser you can reach the service from.

---

## Deploy to Railway

1. Push this repo to GitHub.
2. On [Railway](https://railway.app): **New Project → Deploy from GitHub repo**.
3. Add environment variables (from your `.env`): `TELEGRAM_BOT_TOKEN`,
   `TELEGRAM_CHAT_ID`, `WEBHOOK_SECRET`, and any thresholds you want to change.
4. Deploy. Railway gives you a public URL like
   `https://your-app.up.railway.app`.
5. Set `PUBLIC_BASE_URL` to that URL (add it as a variable) and redeploy.
6. Register the Telegram webhook so buttons work:

   ```bash
   curl -X POST "https://your-app.up.railway.app/admin/set-webhook?secret=<WEBHOOK_SECRET>"
   ```

That's it — the bot now runs 24/7, checks on a schedule, and pings you when it
finds an edge.

---

## Configuration

All settings live in `.env` (see `.env.example` for the annotated list).
The important knobs, and the safety rules they enforce:

| Setting | Meaning | Safety rule it enforces |
|---|---|---|
| `TRADE_MODE` | `paper` or `live` | Real money only when you explicitly choose `live` |
| `MIN_EDGE` | Min model edge over price, after buffer | Only alert on a clear edge |
| `SAFETY_BUFFER` | Subtracted from raw edge | Start conservative; missing trades > bad trades |
| `MAX_SPREAD` | Max bid/ask spread | Don't trade wide/illiquid books |
| `MIN_LIQUIDITY_USD` | Min size resting at our price | Don't trade thin liquidity |
| `MAX_HKO_STALENESS_SEC` | Max age of HKO data | Never trade on stale weather data |
| `APPROVAL_TIMEOUT_SEC` | How long an approval stays valid | Don't trade if you approve too late |
| `DEFAULT_SIZE_USD` / `MAX_SIZE_USD` | Position size (hard-capped) | Keep positions small |

---

## Going live (only when you're ready)

Live trading is intentionally a deliberate, separate step:

1. Fund a Polygon wallet with USDC and set up Polymarket API credentials.
2. Fill `POLYMARKET_*` in `.env`.
3. Install the official client: `pip install py-clob-client`.
4. Implement the order placement in `app/executor.py::_execute_live` (it's a
   guarded stub today — it refuses to trade without credentials and is not
   wired to place orders until you complete it).
5. Set `TRADE_MODE=live` and start with a tiny `MAX_SIZE_USD` (e.g. `5`).

**Paper-trade first.** Watch the alerts and `GET /status` for a while and
confirm the model's probabilities and edges look sane before risking money.

---

## Project layout

```
app/
  config.py      # settings from .env
  hko.py         # Hong Kong Observatory API client
  polymarket.py  # market finder + order-book reader (read-only, no auth)
  model.py       # probability model: P(daily min < threshold)
  edge.py        # edge calc + go/no-go safety gates
  telegram.py    # alerts + Approve/Skip buttons
  executor.py    # paper fills (default) / live stub
  store.py       # SQLite audit log + pending approvals
  pipeline.py    # one full check cycle wiring it all together
  main.py        # FastAPI app: scheduler + webhook + endpoints
  tools.py       # CLI helpers (get_chat_id, check, send_test)
tests/           # unit tests for model, edge gates, parsing
```

## Tests

```bash
pip install pytest
python -m pytest -q
```

---

## Important limitations (read these)

- **The probability model is simple and not calibrated.** It's a transparent
  starting point, not a meteorological forecast. Treat its probabilities with
  suspicion and keep `SAFETY_BUFFER` / `MIN_EDGE` conservative until you trust it.
- **Market/date/threshold parsing** relies on the market's question text
  (`"... Hong Kong ... under 25°C ... July 29"`). Markets it can't parse are
  skipped, not guessed.
- **Not financial advice.** You are responsible for every trade you approve.
  Trade only what you can afford to lose.
