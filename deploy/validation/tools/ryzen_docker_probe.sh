#!/bin/sh
echo "--- docker ps ---"
timeout 15 docker ps 2>&1 | head -3
echo "--- docker version (server) ---"
timeout 15 docker version --format '{{.Server.Version}}' 2>&1 | head -2
echo "--- socket ---"
ls -l /var/run/docker.sock 2>&1
echo "--- docker group ---"
getent group docker 2>&1
echo "--- compose ---"
docker compose version 2>&1 | head -1
echo "--- sudo non-interactive ---"
sudo -n true 2>&1 | head -1
