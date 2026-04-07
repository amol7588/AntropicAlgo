# AlgoTrade — Server Setup Guide

## Architecture

```
Browser → nginx:80
              ├── /           → /var/www/algotrade  (Angular SPA)
              ├── /api/*      → gunicorn:8000       (FastAPI backend)
              ├── /fyers/*    → gunicorn:8000       (OAuth callback)
              └── /ws/*       → gunicorn:8000       (WebSocket)
```

## Prerequisites (Ubuntu 22.04)

```bash
# System packages
sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip nginx nodejs npm git

# Create web root
sudo mkdir -p /var/www/algotrade
sudo chown ubuntu:ubuntu /var/www/algotrade
```

## First-Time Server Setup

### 1. Clone the repo

```bash
cd /home/ubuntu
git clone https://github.com/amol7588/AlgoTrade_New.git AlgoTrade
cd AlgoTrade
```

### 2. Create Python virtualenv

```bash
python3.11 -m venv venv
source venv/bin/activate
pip install -r backend_ws/requirements.txt
```

### 3. Configure environment

```bash
cp backend_ws/.env.production.example backend_ws/.env
nano backend_ws/.env   # fill in real credentials
```

### 4. Install systemd service

```bash
sudo cp algotrade-backend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable algotrade-backend
sudo systemctl start algotrade-backend
sudo systemctl status algotrade-backend   # verify it's active
```

### 5. Configure nginx

```bash
sudo cp nginx.conf /etc/nginx/sites-available/algotrade
sudo ln -s /etc/nginx/sites-available/algotrade /etc/nginx/sites-enabled/algotrade
sudo nginx -t            # check config
sudo systemctl reload nginx
```

### 6. First deploy (build & publish frontend)

```bash
chmod +x deploy.sh
bash deploy.sh
```

---

## Subsequent Deploys

```bash
bash deploy.sh
```

---

## Useful Commands

| Task | Command |
|------|---------|
| View backend logs | `journalctl -u algotrade-backend -f` |
| View gunicorn access log | `tail -f backend_ws/logs/gunicorn_access.log` |
| Check nginx | `sudo nginx -t && sudo systemctl status nginx` |
| Restart backend | `sudo systemctl restart algotrade-backend` |
| Check service | `sudo systemctl status algotrade-backend` |
| API health | `curl http://localhost:8000/api/health` |

---

## Development (local)

```bash
# Backend
cd backend_ws
python main.py          # → http://localhost:8000

# Frontend
cd trading-terminal
npm start               # → http://localhost:4200
```
