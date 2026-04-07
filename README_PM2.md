# AlgoTrade — PM2 Setup Guide (Windows Alternative)

If you don't want to use NSSM, **PM2** is the best alternative. It’s a professional process manager that runs through Node.js.

## Prerequisites
1. **Node.js**: [Download & Install](https://nodejs.org/).
2. **PM2**: Install globally by running:
   ```cmd
   npm install -g pm2
   ```

---

## 🛠️ Step 1: Start the Backend with PM2

Open Command Prompt (as Administrator) in `C:\AlgoTrade\backend`:

```cmd
:: Use the python interpreter from your virtual environment to run uvicorn
pm2 start venv\Scripts\python.exe --name AlgoTradeBackend -- -m uvicorn main:app --host 127.0.0.1 --port 8000
```

---

## 🛠️ Step 2: Make it Start at Boot

On Windows, PM2 needs a small extra tool to stay alive after a reboot:

1. **Install the Windows startup helper**:
   ```cmd
   npm install -g pm2-windows-startup
   pm2-startup install
   ```
2. **Save the current list**:
   ```cmd
   pm2 save
   ```

---

## 📊 Useful PM2 Commands

| Action | Command |
|------|---------|
| View Logs | `pm2 logs AlgoTradeBackend` |
| View Status | `pm2 list` |
| Restart App | `pm2 restart AlgoTradeBackend` |
| Stop App | `pm2 stop AlgoTradeBackend` |
| Delete from PM2 | `pm2 delete AlgoTradeBackend` |

---

## 🛠️ Alternative: Windows Task Scheduler (No Tools)

If you want **no extra tools** (even no PM2), do this:

1. Open **Task Scheduler**.
2. **Create Basic Task** named "AlgoTradeStartup".
3. Trigger: **When the computer starts**.
4. Action: **Start a program**.
5. Program/script: `C:\AlgoTrade\start_backend.bat`.
6. Click Finish, then right-click the task → **Properties**.
7. check **Run whether user is logged on or not**.
