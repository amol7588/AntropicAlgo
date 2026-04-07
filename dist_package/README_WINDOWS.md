# AlgoTrade — Windows Server Setup Guide

This guide describes how to deploy AlgoTrade on a **Windows Server** (e.g., Windows Server 2022 / Windows 10/11 Pro).

## Prerequisites

1.  **Python 3.11+**: [Download](https://www.python.org/downloads/windows/). Ensure "Add Python to PATH" is checked.
2.  **Node.js 20+**: [Download](https://nodejs.org/).
3.  **Git**: [Download](https://git-scm.com/).
4.  **Nginx for Windows**: [Download Stable](https://nginx.org/en/download.html). Extract to `C:\nginx`.
5.  **NSSM (Service Manager)**: [Download](https://nssm.cc/download). Extract `win64\nssm.exe` to `C:\Windows\System32\`.

---

## 🛠️ First-Time Setup

### 1. Project Directory
Open PowerShell as Administrator:
```powershell
cd C:\
git clone https://github.com/amol7588/AlgoTrade_New.git AlgoTrade
cd AlgoTrade
```

### 2. Backend Environment
```powershell
cd backend_ws
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.production.example .env
# Edit .env and fill real credentials
notepad .env
```

### 3. Register Windows Service (NSSM)
Register the backend as a background service:
```powershell
nssm install AlgoTradeBackend "C:\AlgoTrade\backend_ws\venv\Scripts\python.exe" "main.py"
nssm set AlgoTradeBackend AppDirectory "C:\AlgoTrade\backend_ws"
nssm set AlgoTradeBackend AppParameters "-m uvicorn main:app --host 127.0.0.1 --port 8000"
nssm start AlgoTradeBackend
```

### 4. Configure Nginx for Windows
1.  Copy `nginx_windows.conf` to `C:\nginx\conf\algotrade.conf`.
2.  In `C:\nginx\conf\nginx.conf`, add this inside the `http` block:
    `include algotrade.conf;` (or replace the whole file).
3.  Start Nginx: `cd C:\nginx; start nginx`

---

## 🚀 Manual Deployment (Update)

Use the provided PowerShell script:
```powershell
.\deploy.ps1
```

---

## 📂 Directories Summary
- **Backend Code**: `C:\AlgoTrade\backend_ws`
- **Frontend Assets**: `C:\nginx\html\algotrade`
- **Config**: `C:\AlgoTrade\config` (contains service/nginx templates)
