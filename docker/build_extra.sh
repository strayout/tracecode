#!/usr/bin/env bash
set -euo pipefail
docker tag tracecode-sandbox:py311 tracecode-sandbox:base-git
docker build -t tracecode-sandbox:py311 -f /mnt/d/tracecode/docker/Dockerfile.sandbox.extra /mnt/d/tracecode/docker
docker run --rm --network=none --user 1000:1000 tracecode-sandbox:py311 \
  python -c "import numpy, fastapi, pydantic, httpx, pytest; print('SANDBOX_V2_OK', numpy.__version__, fastapi.__version__, pytest.__version__)"
