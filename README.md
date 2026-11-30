# Observability Lab: Checkout → Payment

This lab has two small Python (Flask) services: a **Checkout Service** and a **Payment Service**. Both write structured JSON logs and expose Prometheus metrics, and they share a trace ID across the call. I used them to make a payment timeout happen on purpose, diagnose it, and confirm the system recovered.

| Requirement | How it is implemented |
|---|---|
| Request logs | One JSON log line per event (`checkout_started`, `payment_started`, `payment_timeout`, `request_completed`) in each service |
| Request latency | `latency_ms` in every `request_completed` log line, plus the Prometheus histograms `checkout_request_latency_seconds` and `payment_request_latency_seconds` |
| Success/failure count | The counters `checkout_requests_total{outcome=...}`, `payment_requests_total{outcome=...}` and `checkout_payment_timeouts_total` |
| Shared request/trace ID | Checkout creates a UUID (or reuses an incoming `X-Trace-ID`), sends it to Payment in the `X-Trace-ID` header, and both services log it as `trace_id` and return it in their responses |
| Timeout | Checkout calls Payment with a **2 s** timeout (`CHECKOUT_TIMEOUT_SECONDS`) |
| Delay injection | `POST /admin/delay {"seconds": N}` on Payment changes the delay while it runs, with no restart (it can also be set at startup with `PAYMENT_DELAY_SECONDS`) |

## Architecture

```
                    X-Trace-ID: <uuid>                      X-Trace-ID: <uuid>
  ┌────────┐  POST /checkout   ┌────────────────────┐  POST /pay  ┌────────────────────┐
  │ Client │ ────────────────▶ │  Checkout Service  │ ──────────▶ │  Payment Service   │
  │(demo.py│ ◀──────────────── │     :5001          │ ◀────────── │     :5002          │
  │ / curl)│  200 or 504       │  timeout = 2 s     │  200        │  delay = 0s / 5s   │
  └────────┘                   └─────────┬──────────┘             └─────────┬──────────┘
                                         │                                  │
                        JSON logs (trace_id, latency_ms, outcome)  JSON logs (trace_id, ...)
                        GET /metrics (Prometheus)                   GET /metrics (Prometheus)
                        GET /health                                 GET /health, POST /admin/delay
                                         │                                  │
                                         ▼                                  ▼
                               logs/checkout.log                   logs/payment.log
```

## Project layout

```
checkout_service.py     Checkout Service (port 5001)
payment_service.py      Payment Service (port 5002) with delay injection
demo.py                 Runs the three phases: success, failure, recovery
run_demo.sh             One command: starts both services, runs demo.py, saves evidence/
requirements.txt
evidence/               Screenshots + logs/metrics captured from one real run (see below)
```

## Running it

Requires Python 3.10+.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt     # macOS/Linux: .venv/bin/pip
```

### Option A: run each service in its own terminal

```powershell
# Terminal 1
.venv\Scripts\python payment_service.py
# Terminal 2
.venv\Scripts\python checkout_service.py
```

Then try it by hand from a third terminal (`curl.exe` on Windows PowerShell):

```bash
curl -X POST localhost:5001/checkout -H "Content-Type: application/json" -d '{"order_id":"A1","amount":20}'
curl -X POST localhost:5002/admin/delay -H "Content-Type: application/json" -d '{"seconds":5}'   # break it
curl -X POST localhost:5001/checkout -H "Content-Type: application/json" -d '{"order_id":"A2","amount":20}'   # 504 after ~2 s
curl -X POST localhost:5002/admin/delay -H "Content-Type: application/json" -d '{"seconds":0}'   # fix it
curl localhost:5001/metrics
```

Or, with both services still running, run the full scripted scenario:

```powershell
.venv\Scripts\python demo.py                      # all phases
.venv\Scripts\python demo.py --phase success      # or one at a time: success | failure | recovery | trace
```

Each service prints its JSON logs to its terminal and also writes them to `logs/checkout.log` / `logs/payment.log`. The `demo.py` trace lookup reads those files.

### Option B: one command (Git Bash / macOS / Linux)

```bash
./run_demo.sh
```

This starts both services with their logs going to `logs/`, runs `demo.py`, saves everything to `evidence/`, and stops the services.

---

## Results

All the evidence below comes from **one run on my machine** (Windows 11, Python 3.13). Each screenshot was taken during that run and shows three terminals:

- **top-left:** Payment Service logs
- **bottom-left:** Checkout Service logs
- **right:** the client (`demo.py --phase ...`)

The same run's text output is in [`evidence/`](evidence/):
[`demo_output.txt`](evidence/demo_output.txt), [`checkout.log`](evidence/checkout.log), [`payment.log`](evidence/payment.log), [`checkout_metrics.txt`](evidence/checkout_metrics.txt), [`payment_metrics.txt`](evidence/payment_metrics.txt).

### 1. Successful Checkout → Payment request

![Successful requests](evidence/screenshots/01-success.png)

The client gets HTTP 200 with `"status": "confirmed"` and the payment approved. Each response carries the trace ID, and the same `trace_id` shows up in both services' logs. Here is one request (`ok-order-1`):

```
checkout.log  {"ts": "2026-11-29T16:52:22", "service": "checkout", "event": "checkout_started", "trace_id": "341f6fb4-0d09-4a33-aba2-0350a6cfb6c2", "order_id": "ok-order-1", "amount": 49.99}
payment.log   {"ts": "2026-11-29T16:52:22", "service": "payment", "event": "payment_started", "trace_id": "341f6fb4-0d09-4a33-aba2-0350a6cfb6c2", "order_id": "ok-order-1", "amount": 49.99, "injected_delay_s": 0.0}
payment.log   {"ts": "2026-11-29T16:52:22", "service": "payment", "event": "request_completed", "trace_id": "341f6fb4-0d09-4a33-aba2-0350a6cfb6c2", "path": "/pay", "status": 200, "latency_ms": 0.7, "outcome": "success"}
checkout.log  {"ts": "2026-11-29T16:52:22", "service": "checkout", "event": "request_completed", "trace_id": "341f6fb4-0d09-4a33-aba2-0350a6cfb6c2", "path": "/checkout", "status": 200, "latency_ms": 27.4, "outcome": "success"}
```

Phase 1 summary: **5/5 succeeded, error rate 0%, average latency 19.7 ms.**

### 2. Failure test: Payment delay (5 s) longer than the Checkout timeout (2 s)

![Timeout failure](evidence/screenshots/02-timeout-failure.png)

```
>>> Injecting 5s delay into Payment Service (Checkout timeout is 2s)
    {'delay_seconds': 5.0}

=== PHASE 2 - Payment delay (failure) ===
  POST /checkout -> HTTP 504 in  2027.9 ms  trace_id=ff43b7b7-e506-474e-be23-bbae911ce267
    {"error": "payment service timeout", "status": "failed", "trace_id": "ff43b7b7-e506-474e-be23-bbae911ce267"}
  POST /checkout -> HTTP 504 in  2017.1 ms  trace_id=184ee497-0fa5-474e-880d-4b155ea330c2
  POST /checkout -> HTTP 504 in  2015.9 ms  trace_id=3ba405ef-6cfe-440d-91d6-4c8932bcc0e9

  phase summary: 0/3 succeeded, phase error rate = 100%, phase avg latency = 2020.3 ms

  Checkout still running after timeouts: {'status': 'ok'}
```

- **Checkout detects the timeout.** Each request gives up after about 2 s and returns HTTP 504 `payment service timeout`. It does not wait for the full 5 s.
- **The service keeps running.** `GET /health` returns `ok` right after the failures, and the same Checkout process (same window) serves Phase 3.
- **The logs clearly show the failed requests.** These are Checkout's `ERROR` lines, visible in the bottom-left window:

```
{"ts": "2026-11-29T16:52:28", "service": "checkout", "event": "payment_timeout", "trace_id": "ff43b7b7-e506-474e-be23-bbae911ce267", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-1", "amount": 49.99}
{"ts": "2026-11-29T16:52:30", "service": "checkout", "event": "payment_timeout", "trace_id": "184ee497-0fa5-474e-880d-4b155ea330c2", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-2", "amount": 49.99}
{"ts": "2026-11-29T16:52:32", "service": "checkout", "event": "payment_timeout", "trace_id": "3ba405ef-6cfe-440d-91d6-4c8932bcc0e9", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-3", "amount": 49.99}
```

#### Following one failed request across both services by trace ID

![Trace across services](evidence/screenshots/04-trace-across-services.png)

`demo.py --phase trace` searches both log files for the last timed-out request, `trace_id=3ba405ef-6cfe-440d-91d6-4c8932bcc0e9`:

```
16:52:30  checkout  checkout_started    order fail-order-3
16:52:30  payment   payment_started     injected_delay_s: 5.0        <- Payment got the call and is sleeping
16:52:32  checkout  payment_timeout     level ERROR, timeout_s 2.0   <- Checkout gives up after 2 s
16:52:32  checkout  request_completed   status 504, latency_ms 2012.2, outcome failure
16:52:35  payment   request_completed   status 200, latency_ms 5000.6, outcome success   <- Payment finishes 3 s too late
```

This trace shows something neither service shows alone. Payment considers the request a *success* (200), but the customer got a *failure* (504). The root cause is Payment's latency, not a Payment error.

You can do this lookup on any log file:

```powershell
Select-String 3ba405ef-6cfe-440d-91d6-4c8932bcc0e9 evidence\checkout.log, evidence\payment.log
```

### 3. Recovery: delay removed

![Recovery](evidence/screenshots/03-recovery.png)

```
>>> Removing Payment Service delay
    {'delay_seconds': 0.0}

=== PHASE 3 - Recovery ===
  POST /checkout -> HTTP 200 in    30.0 ms  trace_id=07c9f795-de2f-4366-a034-47ec41ad2713
  POST /checkout -> HTTP 200 in    33.3 ms  trace_id=5978b64e-3661-4e22-b3db-08315a06223c
  POST /checkout -> HTTP 200 in    15.3 ms  trace_id=1c317b32-1a17-438c-a149-23e58a760902
  POST /checkout -> HTTP 200 in    33.2 ms  trace_id=022dfb05-327b-42cb-8071-cc4e20f9a06e
  POST /checkout -> HTTP 200 in    33.6 ms  trace_id=95896e7d-ef2d-4147-af63-626c1b34e3d3

  phase summary: 5/5 succeeded, phase error rate = 0%, phase avg latency = 29.1 ms
```

### Metrics across the three phases

![Metrics](evidence/screenshots/05-metrics.png)

Taken from `GET /metrics` on Checkout after each phase:

| After phase | success | failure | timeouts | Error rate (that phase) | Avg latency (that phase) | Cumulative error rate |
|---|---|---|---|---|---|---|
| 1. Normal | 5 | 0 | 0 | **0%** | **19.7 ms** | 0.0% |
| 2. Payment delayed | 5 | 3 | 3 | **100%** | **2020.3 ms** | 37.5% |
| 3. Recovered | 10 | 3 | 3 | **0%** | **29.1 ms** | 23.1% ↓ |

The error rate falls back to 0% for new requests, and the cumulative error rate keeps dropping (37.5% → 23.1%) as successful requests accumulate. Latency returns from about 2 s to the normal 20–30 ms range.

The latency histograms tell the same story. On Checkout, 10 requests finished in under 50 ms and the 3 timeouts landed in the 1–2.5 s bucket. On Payment, the 3 delayed calls landed in the 5–7.5 s bucket. See [`checkout_metrics.txt`](evidence/checkout_metrics.txt) and [`payment_metrics.txt`](evidence/payment_metrics.txt).

---

## Reflection

Metrics are usually the first signal that something is wrong. In this lab, Checkout's error rate jumped from 0% to 100%, its latency jumped from about 30 ms to about 2 s, and the timeout counter went up, all without anyone reading a log line. Logs explain *what* happened at each step. Checkout's `payment_timeout` ERROR entries showed that requests were failing because Payment did not answer within the 2-second limit, not because of a bug in Checkout itself. The trace ID ties the two services' logs into one story. Following a single ID showed that Payment received the request, slept for 5 s, and eventually returned a 200 "success" that Checkout had already given up on, which points straight at Payment's latency as the root cause. Together, metrics tell you *that* something is wrong and how widespread it is, traces tell you *where* in the call chain it went wrong, and logs tell you *why*. That makes the system much faster to diagnose than looking at any one service in isolation.
