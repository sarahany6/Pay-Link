#!/usr/bin/env bash
# Retry the health check instead of sleeping a fixed time.
for i in $(seq 1 30); do
  if curl -sf http://localhost:8000/health; then
    echo "App is healthy"
    exit 0
  fi
  sleep 2
done
echo "App did not become healthy. Logs:"
docker compose logs
exit 1
