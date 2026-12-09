#!/bin/sh
set -eu

uvicorn app.main:app --host 127.0.0.1 --port 8080 --no-access-log &
server_pid=$!

stop_server() {
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
}

trap 'exit 0' INT TERM
trap stop_server EXIT

until python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/health', timeout=2).close()" 2>/dev/null; do
    kill -0 "$server_pid"
    sleep 1
done

while kill -0 "$server_pid" 2>/dev/null; do
    # The sampler talks to this sidecar's loopback server and has a separate transcode cache.
    timeout -k 5s 240s python -m app.channel_checks --next || true
    sleep "${CHECK_INTERVAL_SECONDS:-30}"
done
exit 1
