#!/usr/bin/env bash
set -euo pipefail
docker stop tracecode-mysql tracecode-redis 2>/dev/null || true
echo "INFRA_STOPPED"
