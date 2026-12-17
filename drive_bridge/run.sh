#!/usr/bin/with-contenv bashio
set -e
mkdir -p /data/secret
chmod 700 /data/secret
cd /app
exec /opt/venv/bin/python3 -u server.py
