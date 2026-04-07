
import sys
import os
import time
from datetime import datetime, timedelta

# Add current directory to path
sys.path.append(os.getcwd())

import fyers_config
import main
from main import SmcBacktestRequest, process_smc_strategy

def verify():
    print("Verifying signals for TODAY...")
    try:
        fyers = fyers_config.get_fyers_session()
        symbol = "NSE:NIFTY50-INDEX"
        now = datetime.now()
        date_from = (now - timedelta(days=5)).strftime("%Y-%m-%d")
        date_to = now.strftime("%Y-%m-%d")
        
        history_data = {
            "symbol": symbol,
            "resolution": "5",
            "date_format": 1,
            "range_from": date_from,
            "range_to": date_to,
            "cont_flag": 1
        }
        
        print(f"Fetching history for {symbol}...")
        res = fyers.history(data=history_data)
        if res.get('s') != 'ok':
            print(f"Error fetching history: {res.get('message')}")
            return
            
        candles = res.get('candles', [])
        print(f"Fetched {len(candles)} candles.")
        
        formatted_data = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]} for c in candles]
        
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
        
        print("\n--- process_smc_strategy (used by Live Engine) ---")
        trade_log = process_smc_strategy(formatted_data, req)
        today_str = now.strftime("%Y-%m-%d")
        todays_signals = [t for t in trade_log if t.get('entry_time', '').startswith(today_str)]
        print(f"Found {len(todays_signals)} signals for today:")
        for t in todays_signals:
            print(f"  {t['entry_time']} | {t['type']} | {t['outcome']} | Pts: {t.get('points')}")
            
        from backtest_engine import BacktestTradingEngine
        print("\n--- BacktestTradingEngine (used by Backtest Tab) ---")
        engine = BacktestTradingEngine(req.dict())
        results = engine.run(formatted_data)
        bt_log = [t for t in results['trade_log'] if t.get('entry_time', '').startswith(today_str)]
        print(f"Found {len(bt_log)} signals for today:")
        for t in bt_log:
            print(f"  {t['entry_time']} | {t['type']} | {t['outcome']} | Pts: {t.get('points')}")
            
    except Exception as e:
        import traceback
        print(f"Error: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    verify()
