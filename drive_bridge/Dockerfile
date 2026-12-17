FROM ghcr.io/home-assistant/base:latest

# Only pure-Python libraries are used, so nothing has to be compiled.
# Versions are pinned in requirements.txt (watched by Dependabot).
COPY requirements.txt /tmp/requirements.txt
RUN apk add --no-cache python3 py3-pip \
    && python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL io.hass.version="0.2.3" io.hass.type="app" io.hass.arch="aarch64|amd64"

CMD [ "/run.sh" ]
