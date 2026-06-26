# EMA-T Live Adapter Contract

This strategy never talks to a broker SDK directly. It emits JSON to a command
configured by `EMA_T_BROKER_ORDER_CMD`; the command returns JSON on stdout.
That bridge can be the local simulator now, and a real broker adapter later.
Broker account cash/position reads use a separate command configured by
`EMA_T_BROKER_ACCOUNT_CMD`.

## Safety Gates

Live order submission is blocked unless all of these are true:

- `EMA_T_ENABLE_LIVE_TRADING=1`
- `EMA_T_LIVE_TRADING_CONFIRM=I_UNDERSTAND_REAL_MONEY_RISK`
- `EMA_T_BROKER_ORDER_CMD` is configured
- `EMA_T_BROKER_ACCOUNT_CMD` is configured
- `EMA_T_BROKER_ORDER_STATUS_CMD` is configured
- broker account reconciliation confirms base shares, sellable shares, and cash
- local risk review passes
- runtime advice is `ready` or `watch`
- the 5s scan loop is healthy during market hours
- `GET /api/ema-t/session-acceptance` is `ready` for the rolling in-session
  window
- realtime quotes are fresh within 15 seconds during market hours
- quote timestamps advance at 5s-class cadence in the rolling in-session window

Outside A-share trading hours, runtime advice is `off_session`, so live order
submission is blocked.

Optional local order risk limits:

- `EMA_T_LIVE_MAX_ORDER_SHARES`, default `500`
- `EMA_T_LIVE_MAX_ORDER_NOTIONAL`, default `150000`

These are local hard stops before a payload reaches the broker command. The
broker command must still verify cash, sellable position, price limit bands, and
duplicate-order idempotency against the real account.

## Go-Live Checklist

Run these steps in order before any real-money session:

1. Keep `EMA_T_ENABLE_LIVE_TRADING` unset and run the managed EMA20 paper
   accounts for at least one full A-share session.
2. Use `EMA_T_QUOTE_PROVIDER=bridge` with the real quote adapter and confirm
   `GET /api/ema-t/quote-provider/preflight` returns fresh, in-session quotes.
   The default Tencent public snapshot feed is for paper/shadow trading only.
3. Configure the broker account, order, and order-status commands, then run
   `POST /api/ema-t/bridge-rehearsal` until required checks pass. Rehearsal
   traffic must be treated as dry-run traffic by the remote adapter.
4. Confirm `GET /api/ema-t/realtime-diagnostics` reports healthy 5s scanner
   cadence, fresh quotes, advancing quote timestamps, and no unresolved pending
   orders.
5. Confirm `GET /api/ema-t/session-acceptance` is `ready`, then persist a
   snapshot with `POST /api/ema-t/session-acceptance/snapshots`. The
   `/api/ema-t/live-admission` gate blocks live trading when this rolling
   session gate is not ready.
6. Confirm `GET /api/ema-t/go-live-report` is at least `shadow_ready`; it is
   `live_ready` only when broker admission is also green. From shell, run
   `python3 backend/scripts/ema_t_go_live_report.py --record-snapshot`.
   The scheduler also persists go-live reports at 09:35, 10:05, 13:05, and
   14:50 via `GET /api/ema-t/go-live-report/snapshots`.
7. Only then set both real-money gates:
   `EMA_T_ENABLE_LIVE_TRADING=1` and
   `EMA_T_LIVE_TRADING_CONFIRM=I_UNDERSTAND_REAL_MONEY_RISK`.

## One-Command Preflight

Use this read-only command before any shadow or live session:

```bash
python3 backend/scripts/ema_t_live_preflight.py \
  --quote-provider bridge \
  --adapter broker \
  --record-snapshot
```

The script checks the TradingView A-share watchlist, quote-provider status,
quote freshness, broker preflight, broker account reconciliation, order-status
bridge status, bridge rehearsal, live-admission state, and the go-live report.
It exits with code `0` only when every required check is ready. A `hold` or
`block` exit means the strategy may keep paper/shadow observation running, but
must not be promoted to live trading.

For diagnostics against the running API, add `--json`. If the API server is not
running, add `--direct` to call the local Python modules directly. The default
quote provider is `bridge` on purpose; the public Tencent snapshot provider is
only acceptable for research, backtest comparison, and shadow/paper observation.

## Local Simulator

Use this command for dry-run bridge rehearsal:

```bash
export EMA_T_BROKER_ORDER_CMD="python3 backend/scripts/ema_t_broker_bridge_sim.py"
export EMA_T_BROKER_ACCOUNT_CMD="python3 backend/scripts/ema_t_broker_account_sim.py"
export EMA_T_BROKER_ORDER_STATUS_CMD="python3 backend/scripts/ema_t_broker_order_status_sim.py"
```

The simulator validates payloads and returns a simulated `broker_order_id`. It
returns `accepted` but not `filled`, and never sends a live order.
The account simulator returns deterministic cash and 5-lot positions for bridge
contract rehearsal; it never reads a real account.
The order-status simulator returns `accepted` by default. Set
`EMA_T_BROKER_STATUS_SIM_MODE=filled`, `rejected`, `partial`, or `cancelled` to
exercise pending-order reconciliation paths.

## Generic HTTP Bridge

If a broker gateway, paid quote adapter, or TradeView companion process exposes
HTTP JSON endpoints, use one script for all EMA-T bridge commands:

```bash
export EMA_T_HTTP_BRIDGE_BASE_URL="http://127.0.0.1:8765/ema-t"
export EMA_T_HTTP_BRIDGE_TOKEN="<optional bearer token>"

export EMA_T_QUOTE_PROVIDER=bridge
export EMA_T_QUOTE_CMD="python3 backend/scripts/ema_t_http_bridge.py"
export EMA_T_BROKER_ORDER_CMD="python3 backend/scripts/ema_t_http_bridge.py"
export EMA_T_BROKER_ACCOUNT_CMD="python3 backend/scripts/ema_t_http_bridge.py"
export EMA_T_BROKER_ORDER_STATUS_CMD="python3 backend/scripts/ema_t_http_bridge.py"
```

With `EMA_T_HTTP_BRIDGE_BASE_URL`, schema routing uses these default paths:

- `ema_t_quote_request.v1` -> `/quotes`
- `ema_t_broker_preflight.v1` -> `/preflight`
- `ema_t_order_intent.v1` -> `/orders`
- `ema_t_broker_account_snapshot.v1` -> `/account`
- `ema_t_broker_order_status.v1` -> `/order-status`

Set a per-schema URL to override the base-path router:

- `EMA_T_HTTP_QUOTE_URL`
- `EMA_T_HTTP_PREFLIGHT_URL`
- `EMA_T_HTTP_ORDER_URL`
- `EMA_T_HTTP_ACCOUNT_URL`
- `EMA_T_HTTP_ORDER_STATUS_URL`

The remote service must return the same JSON shape described below for each
payload. The bridge forwards the remote JSON to EMA-T unchanged, while adding
`bridge: "ema_t_http_bridge"` and `status_code` when they are not already
present.

For an end-to-end HTTP rehearsal without a broker, start the local gateway
simulator:

```bash
python3 backend/scripts/ema_t_http_gateway_sim.py --port 8765
```

Then use the environment block above with
`EMA_T_HTTP_BRIDGE_BASE_URL=http://127.0.0.1:8765/ema-t`. The simulator supports
all five paths and returns dry-run quote, preflight, order, account, and
order-status responses. Set `EMA_T_HTTP_GATEWAY_STATUS_MODE=filled`, `accepted`,
`partial`, `rejected`, or `cancelled` to exercise pending-order behavior.

Use `POST /api/ema-t/bridge-rehearsal` to check the configured bridge commands
without changing EMA-T account state. By default it checks quote, preflight,
account, and order-status paths, but skips the order path. To send a dry-run
order rehearsal payload, set both safety variables and pass `send_order=true`:

```bash
export EMA_T_BRIDGE_REHEARSAL_SEND_ORDER=1
export EMA_T_BRIDGE_REHEARSAL_CONFIRM=DRY_RUN_ORDER_REHEARSAL_ONLY
curl -X POST 'http://127.0.0.1:8000/api/ema-t/bridge-rehearsal?send_order=true'
```

The order rehearsal payload includes `rehearsal: true` and `dry_run_only: true`.
A real broker adapter must reject or dry-run that payload; it must never place a
real order from rehearsal traffic.

## Local 5s Quote Feed

When the quote source is not directly callable from the EMA-T process, run the
local quote-feed inbox and let a TradeView companion, browser scraper, QMT
helper, or paid-data adapter push quotes into it:

```bash
python3 backend/scripts/ema_t_quote_feed_server.py \
  --port 8766 \
  --snapshot-path backend/data/ema_t_quote_feed.json
```

Connect EMA-T to that feed through the generic HTTP bridge:

```bash
export EMA_T_HTTP_BRIDGE_BASE_URL="http://127.0.0.1:8766/ema-t"
export EMA_T_QUOTE_PROVIDER=bridge
export EMA_T_QUOTE_CMD="python3 scripts/ema_t_http_bridge.py"
```

`./start.sh backend` changes the working directory to `backend/`, so bridge
commands used by the running API should be absolute paths or backend-relative
paths such as `python3 scripts/ema_t_http_bridge.py`.

Push quote samples with:

```bash
curl -X POST 'http://127.0.0.1:8766/ema-t/push' \
  -H 'Content-Type: application/json' \
  -d '{"quotes":[{"code":"603283","name":"赛腾股份","price":72.09,"datetime":"2026-06-26 10:00:05","source":"tradeview_companion"}]}'
```

The feed also reloads the optional snapshot file on each quote request, so a
companion can either POST to `/ema-t/push` or continuously overwrite
`backend/data/ema_t_quote_feed.json` with `{"quotes":[...]}`. Quote timestamps
must be exchange timestamps, not local receipt timestamps, and every active code
must advance at 5s-class cadence during market hours or live admission remains
blocked.

For a runnable paper/shadow publisher, poll a provider every 5 seconds and push
into the local feed:

```bash
python3 backend/scripts/ema_t_quote_feed_publisher.py \
  --provider tencent \
  --feed-url http://127.0.0.1:8766/ema-t/push \
  --interval-seconds 5
```

If the public source is close but occasionally misses the 5s timestamp cadence,
you can tighten the local polling interval for paper/shadow observation:

```bash
python3 backend/scripts/ema_t_quote_feed_publisher.py \
  --provider tencent \
  --feed-url http://127.0.0.1:8766/ema-t/push \
  --interval-seconds 2
```

For a local QMT/xtquant quote companion, run the publisher in `xtquant` mode
from the same Python environment that can import `xtquant` and see QMT tick
data:

```bash
EMA_T_XTQUANT_SUBSCRIBE=1 \
python3 backend/scripts/ema_t_quote_feed_publisher.py \
  --provider xtquant \
  --codes 603986,001309,600703,000021,600667,603283 \
  --feed-url http://127.0.0.1:8766/ema-t/push \
  --interval-seconds 2
```

Leave `EMA_T_XTQUANT_ALLOW_NOW_FALLBACK` unset for real-money rehearsal and
production. The publisher must forward exchange quote timestamps from QMT; using
local receipt time can make a stale or frozen feed look healthy.

If a TradeView/QMT companion writes a JSON file instead, relay that file:

```bash
python3 backend/scripts/ema_t_quote_feed_publisher.py \
  --provider file \
  --snapshot-path backend/data/tradeview_quote_snapshot.json \
  --feed-url http://127.0.0.1:8766/ema-t/push \
  --interval-seconds 5
```

The Tencent publisher is still public snapshot data and is not sufficient by
itself for real-money approval. Use it to test the local 5s plumbing; promote
only a broker, QMT, or paid feed whose exchange timestamps pass quote soak and
the rolling Session Gate.

2026-06-26 afternoon probe: the Tencent publisher kept the feed fresh after
13:00 and reached 99%+ quote freshness, but the rolling 5-minute Session Gate
still blocked live admission because all six A-share codes had exchange
timestamp update gaps above the 6s guard at least once. Treat this as
shadow/paper evidence only; do not use it as the sole real-money quote source.

Check the feed without running a strategy scan:

```bash
curl 'http://127.0.0.1:8000/api/ema-t/quote-feed/status'
```

The `/ema-t` dashboard shows this as `Quote Feed`, `Feed Codes`, `Feed Push`,
and `Feed Age`. `Feed Push` is the local publisher heartbeat age. `Feed Age` is
the exchange quote timestamp age. These are lightweight localhost checks for
feed-server health, publisher liveness, and snapshot coverage; they do not
replace quote soak or the rolling Session Gate.

During an afternoon or morning session, collect a 5-minute evidence pack:

```bash
python3 backend/scripts/ema_t_live_evidence_monitor.py \
  --duration-seconds 300 \
  --interval-seconds 5 \
  --output backend/data/ema_t_live_evidence.jsonl
```

The JSONL records feed heartbeat, quote timestamp freshness, realtime
diagnostics, Session Gate, and live-admission state once per poll. Add
`--require-ready` when you want the command to exit non-zero unless the latest
sample proves the feed is fresh and the Session Gate is ready.

## Realtime Quote Provider

The strategy can read quotes from two providers:

- `EMA_T_QUOTE_PROVIDER=tencent` uses the built-in Tencent public snapshot feed.
  This is the default and is suitable for paper/shadow trading only.
- `EMA_T_QUOTE_PROVIDER=bridge` calls a command from `EMA_T_QUOTE_CMD`. Use this
  for a broker or paid Level-1 quote adapter before any real-money run.

The scan loop still enforces the same safety checks for both providers:

- target scan interval: 5 seconds
- quote timestamp max age: 15 seconds
- quote timestamp max update gap: 6 seconds in rolling evidence
- per-code quote timestamp advance rate: at least 95%
- quote timestamp must be inside the A-share trading session
- duplicate quote timestamps are skipped

Dry-run quote bridge rehearsal:

```bash
export EMA_T_QUOTE_PROVIDER=bridge
export EMA_T_QUOTE_CMD="python3 backend/scripts/ema_t_quote_bridge_sim.py"
```

QMT/xtquant quote bridge:

```bash
export EMA_T_QUOTE_PROVIDER=bridge
export EMA_T_QUOTE_CMD="python3 backend/scripts/ema_t_xtquant_quote_bridge.py"
```

The QMT bridge imports `xtquant.xtdata` at runtime and calls `get_full_tick` for
the requested A-share codes. It returns `success=false` if `xtquant` is not
installed or QMT has not exposed tick data to the Python process. Keep
`EMA_T_ENABLE_LIVE_TRADING` unset while validating it, then run:

```bash
curl 'http://127.0.0.1:8000/api/ema-t/quote-provider/preflight?provider=bridge'
python3 backend/scripts/ema_t_go_live_report.py --record-snapshot
```

Do not enable the broker order bridge until this quote bridge passes the rolling
5s Session Gate during market hours.

QMT/xtquant broker bridge:

```bash
export EMA_T_BROKER_ORDER_CMD="python3 backend/scripts/ema_t_xtquant_broker_bridge.py"
export EMA_T_BROKER_ACCOUNT_CMD="python3 backend/scripts/ema_t_xtquant_broker_bridge.py"
export EMA_T_BROKER_ORDER_STATUS_CMD="python3 backend/scripts/ema_t_xtquant_broker_bridge.py"
export EMA_T_XTQUANT_USER_PATH="/path/to/QMT/userdata_mini"
export EMA_T_XTQUANT_ACCOUNT_ID="your_stock_account_id"
export EMA_T_XTQUANT_ACCOUNT_TYPE="STOCK"
```

The xtquant broker bridge supports preflight, account snapshot, order intent,
and order-status schemas. It has an adapter-local real-money fuse in addition
to the EMA-T engine gates. Non-rehearsal orders are rejected unless both are set:

```bash
export EMA_T_XTQUANT_ENABLE_TRADING=1
export EMA_T_XTQUANT_TRADING_CONFIRM=I_UNDERSTAND_REAL_MONEY_RISK
```

Keep those two variables unset during quote validation, account reconciliation,
and bridge rehearsal. `POST /api/ema-t/bridge-rehearsal` sends dry-run order
payloads; the xtquant bridge returns `accepted=false` for those rehearsal orders
and must not place a broker order.

Quote bridge soak test:

```bash
python3 backend/scripts/ema_t_quote_soak.py \
  --provider bridge \
  --samples 60 \
  --interval-seconds 5
```

This read-only command polls the quote bridge for five minutes and exits `0`
only if the rolling quote samples satisfy the live-data gate: fresh quotes,
at least 95% per-code timestamp advances, and max quote timestamp update gap no
larger than 6 seconds. Run it during A-share trading hours after QMT or the
TradeView companion quote process is open.

The API endpoint `GET /api/ema-t/quote-provider/status` reports the active
provider and whether the required command is configured.

The API endpoint `GET /api/ema-t/quote-provider/preflight` fetches the current
EMA-T watchlist through the active provider and classifies every quote before it
can influence signals:

- `pass`: market is open and every quote is fresh
- `hold`: market is closed, so freshness cannot be proven
- `fail`: provider is missing, stale, incomplete, or outside the freshness SLA

## Quote Request Payload

When `EMA_T_QUOTE_PROVIDER=bridge`, stdin contains:

```json
{
  "schema": "ema_t_quote_request.v1",
  "strategy": "ema_t",
  "provider": "bridge",
  "created_at": "2026-06-26T09:30:00+08:00",
  "codes": ["603283", "600667"],
  "requirements": {
    "timestamp_timezone": "Asia/Shanghai",
    "max_age_seconds": 15,
    "target_interval_seconds": 5,
    "max_update_gap_seconds": 6
  }
}
```

Expected response:

```json
{
  "success": true,
  "quotes": [
    {
      "code": "603283",
      "name": "赛腾股份",
      "price": 72.09,
      "datetime": "2026-06-26 09:30:05",
      "source": "broker_level1"
    }
  ]
}
```

`datetime` must be a fresh Asia/Shanghai timestamp. Stale, off-session, missing,
or duplicate quote timestamps are ignored before signal evaluation. The rolling
Session Gate also checks that each stock's quote timestamp keeps advancing at a
5s-class cadence; a source that only refreshes minute bars cannot pass live
admission.

## Shadow Run Report

Use `GET /api/ema-t/shadow-report` during paper/shadow trading. It aggregates
the selected date's 5s scan runs, quote SLA, skipped reasons, recent theoretical
actions, account open cycles, and live-admission status. Review this for at
least one or two trading sessions before enabling a real broker adapter.

## Realtime Scheduler Controls

The backend installs four APScheduler jobs that cover the A-share trading
sessions and trigger EMA-T managed paper-account scans every 5 seconds:

- 09:30-09:59
- 10:00-10:59
- 11:00-11:30
- 13:00-14:59

For paper or live EMA-T sessions, start the backend with startup catch-up
disabled so non-EMA missed jobs do not hold SQLite locks or quote-fetch slots
while the 5s loop is active:

```bash
QUAT_DISABLE_SCHEDULER_CATCHUP=1 ./start.sh backend
```

`./start.sh backend` now defaults to that setting. Set
`QUAT_DISABLE_SCHEDULER_CATCHUP=0` only when you explicitly want missed
auction, agent, or after-close jobs to run on startup.

Check them with:

```bash
curl http://127.0.0.1:8000/api/ema-t/realtime-scheduler/status
```

Pause or resume only the EMA-T 5s jobs with:

```bash
curl -X POST 'http://127.0.0.1:8000/api/ema-t/realtime-scheduler/toggle?enabled=false'
curl -X POST 'http://127.0.0.1:8000/api/ema-t/realtime-scheduler/toggle?enabled=true'
```

The `/ema-t` dashboard shows the same state as `Backend 5s`, `Backend Jobs`,
and `Catch-up`. This is separate from the browser-side `Auto 5s` button, which
only triggers manual scans while the page is open.

Use `GET /api/ema-t/realtime-diagnostics` to review read-only evidence for the
5s loop before live trading. It summarizes scan cadence, p95 start-to-start
interval, quote freshness SLA, quote timestamp update cadence, skipped reasons,
recent theoretical actions, and live-admission state. During off-session windows
the cadence and quote SLA are informational only; they become live gates during
A-share trading hours.

## Preflight Payload

The API endpoint `GET /api/ema-t/broker-bridge/preflight` sends:

```json
{
  "schema": "ema_t_broker_preflight.v1",
  "strategy": "ema_t",
  "adapter": "broker",
  "account_id": null,
  "created_at": "2026-06-26T09:30:00+08:00",
  "checks": {
    "transport": "stdin_json_stdout_json",
    "order_schema": "ema_t_order_intent.v1",
    "dry_run_only": true
  }
}
```

Expected success response:

```json
{
  "success": true,
  "accepted": false,
  "mode": "preflight"
}
```

## Broker Account Snapshot Payload

The API endpoint `GET /api/ema-t/broker-account/reconcile` sends this payload to
`EMA_T_BROKER_ACCOUNT_CMD`:

```json
{
  "schema": "ema_t_broker_account_snapshot.v1",
  "strategy": "ema_t",
  "adapter": "broker",
  "account_id": 14,
  "account_name": "EMA20 做T模拟盘",
  "created_at": "2026-06-26T09:30:00+08:00",
  "codes": ["603283", "600667"],
  "requirements": {
    "base_shares_per_code": 500,
    "t_lot": 100,
    "cash_for_one_low_buy": true,
    "sellable_for_one_high_sell": true,
    "timestamp_timezone": "Asia/Shanghai"
  }
}
```

Expected response:

```json
{
  "success": true,
  "cash": 200000.0,
  "available_cash": 200000.0,
  "positions": [
    {
      "code": "603283",
      "name": "赛腾股份",
      "shares": 500,
      "sellable_shares": 500,
      "price": 72.09
    }
  ]
}
```

Live admission blocks if any watchlist code is missing, has fewer than the
required 5-lot base position, has fewer than one T lot sellable, or available
cash is below the estimated one-lot low-buy requirement.

## Order Intent Payload

When a live order is allowed, stdin contains:

```json
{
  "schema": "ema_t_order_intent.v1",
  "strategy": "ema_t",
  "adapter": "broker",
  "account_id": 14,
  "client_order_id": "EMAT-14-603283-sell_high-sell-20260626093505-100",
  "created_at": "2026-06-26T09:35:05+08:00",
  "intent": {
    "code": "603283",
    "signal": "sell_high",
    "direction": "sell",
    "price": 72.09,
    "shares": 100,
    "trade_date": "2026-06-26",
    "trade_time": "09:35:05",
    "reason": "sell_high: second cross above EMA upper band"
  },
  "risk": {
    "passed": true,
    "notional": 7209.0,
    "checks": [
      {"name": "board_lot", "passed": true, "message": "Shares must be a positive 100-share board lot."}
    ],
    "broker_required_checks": [
      "available_sellable_position",
      "price_limit_band",
      "account_login_and_order_route",
      "duplicate_order_idempotency"
    ],
    "limits": {
      "max_order_shares": 500,
      "max_order_notional": 150000.0
    }
  }
}
```

Expected response:

```json
{
  "success": true,
  "accepted": true,
  "broker_order_id": "BROKER-ORDER-ID",
  "client_order_id": "EMAT-14-603283-sell_high-sell-20260626093505-100",
  "filled": true,
  "filled_shares": 100,
  "order_status": "filled"
}
```

For live adapters, `success` and `accepted` only mean the broker command accepted
the order request. EMA-T advances its cycle phase only after a full fill:
`filled: true`, or `filled_shares` greater than or equal to `intent.shares`.
If the broker returns `accepted: true` but `filled: false`, the event is recorded
as `pending`, no cycle is opened or closed, and the daily T counter is not
consumed.

While a same-day pending live order exists for an account and stock, the realtime
5s scanner skips new EMA-T orders for that stock. This prevents duplicate broker
submissions while the adapter has not reported a final fill or rejection. Live
admission also blocks broker mode if the order-status bridge is missing, and
holds if pending live orders still need reconciliation.

## Order Status Payload

When pending live orders exist and `EMA_T_BROKER_ORDER_STATUS_CMD` is configured,
the realtime 5s scanner sends:

```json
{
  "schema": "ema_t_broker_order_status.v1",
  "strategy": "ema_t",
  "adapter": "broker",
  "account_id": 14,
  "created_at": "2026-06-26T10:00:05+08:00",
  "pending_orders": [
    {
      "event_id": 101,
      "code": "603283",
      "signal": "sell_high",
      "direction": "sell",
      "shares": 100,
      "price": 72.09,
      "trade_datetime": "2026-06-26 10:00:00",
      "client_order_id": "EMAT-14-603283-sell_high-sell-20260626100000-100",
      "broker_order_id": "BROKER-ORDER-ID",
      "order_status": "accepted"
    }
  ]
}
```

Expected response:

```json
{
  "success": true,
  "statuses": [
    {
      "client_order_id": "EMAT-14-603283-sell_high-sell-20260626100000-100",
      "broker_order_id": "BROKER-ORDER-ID",
      "order_status": "filled",
      "filled": true,
      "filled_shares": 100,
      "avg_fill_price": 72.1,
      "filled_at": "2026-06-26 10:00:06"
    }
  ]
}
```

`filled` or full `filled_shares` advances the EMA-T cycle and consumes the daily
T counter. `rejected`, `cancelled`, `canceled`, `expired`, or `failed` releases
the pending event without advancing the cycle. Partial fills stay pending until
the full lot is filled or the broker reports a terminal rejection/cancellation.

If the broker rejects the order, return `success: false` and an `error` string.
The strategy records the failed event and does not advance the EMA-T cycle phase.

`client_order_id` is deterministic for the account, code, signal, direction,
trade timestamp, and share size. A real broker adapter must treat it as the
idempotency key: if the same payload is received again after a network retry,
return the original broker order result instead of placing a second order.

Historical/backfill scans are disabled for live broker adapters. Real-money
orders must be driven by the realtime 5s scan path only.
