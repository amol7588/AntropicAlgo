
import sys
import os
from datetime import datetime, timedelta

# Add current directory to path
sys.path.append(os.getcwd())

import fyers_config
import main
from main import SmcBacktestRequest, check_live_signal

def test():
    print("Testing check_live_signal endpoint...")
    try:
        symbol = "NSE:NIFTY50-INDEX"
        now = datetime.now()
        date_from = (now - timedelta(days=2)).strftime("%Y-%m-%d")
        date_to = now.strftime("%Y-%m-%d")
        
        req = SmcBacktestRequest(
            symbol=symbol,
            resolution="5",
            date_from=date_from,
            date_to=date_to,
            quantity=50,
            delta=0.60,
            target=20,
            stop_loss=40,
            avg_trigger=20,
            avg_sl=20,
            enable_averaging=True,
            start_time="09:15",
            end_time="15:30",
            halt_scanning_when_open=True
        )
        
        result = check_live_signal(req)
        print(f"Success: {result['success']}")
        print(f"Has Signal: {result.get('has_signal')}")
        if result.get('signal'):
            print(f"Signal: {result['signal']['entry_time']} | {result['signal']['outcome']}")
        
        print("\nChecking CSV for today's entries...")
        count = 0
        today_str = now.strftime("%Y-%m-%d")
        if os.path.exists("smc_live_signals.csv"):
            with open("smc_live_signals.csv", "r") as f:
                for line in f:
                    if line.startswith(today_str):
                        print(line.strip())
                        count += 1
        print(f"Found {count} signals in CSV for today.")
        
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test()
