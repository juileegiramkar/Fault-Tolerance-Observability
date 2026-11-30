"""Drives the three lab phases against running services: success -> timeout failure -> recovery.

Usage (both services must already be running):
    python demo.py [--logs-dir logs]
"""
import argparse, json, os, re, time
import requests

CHECKOUT = "http://127.0.0.1:5001"
PAYMENT = "http://127.0.0.1:5002"


def metric(text, name, labels=""):
    m = re.search(rf"^{re.escape(name)}{re.escape(labels)} ([0-9.e+-]+)$", text, re.M)
    return float(m.group(1)) if m else 0.0


def snapshot(title):
    text = requests.get(f"{CHECKOUT}/metrics").text
    ok = metric(text, "checkout_requests_total", '{outcome="success"}')
    bad = metric(text, "checkout_requests_total", '{outcome="failure"}')
    timeouts = metric(text, "checkout_payment_timeouts_total")
    lat_sum = metric(text, "checkout_request_latency_seconds_sum")
    lat_cnt = metric(text, "checkout_request_latency_seconds_count")
    total = ok + bad
    print(f"\n  [metrics after {title}] (cumulative, from GET {CHECKOUT}/metrics)")
    print(f"    checkout_requests_total{{outcome=\"success\"}} = {ok:.0f}")
    print(f"    checkout_requests_total{{outcome=\"failure\"}} = {bad:.0f}")
    print(f"    checkout_payment_timeouts_total           = {timeouts:.0f}")
    print(f"    cumulative error rate                     = {bad / total * 100 if total else 0:.1f}%")
    print(f"    cumulative avg latency                    = {lat_sum / lat_cnt * 1000 if lat_cnt else 0:.1f} ms")


def run_phase(title, n, tag):
    print(f"\n=== {title} ===")
    results = []
    for i in range(n):
        t0 = time.perf_counter()
        r = requests.post(f"{CHECKOUT}/checkout", json={"order_id": f"{tag}-order-{i + 1}", "amount": 49.99})
        ms = (time.perf_counter() - t0) * 1000
        body = r.json()
        results.append((r.status_code, ms, body["trace_id"]))
        print(f"  POST /checkout -> HTTP {r.status_code} in {ms:7.1f} ms  trace_id={body['trace_id']}")
        print(f"    {json.dumps(body)}")
    fails = sum(1 for s, _, _ in results if s >= 400)
    avg = sum(ms for _, ms, _ in results) / n
    print(f"\n  phase summary: {n - fails}/{n} succeeded, phase error rate = {fails / n * 100:.0f}%, "
          f"phase avg latency = {avg:.1f} ms")
    snapshot(title)
    return results


def trace(trace_id, logs_dir):
    print(f"\n=== Following trace_id={trace_id} across both services ===")
    for svc in ("checkout", "payment"):
        path = os.path.join(logs_dir, f"{svc}.log")
        with open(path, encoding="utf-8") as f:
            for line in f:
                if trace_id in line:
                    print(f"  {svc}.log: {line.rstrip()}")


def phase_success():
    print("Health:", requests.get(f"{CHECKOUT}/health").json(), requests.get(f"{PAYMENT}/health").json())
    run_phase("PHASE 1 - Normal operation", 5, "ok")


def phase_failure():
    print("\n>>> Injecting 5s delay into Payment Service (Checkout timeout is 2s)")
    print("   ", requests.post(f"{PAYMENT}/admin/delay", json={"seconds": 5}).json())
    failed = run_phase("PHASE 2 - Payment delay (failure)", 3, "fail")
    print("\n  Checkout still running after timeouts:", requests.get(f"{CHECKOUT}/health").json())
    return failed[0][2]


def phase_recovery():
    print("\n>>> Removing Payment Service delay")
    print("   ", requests.post(f"{PAYMENT}/admin/delay", json={"seconds": 0}).json())
    time.sleep(4)  # let the delayed payment calls finish so their logs land
    run_phase("PHASE 3 - Recovery", 5, "recover")


def last_failed_trace(logs_dir):
    """Most recent trace ID that Checkout logged as a payment timeout."""
    with open(os.path.join(logs_dir, "checkout.log"), encoding="utf-8") as f:
        ids = [json.loads(l)["trace_id"] for l in f if '"payment_timeout"' in l]
    return ids[-1] if ids else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs-dir", default="logs")
    ap.add_argument("--phase", choices=["all", "success", "failure", "recovery", "trace"], default="all",
                    help="run a single phase (handy for screenshots); default runs all of them")
    ap.add_argument("--trace-id", help="trace ID to follow with --phase trace (default: last timeout)")
    args = ap.parse_args()

    if args.phase == "all":
        phase_success()
        failed_id = phase_failure()
        phase_recovery()
        trace(failed_id, args.logs_dir)
    elif args.phase == "success":
        phase_success()
    elif args.phase == "failure":
        phase_failure()
    elif args.phase == "recovery":
        phase_recovery()
    else:
        trace(args.trace_id or last_failed_trace(args.logs_dir), args.logs_dir)


if __name__ == "__main__":
    main()
