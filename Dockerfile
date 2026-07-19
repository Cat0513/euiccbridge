# euiccbridge control-plane container: AT/PDU SMS, eSIM (lpac), QMI/AT
# diagnostics. Does NOT bring up the cellular data connection -- that stays
# with the host's own network stack (e.g. OpenWrt's netifd/ModemManager
# managing wwan0), so this container only needs the character devices
# passed through, never --network host.
FROM python:3.11-slim

# lpac is intentionally not vendored in this repo (see README) -- fetched
# from the official upstream release at build time instead. Pin the version
# so builds are reproducible; bump deliberately.
ARG LPAC_VERSION=v2.3.0
ARG LPAC_ASSET=lpac-linux-x86_64-with-qmi.zip

RUN apt-get update && apt-get install -y --no-install-recommends \
        libqmi-utils \
        libqmi-proxy \
        libpcsclite1 \
        socat \
        curl \
        ca-certificates \
        unzip \
    && rm -rf /var/lib/apt/lists/*

# "-with-qmi" build: this project's config.lpac_apdu defaults to "qmi", so
# lpac needs its QMI APDU backend linked in, not just the plain build.
RUN curl -fsSL -o /tmp/lpac.zip \
        "https://github.com/estkme-group/lpac/releases/download/${LPAC_VERSION}/${LPAC_ASSET}" \
    && unzip -o /tmp/lpac.zip lpac -d /usr/local/bin \
    && chmod +x /usr/local/bin/lpac \
    && rm /tmp/lpac.zip \
    && ldd /usr/local/bin/lpac \
    && ! ldd /usr/local/bin/lpac | grep -q "not found"

WORKDIR /app
COPY pyproject.toml ./
COPY euiccbridge ./euiccbridge
COPY scripts/sms_notify.py scripts/sms_email_notify.py scripts/generate-config.py ./scripts/
# [web] extra installs the web API (FastAPI + uvicorn) -- gated at runtime
# on EUICCBRIDGE_API_KEY being set (see docker-entrypoint.sh), not on
# whether this extra is installed, so it's always baked in for simplicity.
RUN pip install --no-cache-dir '.[web]' && mkdir -p /opt/euiccbridge

# Baked in as a sane default so the image is self-contained (e.g. `docker
# run` without compose), but compose.yaml bind-mounts the host copy over
# this path -- editing scripts/docker-entrypoint.sh and restarting the
# container picks it up without an image rebuild.
COPY scripts/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
