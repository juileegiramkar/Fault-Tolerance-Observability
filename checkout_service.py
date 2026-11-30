"""Checkout Service (port 5001). Calls Payment with a timeout and propagates X-Trace-ID."""
import json, logging, os, sys, time, uuid
import requests
from flask import Flask, request, jsonify, g, Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

SERVICE = "checkout"
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://127.0.0.1:5002")
TIMEOUT = float(os.getenv("CHECKOUT_TIMEOUT_SECONDS", "2"))

app = Flask(__name__)
os.makedirs("logs", exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(message)s",
                    handlers=[logging.StreamHandler(sys.stdout),
                              logging.FileHandler(f"logs/{SERVICE}.log", encoding="utf-8")])
log = logging.getLogger(SERVICE)
logging.getLogger("werkzeug").setLevel(logging.WARNING)

REQS = Counter("checkout_requests_total", "Checkout requests", ["outcome"])
LAT = Histogram("checkout_request_latency_seconds", "Checkout request latency")
TIMEOUTS = Counter("checkout_payment_timeouts_total", "Payment calls that timed out")


def jlog(event, **kw):
    log.info(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "service": SERVICE,
                         "event": event, "trace_id": getattr(g, "trace_id", None), **kw}))


@app.before_request
def start():
    g.trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    g.start = time.perf_counter()


@app.after_request
def finish(resp):
    if request.path == "/checkout":
        dur = time.perf_counter() - g.start
        LAT.observe(dur)
        outcome = "success" if resp.status_code < 400 else "failure"
        REQS.labels(outcome).inc()
        jlog("request_completed", path=request.path, status=resp.status_code,
             latency_ms=round(dur * 1000, 1), outcome=outcome)
    resp.headers["X-Trace-ID"] = g.trace_id
    return resp


@app.post("/checkout")
def checkout():
    body = request.get_json(silent=True) or {}
    order = {"order_id": body.get("order_id", str(uuid.uuid4())[:8]), "amount": body.get("amount", 49.99)}
    jlog("checkout_started", **order)
    try:
        r = requests.post(f"{PAYMENT_URL}/pay", json=order, timeout=TIMEOUT,
                          headers={"X-Trace-ID": g.trace_id})
        r.raise_for_status()
    except requests.Timeout:
        TIMEOUTS.inc()
        jlog("payment_timeout", level="ERROR", timeout_s=TIMEOUT, **order)
        return jsonify(status="failed", error="payment service timeout", trace_id=g.trace_id), 504
    except requests.RequestException as e:
        jlog("payment_error", level="ERROR", error=str(e), **order)
        return jsonify(status="failed", error="payment service error", trace_id=g.trace_id), 502
    return jsonify(status="confirmed", order_id=order["order_id"], payment=r.json(), trace_id=g.trace_id)


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(port=5001, threaded=True)
