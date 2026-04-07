
import sys
import os
from datetime import datetime, timedelta

# Add current directory to path
sys.path.append(os.getcwd())

import main
from main import SmcBacktestRequest

def check_today_backtest():
    now = datetime.now()
    yesterday = now - timedelta(days=1)
    
    req = SmcBacktestRequest(
        symbol="NSE:NIFTY50-INDEX",
        resolution="5",
        date_from=yesterday.strftime("%Y-%m-%d"),
        date_to=now.strftime("%Y-%m-%d"),
        quantity=50,
        delta=0.60,
        target=20,
        stop_loss=40,
        avg_trigger=20,
        avg_sl=20,
        halt_scanning_when_open=True
    )
    
    print(f"Running backtest for {req.symbol} from {req.date_from} to {req.date_to}...")
    
    # We need to mock the data because Fyers API depends on auth
    # Instead, let's just see what's in the CSVs already if any
    
    # Actually, let's try to call process_smc_strategy with data from the CSV if we can
    # But CSV doesn't have OHLC for all bars, only signals.
    
    print("Checking smc_live_signals.csv for today's entries...")
    today_str = now.strftime("%Y-%m-%d")
    count = 0
    try:
        with open("smc_live_signals.csv", "r") as f:
            for line in f:
                if line.startswith(today_str):
                    print(line.strip())
                    count += 1
    except:
        print("CSV not found or error reading.")
    
    print(f"Found {count} signals in CSV for today.")

if __name__ == "__main__":
    check_today_backtest()
