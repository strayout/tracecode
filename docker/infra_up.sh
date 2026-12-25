#!/usr/bin/env bash
set -euo pipefail

pull_with_mirror() {
  local img="$1"
  local mirror_img="$2"
  if docker image inspect "$img" >/dev/null 2>&1; then
    echo "[ok] image $img already present"
    return 0
  fi
  if timeout 120 docker pull "$img"; then
    return 0
  fi
  echo "[warn] direct pull failed for $img, trying mirror $mirror_img"
  timeout 180 docker pull "$mirror_img"
  docker tag "$mirror_img" "$img"
}

pull_with_mirror "redis:7-alpine" "docker.m.daocloud.io/library/redis:7-alpine"
pull_with_mirror "mysql:8.0" "docker.m.daocloud.io/library/mysql:8.0"

docker volume create tracecode_redis_data >/dev/null
docker volume create tracecode_mysql_data >/dev/null

if ! docker container inspect tracecode-redis >/dev/null 2>&1; then
  docker run -d --name tracecode-redis --restart unless-stopped \
    -p 127.0.0.1:6379:6379 \
    -v tracecode_redis_data:/data \
    redis:7-alpine redis-server --appendonly yes
else
  docker start tracecode-redis >/dev/null
fi

if ! docker container inspect tracecode-mysql >/dev/null 2>&1; then
  docker run -d --name tracecode-mysql --restart unless-stopped \
    -p 127.0.0.1:3306:3306 \
    -v tracecode_mysql_data:/var/lib/mysql \
    -e MYSQL_ROOT_PASSWORD=tracecode_root_dev \
    -e MYSQL_DATABASE=tracecode \
    -e MYSQL_USER=tracecode \
    -e MYSQL_PASSWORD=tracecode_dev \
    mysql:8.0 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
else
  docker start tracecode-mysql >/dev/null
fi

echo "Waiting for Redis..."
for i in $(seq 1 20); do
  if docker exec tracecode-redis redis-cli ping 2>/dev/null | grep -q PONG; then
    echo "REDIS_READY"
    break
  fi
  sleep 1
done

echo "Waiting for MySQL..."
for i in $(seq 1 45); do
  if docker exec tracecode-mysql mysqladmin ping -h 127.0.0.1 -utracecode -ptracecode_dev --silent 2>/dev/null; then
    echo "MYSQL_READY"
    break
  fi
  sleep 2
done
