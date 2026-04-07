"""
Gunicorn production configuration for AlgoTrade Backend.

Usage:
    gunicorn -c gunicorn.conf.py main:app

Docs: https://docs.gunicorn.org/en/stable/configure.html
"""
import multiprocessing
import os

# ── Binding ────────────────────────────────────────────────────────────────────
# Listen only on localhost; nginx is the public-facing reverse proxy.
bind = "127.0.0.1:8000"

# ── Workers ────────────────────────────────────────────────────────────────────
# UvicornWorker provides the ASGI event-loop required by FastAPI / WebSockets.
worker_class = "uvicorn.workers.UvicornWorker"

# Rule of thumb: 2 × CPU cores + 1  (cap at 4 for a small VPS to avoid OOM)
workers = min(multiprocessing.cpu_count() * 2 + 1, 4)

# Each worker may handle multiple concurrent connections via threads
threads = 2

# ── Timeouts ───────────────────────────────────────────────────────────────────
# Increase for long-running backtest or broker API calls
timeout = 120
keepalive = 5
graceful_timeout = 30

# ── Logging ────────────────────────────────────────────────────────────────────
loglevel = "info"
accesslog = "logs/gunicorn_access.log"
errorlog  = "logs/gunicorn_error.log"
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(D)sµs'

# ── Process naming ─────────────────────────────────────────────────────────────
proc_name = "algotrade"

# ── Security ───────────────────────────────────────────────────────────────────
# Forward client IP from nginx X-Forwarded-For
forwarded_allow_ips = "*"
proxy_protocol = False
