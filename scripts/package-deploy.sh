#!/bin/sh
# Builds dist/euiccbridge-deploy.tar.gz -- exactly the files a Docker
# deployment (OpenWrt or any Linux host) needs, nothing else (no tests,
# docs, git history, VM backups, or real secrets). Run this locally
# whenever the deployable files change, then scp/upload the resulting
# tarball to the target host and extract it there.
#
# Usage: ./scripts/package-deploy.sh [output-path]
set -eu

cd "$(dirname "$0")/.."

OUT="${1:-dist/euiccbridge-deploy.tar.gz}"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/scripts" "$STAGE/deploy/data" "$STAGE/webui"

cp Dockerfile compose.yaml .dockerignore .env.example pyproject.toml "$STAGE/"
cp -R euiccbridge "$STAGE/euiccbridge"
cp scripts/docker-entrypoint.sh \
   scripts/detect-devices.sh \
   scripts/generate-config.py \
   scripts/sms_notify.py \
   scripts/sms_email_notify.py \
   "$STAGE/scripts/"
cp webui/nginx.conf webui/index.html webui/app.js webui/style.css "$STAGE/webui/"
touch "$STAGE/deploy/data/.gitkeep"

# .env deliberately NOT included -- it holds real SMTP credentials/allowlist
# and should be created fresh on the target host (cp .env.example .env,
# fill in real values there), never transferred as a bundled file.

find "$STAGE" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$STAGE" -name "*.pyc" -delete

mkdir -p "$(dirname "$OUT")"
tar czf "$OUT" -C "$STAGE" .

echo "wrote $OUT ($(du -h "$OUT" | cut -f1))"
echo "contents:"
tar tzf "$OUT" | sed 's/^/  /'
