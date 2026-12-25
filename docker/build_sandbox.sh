#!/usr/bin/env bash
set -euo pipefail

mkdir -p /etc/docker
cat > /etc/docker/daemon.json << 'EOF'
{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://docker.1ms.run"
  ]
}
EOF

systemctl restart docker || service docker restart
sleep 2

if ! docker image inspect python:3.11-slim >/dev/null 2>&1; then
  if ! timeout 90 docker pull python:3.11-slim; then
    echo "Direct pull failed; trying docker.m.daocloud.io mirror..."
    timeout 120 docker pull docker.m.daocloud.io/library/python:3.11-slim
    docker tag docker.m.daocloud.io/library/python:3.11-slim python:3.11-slim
  fi
fi

docker build -t tracecode-sandbox:py311 -f /mnt/d/tracecode/docker/Dockerfile.sandbox /mnt/d/tracecode/docker

docker run --rm \
  --network=none \
  --memory=512m \
  --cpus=1 \
  --pids-limit=64 \
  --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --security-opt=no-new-privileges \
  --cap-drop=ALL \
  --user 1000:1000 \
  tracecode-sandbox:py311 \
  python -c "import os, pytest; print('SANDBOX_SMOKE_OK', os.getuid(), pytest.__version__)"
