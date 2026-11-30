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
evidence/               Captured output from a real run (see below)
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
.venv\Scripts\python demo.py
```

When a service's output is redirected to a file, the `demo.py` trace lookup reads `logs/checkout.log` and `logs/payment.log`. Option B handles this for you.

### Option B: one command (Git Bash / macOS / Linux)

```bash
./run_demo.sh
```

This starts both services with their logs going to `logs/`, runs `demo.py`, saves everything to `evidence/`, and stops the services.

---

## Results

Everything below is copied from a real run. The complete files are in [`evidence/`](evidence/):
[`demo_output.txt`](evidence/demo_output.txt), [`checkout.log`](evidence/checkout.log), [`payment.log`](evidence/payment.log), [`checkout_metrics.txt`](evidence/checkout_metrics.txt), [`payment_metrics.txt`](evidence/payment_metrics.txt).

### 1. Successful Checkout → Payment request

Client response:

```
POST /checkout -> HTTP 200 in 11.1 ms  trace_id=6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec
{"order_id": "ok-order-1", "payment": {"payment_id": "...", "status": "approved",
 "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec"}, "status": "confirmed",
 "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec"}
```

The same `trace_id` appears in the logs of both services:

```
checkout.log  {"ts": "2026-11-29T16:42:07", "service": "checkout", "event": "checkout_started", "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec", "order_id": "ok-order-1", "amount": 49.99}
payment.log   {"ts": "2026-11-29T16:42:07", "service": "payment", "event": "payment_started", "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec", "order_id": "ok-order-1", "amount": 49.99, "injected_delay_s": 0.0}
payment.log   {"ts": "2026-11-29T16:42:07", "service": "payment", "event": "request_completed", "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec", "path": "/pay", "status": 200, "latency_ms": 0.3, "outcome": "success"}
checkout.log  {"ts": "2026-11-29T16:42:07", "service": "checkout", "event": "request_completed", "trace_id": "6af40ab9-a2a0-4e6d-9fb8-aa7e5c1b5eec", "path": "/checkout", "status": 200, "latency_ms": 8.6, "outcome": "success"}
```

Phase 1 summary: **5/5 succeeded, error rate 0%, average latency 28.6 ms.**

### 2. Failure test: Payment delay (5 s) longer than the Checkout timeout (2 s)

```
>>> Injecting 5s delay into Payment Service (Checkout timeout is 2s)
    {'delay_seconds': 5.0}

=== PHASE 2 - Payment delay (failure) ===
  POST /checkout -> HTTP 504 in  2028.0 ms  trace_id=325b9995-1d47-4b49-b022-7b87740efe51
    {"error": "payment service timeout", "status": "failed", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51"}
  POST /checkout -> HTTP 504 in  2015.6 ms  trace_id=de9c909a-922f-40c5-ad84-245b9387059e
  POST /checkout -> HTTP 504 in  2016.4 ms  trace_id=20f169ba-cd53-457e-afa3-6538830465a6

  phase summary: 0/3 succeeded, phase error rate = 100%, phase avg latency = 2020.0 ms

  Checkout still running after timeouts: {'status': 'ok'}
```

- **Checkout detects the timeout.** Each request gives up after about 2 s and returns HTTP 504 `payment service timeout`. It does not hang for the full 5 s.
- **The service keeps running.** `GET /health` returns `ok` right after the failures, and Phase 3 is served by the same process.
- **The logs clearly show the failed requests.** Here are Checkout's `ERROR` lines:

```
{"ts": "2026-11-29T16:42:09", "service": "checkout", "event": "payment_timeout", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-1", "amount": 49.99}
{"ts": "2026-11-29T16:42:11", "service": "checkout", "event": "payment_timeout", "trace_id": "de9c909a-922f-40c5-ad84-245b9387059e", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-2", "amount": 49.99}
{"ts": "2026-11-29T16:42:13", "service": "checkout", "event": "payment_timeout", "trace_id": "20f169ba-cd53-457e-afa3-6538830465a6", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-3", "amount": 49.99}
```

#### Following one failed request across both services by trace ID

Filtering both log files for `trace_id=325b9995-1d47-4b49-b022-7b87740efe51` reconstructs the whole story:

```
16:42:07  checkout  checkout_started    order fail-order-1
16:42:07  payment   payment_started     injected_delay_s: 5.0        <- Payment got the call and is sleeping
16:42:09  checkout  payment_timeout     level ERROR, timeout_s 2.0   <- Checkout gives up after 2 s
16:42:09  checkout  request_completed   status 504, latency_ms 2025.2, outcome failure
16:42:12  payment   request_completed   status 200, latency_ms 5000.8, outcome success   <- Payment finishes 3 s too late
```

The raw lines (printed by `demo.py`, see `evidence/demo_output.txt`):

```
checkout.log: {"ts": "2026-11-29T16:42:07", "service": "checkout", "event": "checkout_started", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "order_id": "fail-order-1", "amount": 49.99}
checkout.log: {"ts": "2026-11-29T16:42:09", "service": "checkout", "event": "payment_timeout", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "level": "ERROR", "timeout_s": 2.0, "order_id": "fail-order-1", "amount": 49.99}
checkout.log: {"ts": "2026-11-29T16:42:09", "service": "checkout", "event": "request_completed", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "path": "/checkout", "status": 504, ...}
payment.log:  {"ts": "2026-11-29T16:42:07", "service": "payment", "event": "payment_started", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "order_id": "fail-order-1", "amount": 49.99, "injected_delay_s": 5.0}
payment.log:  {"ts": "2026-11-29T16:42:12", "service": "payment", "event": "request_completed", "trace_id": "325b9995-1d47-4b49-b022-7b87740efe51", "path": "/pay", "status": 200, "latency_ms": 5000.8, ...}
```

This trace shows something neither service shows alone. Payment considers the request a *success* (200), but the customer got a *failure* (504). The root cause is Payment's latency, not a Payment error.

You can do this lookup on any log file:

```powershell
Select-String 325b9995-1d47-4b49-b022-7b87740efe51 evidence\checkout.log, evidence\payment.log
```

### 3. Recovery: delay removed

```
>>> Removing Payment Service delay
    {'delay_seconds': 0.0}

=== PHASE 3 - Recovery ===
  POST /checkout -> HTTP 200 in     9.4 ms  trace_id=a769b15c-dbd1-4d4a-85c3-bc2b0bd6480f
  POST /checkout -> HTTP 200 in     5.5 ms  trace_id=bef5b904-8d26-407e-b4ee-aa898dfdd272
  POST /checkout -> HTTP 200 in     5.4 ms  trace_id=24ee8908-1ef9-43d6-a82c-b1bb1e6ecfc3
  POST /checkout -> HTTP 200 in     5.8 ms  trace_id=f34215dd-a951-4ada-bb80-45643f11007e
  POST /checkout -> HTTP 200 in     5.2 ms  trace_id=38e14b16-5bea-407c-8cbf-87bc8f51e376

  phase summary: 5/5 succeeded, phase error rate = 0%, phase avg latency = 6.3 ms
```

### Metrics across the three phases

Taken from `GET /metrics` on Checkout after each phase:

| After phase | success | failure | timeouts | Error rate (that phase) | Avg latency (that phase) | Cumulative error rate |
|---|---|---|---|---|---|---|
| 1. Normal | 5 | 0 | 0 | **0%** | **28.6 ms** | 0.0% |
| 2. Payment delayed | 5 | 3 | 3 | **100%** | **2020.0 ms** | 37.5% |
| 3. Recovered | 10 | 3 | 3 | **0%** | **6.3 ms** | 23.1% ↓ |

The error rate falls back to 0% for new requests, and the cumulative error rate keeps dropping (37.5% → 23.1%) as successful requests accumulate. Latency returns from about 2 s to a few milliseconds.

The latency histogram shows the same thing. Ten requests finished in under 50 ms, and the three timeouts landed in the 1–2.5 s bucket. On the Payment side, the three delayed calls landed in the 5–7.5 s bucket.

```
# evidence/checkout_metrics.txt
checkout_requests_total{outcome="success"} 10.0
checkout_requests_total{outcome="failure"} 3.0
checkout_payment_timeouts_total 3.0
checkout_request_latency_seconds_bucket{le="0.05"} 10.0
checkout_request_latency_seconds_bucket{le="1.0"} 10.0
checkout_request_latency_seconds_bucket{le="2.5"} 13.0
checkout_request_latency_seconds_count 13.0

# evidence/payment_metrics.txt
payment_requests_total{outcome="success"} 13.0
payment_request_latency_seconds_bucket{le="5.0"} 10.0
payment_request_latency_seconds_bucket{le="7.5"} 13.0
```

---

## Reflection

Metrics are usually the first signal that something is wrong. In this lab, Checkout's error rate jumped from 0% to 100%, its latency jumped from about 30 ms to about 2 s, and the timeout counter went up, all without anyone reading a log line. Logs explain *what* happened at each step. Checkout's `payment_timeout` ERROR entries showed that requests were failing because Payment did not answer within the 2-second limit, not because of a bug in Checkout itself. The trace ID ties the two services' logs into one story. Following a single ID showed that Payment received the request, slept for 5 s, and eventually returned a 200 "success" that Checkout had already given up on, which points straight at Payment's latency as the root cause. Together, metrics tell you *that* something is wrong and how widespread it is, traces tell you *where* in the call chain it went wrong, and logs tell you *why*. That makes the system much faster to diagnose than looking at any one service in isolation.
