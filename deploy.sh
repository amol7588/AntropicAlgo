#!/bin/bash
# ==============================================================================
#  deploy.sh — AlgoTrade One-Command Deploy Script
#
#  Run on the server after pulling/uploading the latest code.
#  Usage:  bash deploy.sh
#
#  Prerequisites (first-time only):
#    - Python venv at /home/ubuntu/AlgoTrade/venv/
#    - Node.js 20+ and npm installed
#    - nginx + systemd unit installed (see algotrade-backend.service)
#    - /var/www/algotrade owned by ubuntu: sudo chown -R ubuntu:ubuntu /var/www/algotrade
# ==============================================================================

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$REPO_DIR/backend_ws"
FRONTEND_DIR="$REPO_DIR/trading-terminal"
WEB_ROOT="/var/www/algotrade"
SERVICE_NAME="algotrade-backend"
VENV="$REPO_DIR/venv"

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║         AlgoTrade Production Deploy                  ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# ── 1. Pull latest code ─────────────────────────────────────────────────────
echo "▶ [1/5] Pulling latest code..."
git -C "$REPO_DIR" pull origin main
echo "   ✅ Done"

# ── 2. Python dependencies ──────────────────────────────────────────────────
echo "▶ [2/5] Installing Python dependencies..."
source "$VENV/bin/activate"
pip install --upgrade pip -q
pip install -r "$BACKEND_DIR/requirements.txt" -q
echo "   ✅ Done"

# ── 3. Build Angular frontend ────────────────────────────────────────────────
echo "▶ [3/5] Building Angular frontend (production)..."
cd "$FRONTEND_DIR"
npm ci --silent
npm run build:prod
echo "   ✅ Done — output: $FRONTEND_DIR/dist/trading-terminal/browser/"

# ── 4. Publish static files ──────────────────────────────────────────────────
echo "▶ [4/5] Publishing to nginx web root ($WEB_ROOT)..."
sudo mkdir -p "$WEB_ROOT"
sudo rsync -av --delete "$FRONTEND_DIR/dist/trading-terminal/browser/" "$WEB_ROOT/"
sudo chown -R www-data:www-data "$WEB_ROOT"
echo "   ✅ Done"

# ── 5. Restart backend service ───────────────────────────────────────────────
echo "▶ [5/5] Restarting $SERVICE_NAME service..."
sudo systemctl restart "$SERVICE_NAME"
sleep 2
STATUS=$(sudo systemctl is-active "$SERVICE_NAME")
if [ "$STATUS" = "active" ]; then
    echo "   ✅ Service is running (active)"
else
    echo "   ❌ Service status: $STATUS — check logs with: journalctl -u $SERVICE_NAME -n 50"
    exit 1
fi

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║  🚀  Deploy complete!                                ║"
echo "║  Visit: http://188.241.61.69                         ║"
echo "║  API:   http://188.241.61.69/api/health              ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""
