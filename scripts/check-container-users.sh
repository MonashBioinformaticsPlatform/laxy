#!/bin/bash
# Fails if the Laxy image or any prod app service would run as root.
# Usage: scripts/check-container-users.sh [image]   (default laxy:latest)
set -euo pipefail
cd "$(dirname "$0")/.."

image="${1:-laxy:latest}"
uid=$(docker run --rm --entrypoint id "$image" -u)
if [[ "$uid" == "0" ]]; then
    echo "FAIL: $image runs as root by default"
    exit 1
fi
echo "OK: $image runs as uid $uid"

# The prod compose file names .env as an env_file, so it must exist for config to render
if [[ ! -f .env ]]; then touch .env; trap 'rm -f .env' EXIT; fi
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --format json |
    python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
bad = [s for s in ("django", "queue-high", "queue-low", "celery-beat", "flower")
       if services[s].get("user", "") in ("", "root", "0") or services[s]["user"].startswith(("root:", "0:"))]
if bad:
    sys.exit(f"FAIL: prod services without a non-root user: {bad}")
print("OK: prod app services set a non-root user")
'
