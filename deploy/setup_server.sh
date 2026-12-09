#!/usr/bin/env bash
# Installs po3bt's live alerts as an always-on systemd service on Ubuntu (e.g. an Oracle Cloud
# Always Free VM, x86 or ARM). Run it from a checkout of this repository on the server.
set -euo pipefail
APP=/opt/po3bt
cd "$(dirname "$0")/.."

sudo apt-get update -y
sudo apt-get install -y curl git rsync
id po3bt >/dev/null 2>&1 || sudo useradd --system --home-dir "$APP" --shell /usr/sbin/nologin po3bt

sudo mkdir -p "$APP/bin" "$APP/app"
if [ ! -x "$APP/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR="$APP/bin" UV_NO_MODIFY_PATH=1 sh
fi
sudo rsync -a --delete --exclude data --exclude .venv --exclude config/live.json ./ "$APP/app/"
[ -f "$APP/app/config/live.json" ] || sudo cp config/live.example.json "$APP/app/config/live.json"
# uv downloads Python 3.12 when the system has none; it must live under $APP, not root's home,
# or the service user could not run the venv's interpreter.
sudo env UV_PROJECT_ENVIRONMENT="$APP/venv" UV_CACHE_DIR="$APP/.cache/uv"   UV_PYTHON_INSTALL_DIR="$APP/python" "$APP/bin/uv" sync --no-dev --frozen --project "$APP/app"
[ -f /etc/po3bt-live.env ] || sudo install -m 600 deploy/po3bt-live.env.example /etc/po3bt-live.env
sudo chown -R po3bt: "$APP"

sudo cp deploy/po3bt-live.service /etc/systemd/system/po3bt-live.service
sudo systemctl daemon-reload
sudo systemctl enable po3bt-live

echo
echo "Next: put your tokens in /etc/po3bt-live.env   (sudo nano /etc/po3bt-live.env)"
echo "Check: sudo bash -c 'set -a; . /etc/po3bt-live.env; cd $APP/app; $APP/venv/bin/python -m po3bt.live check --config config/live.json'"
echo "Start: sudo systemctl restart po3bt-live    Logs: journalctl -u po3bt-live -f"
