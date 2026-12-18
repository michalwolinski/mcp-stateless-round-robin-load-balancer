#!/usr/bin/env bash
# Only the rolling-restart load runs of run_all.sh (40 s, 12 workers, one replica restarted at +8, +18 and +28 s).
# Writes runs/load-<stack>.json and runs/load-<stack>-calls.json (one row per call: start second, ms, worked, replica or error).
set -euo pipefail
cd "$(dirname "$0")"
NET=mcpstateless_default
mkdir -p runs
roll() { # stack replica-prefix
  local stack=$1 a=$2 b=$3 c=$4
  docker run -d --name loadgen --network $NET -v "$PWD:/lab" probe-client python run.py load "$stack" 40 >/dev/null
  sleep 8;  docker restart -t 1 "mcpstateless-$a-1" >/dev/null
  sleep 10; docker restart -t 1 "mcpstateless-$b-1" >/dev/null
  sleep 10; docker restart -t 1 "mcpstateless-$c-1" >/dev/null
  docker wait loadgen >/dev/null; docker logs loadgen 2>&1 | tail -3 | cut -c1-200; docker rm loadgen >/dev/null
  sleep 3
}
roll legacy_sticky v1a v1b v1c
roll legacy_stateless v1sa v1sb v1sc
roll modern_rr v2a v2b v2c
