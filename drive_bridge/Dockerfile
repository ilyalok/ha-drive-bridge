FROM ghcr.io/home-assistant/base:latest

# Only pure-Python libraries are used, so nothing has to be compiled.
RUN apk add --no-cache python3 py3-pip \
    && python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir \
        requests==2.32.3 \
        pypdf==5.1.0 \
        openpyxl==3.1.5

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL io.hass.version="0.1.2" io.hass.type="app" io.hass.arch="aarch64|amd64"

CMD [ "/run.sh" ]
