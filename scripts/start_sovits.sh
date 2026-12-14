#!/usr/bin/env bash
# Starts GPT-SoVITS' own API once per build and waits until it answers.
#
# Why a service instead of importing the model: loading ~1.1 GB of weights takes tens
# of seconds and happens once, while the narration stage calls it thirty times over
# several threads. Driving `api_v2.py` is also what upstream supports, so an interface
# change lands upstream before it breaks us.
#
# Nothing here needs a key: the weights are public and the clone is local maths.
set -euo pipefail

RUNTIME_DIR="${1:-third_party/GPT-SoVITS}"
PORT="${2:-9880}"
LOG="${3:-sovits.log}"

if [ ! -f "$RUNTIME_DIR/api_v2.py" ]; then
  echo "GPT-SoVITS runtime missing: $RUNTIME_DIR/api_v2.py" >&2
  exit 1
fi

cd "$RUNTIME_DIR"
# `api_v2.py` binds loopback and reads the weights from its own config; the checkout's
# pre-trained directories are what the build downloaded.
python3 api_v2.py -a 127.0.0.1 -p "$PORT" -c GPT_SoVITS/configs/tts_infer.yaml \
  > "../$LOG" 2>&1 &
echo $! > "../sovits.pid"

# Readiness means "any HTTP response", not "a successful synthesis": a probe with an
# empty reference legitimately answers 400, and treating that as failure would wait
# forever on a perfectly healthy server.
for _ in $(seq 1 180); do
  if python3 - "$PORT" <<'PY'
import socket, sys
port = int(sys.argv[1])
try:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        # Send a minimal request and accept any reply: a 400 or 404 still proves that
        # the process is listening and its HTTP stack is up.
        sock.sendall(b"GET / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        data = sock.recv(64)
    raise SystemExit(0 if data.startswith(b"HTTP/") else 1)
except Exception:
    raise SystemExit(1)
PY
  then
    echo "GPT-SoVITS ready on 127.0.0.1:$PORT"
    exit 0
  fi
  sleep 2
done

echo "GPT-SoVITS did not become ready; last log lines:" >&2
tail -40 "../$LOG" >&2 || true
exit 1