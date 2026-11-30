"""Payment Service (port 5002). Supports a runtime-configurable delay for failure testing."""
import json, logging, os, sys, time, uuid
from flask import Flask, request, jsonify, g, Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

SERVICE = "payment"
app = Flask(__name__)
os.makedirs("logs", exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(message)s",
                    handlers=[logging.StreamHandler(sys.stdout),
                              logging.FileHandler(f"logs/{SERVICE}.log", encoding="utf-8")])
log = logging.getLogger(SERVICE)
logging.getLogger("werkzeug").setLevel(logging.WARNING)

STATE = {"delay": float(os.getenv("PAYMENT_DELAY_SECONDS", "0"))}

REQS = Counter("payment_requests_total", "Payment requests", ["outcome"])
LAT = Histogram("payment_request_latency_seconds", "Payment request latency")


def jlog(event, **kw):
    log.info(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "service": SERVICE,
                         "event": event, "trace_id": getattr(g, "trace_id", None), **kw}))


@app.before_request
def start():
    g.trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    g.start = time.perf_counter()


@app.after_request
def finish(resp):
    if request.path == "/pay":
        dur = time.perf_counter() - g.start
        LAT.observe(dur)
        outcome = "success" if resp.status_code < 400 else "failure"
        REQS.labels(outcome).inc()
        jlog("request_completed", path=request.path, status=resp.status_code,
             latency_ms=round(dur * 1000, 1), outcome=outcome)
    resp.headers["X-Trace-ID"] = g.trace_id
    return resp


@app.post("/pay")
def pay():
    body = request.get_json(silent=True) or {}
    jlog("payment_started", order_id=body.get("order_id"), amount=body.get("amount"),
         injected_delay_s=STATE["delay"])
    if STATE["delay"]:
        time.sleep(STATE["delay"])
    return jsonify(status="approved", payment_id=str(uuid.uuid4())[:8], trace_id=g.trace_id)


@app.post("/admin/delay")
def set_delay():
    STATE["delay"] = float((request.get_json(silent=True) or {}).get("seconds", 0))
    jlog("delay_changed", seconds=STATE["delay"])
    return jsonify(delay_seconds=STATE["delay"])


@app.get("/health")
def health():
    return jsonify(status="ok", delay_seconds=STATE["delay"])


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(port=5002, threaded=True)
