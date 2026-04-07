# AlgoTrade — IIS Setup Guide

This guide describes how to deploy the AlgoTrade Frontend on **IIS** and the Backend as a Windows Service.

## Prerequisites

1.  **IIS (Internet Information Services)**: Enabled in "Windows Features".
2.  **URL Rewrite Module**: [Download & Install](https://www.iis.net/downloads/microsoft/url-rewrite).
3.  **Application Request Routing (ARR) 3.0**: [Download & Install](https://www.iis.net/downloads/microsoft/application-request-routing).
4.  **NSSM**: [Download](https://nssm.cc/download).

---

## 🛠️ Step 1: Enable IIS Proxy (ARR)

After installing ARR, you must enable the proxy functionality:
1.  Open **IIS Manager**.
2.  Click on your **Server Name** in the left panel.
3.  Double-click **Application Request Routing Cache**.
4.  In the right panel, click **Server Proxy Settings**.
5.  Check **Enable proxy**.
6.  Click **Apply**.

---

## 🛠️ Step 2: Backend Setup (NSSM)

Follow the same steps as in `README_WINDOWS.md` to register `AlgoTradeBackend` as a service on port 8000.

---

## 🛠️ Step 3: Frontend Setup (IIS)

1.  **Extract** the `frontend` folder from the package to `C:\inetpub\wwwroot\algotrade`.
2.  Ensure `web.config` is present in that folder.
3.  Open **IIS Manager**.
4.  Right-click **Sites** → **Add Website**.
    - **Site name**: `AlgoTrade`
    - **Physical path**: `C:\inetpub\wwwroot\algotrade`
    - **Port**: `80` (or your preferred port)
5.  Click **OK**.

---

## 🛠️ Step 4: Secure the Backend Port (Firewall)

**Critical:** Ensure port 8000 is **not publicly accessible** — only IIS on port 80 should be reachable from the internet. The backend (Uvicorn) already binds to `127.0.0.1:8000` (localhost only), but you should also add a firewall rule to block it as a safety net.

Run in PowerShell as Administrator:
```powershell
# Block inbound traffic on port 8000 from external sources
netsh advfirewall firewall add rule name="Block AlgoTrade Backend Port 8000" `
    protocol=TCP dir=in localport=8000 action=block

# Allow port 80 (IIS) if not already open
netsh advfirewall firewall add rule name="Allow HTTP Port 80" `
    protocol=TCP dir=in localport=80 action=allow
```

> ✅ After this, the backend is only reachable internally via `127.0.0.1:8000`,
> and all public traffic flows exclusively through IIS on port 80.

---

## 🛠️ Step 5: Verification

1.  Visit `http://localhost`.
2.  The Angular app should load.
3.  Try logging in. IIS will use the `web.config` rules to proxy `/api` requests to the uvicorn backend on port 8000.

---

## Troubleshooting

- **404 on Refresh**: Ensure the **URL Rewrite** module is installed.
- **502.3 Bad Gateway**: Ensure the **ARR Proxy** is enabled and the Python backend is running.
- **Static files not loading**: Ensure the IIS user has read permissions to the `C:\inetpub\wwwroot\algotrade` folder.
