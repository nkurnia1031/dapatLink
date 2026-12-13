#!/bin/bash
set -e
tor --SocksPort 127.0.0.1:9050 --DataDirectory /tmp/tor-data --Log "notice file /tmp/tor.log" &
for i in $(seq 1 90); do
  if grep -q "Bootstrapped 100%" /tmp/tor.log 2>/dev/null; then break; fi
  sleep 1
done
exec gunicorn -b 0.0.0.0:8200 -w 1 --threads 8 --timeout 420 server:app
