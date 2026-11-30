#!/usr/bin/env bash
# One-shot: start both services, run all three phases, save evidence, stop services.
set -e
cd "$(dirname "$0")"
PY=${PY:-.venv/Scripts/python}; [ -x "$PY" ] || PY=.venv/bin/python
mkdir -p logs evidence && rm -f logs/*.log
export PYTHONUNBUFFERED=1
"$PY" payment_service.py  > logs/payment.log  2>&1 & P1=$!
"$PY" checkout_service.py > logs/checkout.log 2>&1 & P2=$!
trap 'kill $P1 $P2 2>/dev/null' EXIT
for i in $(seq 1 30); do curl -s localhost:5001/health >/dev/null && curl -s localhost:5002/health >/dev/null && break; sleep 0.5; done
"$PY" demo.py | tee evidence/demo_output.txt
sleep 1
curl -s localhost:5001/metrics | grep -E "^checkout_" > evidence/checkout_metrics.txt
curl -s localhost:5002/metrics | grep -E "^payment_"  > evidence/payment_metrics.txt
cp logs/checkout.log logs/payment.log evidence/
