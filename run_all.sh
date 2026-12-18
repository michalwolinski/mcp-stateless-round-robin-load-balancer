#!/usr/bin/env bash
# Runs every scenario on the host that has the compose stack up. Writes runs/*.json.
set -euo pipefail
cd "$(dirname "$0")"
NET=mcpstateless_default
RUN="docker run --rm --network $NET -v $PWD:/lab probe-client"
mkdir -p runs
$RUN python run.py s1s2
$RUN python run.py s3
$RUN python run.py s4
$RUN python run.py s6
$RUN python run.py s1c
$RUN python run.py s7
$RUN python run.py s8
# the same handshake measurement with 50 ms added to every request the client sends
docker run --rm --cap-add NET_ADMIN -e RTT_MS=50 --network $NET -v "$PWD:/lab" probe-client \
  sh -c 'tc qdisc add dev eth0 root netem delay 50ms && python run.py s3'
# rolling restart under load: one replica at a time, 40 s, 12 workers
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
