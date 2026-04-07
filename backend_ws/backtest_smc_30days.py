import os
import json
import time
from datetime import datetime, timedelta
from fyers_apiv3 import fyersModel

import fyers_config

# Load token from config or use default
TOKEN_FILE = fyers_config.TOKEN_FILE
CLIENT_ID = fyers_config.FYERS_CLIENT_ID

with open(TOKEN_FILE, "r") as f:
    token = f.read().strip()

fyers = fyersModel.FyersModel(
    client_id=CLIENT_ID,
    token=token,
    log_path="logs"
)

def fetch_history(symbol, days=30):
    to_date = datetime.now()
    from_date = to_date - timedelta(days=days)
    str_from = from_date.strftime("%Y-%m-%d")
    str_to = to_date.strftime("%Y-%m-%d")
    
    data = {
        "symbol": symbol,
        "resolution": "5",
        "date_format": "1",
        "range_from": str_from,
        "range_to": str_to,
        "cont_flag": "1"
    }
    
    print(f"Requesting data from {str_from} to {str_to}...")
    response = fyers.history(data=data)
    if response.get('s') != 'ok':
        print("Date strings failed, trying unix timestamps...")
        data["date_format"] = "0"
        data["range_from"] = str(int(from_date.timestamp()))
        data["range_to"] = str(int(to_date.timestamp()))
        response = fyers.history(data=data)
        if response.get('s') != 'ok':
            raise Exception(f"Fyers Error: {response.get('message')}")
    
    candles = []
    for c in response.get('candles', []):
        candles.append({"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4], "volume": c[5]})
    return candles

def run_backtest(data):
    # Detect Order Blocks
    order_blocks = []
    for i in range(1, len(data) - 4):
        c = data[i]
        is_strong = False
        for j in range(1, 4):
            next_c = data[i+j]
            body = abs(next_c['close'] - next_c['open'])
            prev_range = abs(data[i+j-1]['high'] - data[i+j-1]['low'])
            if next_c['close'] > next_c['open'] and body > prev_range * 1.2:
                is_strong = True
                ob_type = 'bullish'
                break
            if next_c['close'] < next_c['open'] and body > prev_range * 1.2:
                is_strong = True
                ob_type = 'bearish'
                break
        if is_strong:
            order_blocks.append({"time": c['time'], "high": c['high'], "low": c['low'], "type": ob_type})

    # Detect FVGs
    fvgs = []
    for i in range(2, len(data)):
        c1, c2, c3 = data[i-2], data[i-1], data[i]
        if c3['low'] > c1['high']: fvgs.append({"time": c2['time'], "top": c3['low'], "bottom": c1['high'], "type": "bullish"})
        elif c3['high'] < c1['low']: fvgs.append({"time": c2['time'], "top": c1['low'], "bottom": c3['high'], "type": "bearish"})

    print(f"Detected {len(order_blocks)} Order Blocks.")
    print(f"Detected {len(fvgs)} Fair Value Gaps.")

    total_trades, wins, losses, total_points = 0, 0, 0, 0
    i = 20
    print("Starting simulation...")
    while i < len(data) - 2:
        current, next_c = data[i], data[i+1]
        dt = datetime.fromtimestamp(current['time'])
        hour, minute = dt.hour, dt.minute
        time_min = hour * 60 + minute
        
        if time_min < 570 or time_min > 870: # 9:30 to 14:30
            i += 1
            continue

        trade_triggered = False
        for ob in order_blocks:
            if ob['time'] >= current['time'] or (current['time'] - ob['time']) > 50 * 300: continue
            
            outcome, end_idx = None, i
            if ob['type'] == 'bullish':
                if current['low'] <= ob['high'] and current['high'] >= ob['low'] and (current['close'] > current['open'] or next_c['close'] > next_c['open']):
                    entry1, sl1, target1, avg_entry = current['close'], current['close'] - 40, current['close'] + 20, current['close'] - 20
                    has_averaged = False
                    for k in range(i+1, len(data)):
                        f = data[k]
                        if not has_averaged:
                            if f['high'] >= target1: outcome, total_points, end_idx = "WIN", total_points + 20, k; break
                            if f['low'] <= sl1: outcome, total_points, end_idx = "LOSS", total_points - 40, k; break
                            if f['low'] <= avg_entry: has_averaged, c_sl, c_target = True, avg_entry - 20, entry1
                        else:
                            if f['high'] >= c_target: outcome, total_points, end_idx = "WIN_AVG", total_points + 20, k; break
                            if f['low'] <= c_sl: outcome, total_points, end_idx = "LOSS_AVG", total_points - 40, k; break
            elif ob['type'] == 'bearish':
                if current['high'] >= ob['low'] and current['low'] <= ob['high'] and (current['close'] < current['open'] or next_c['close'] < next_c['open']):
                    entry1, sl1, target1, avg_entry = current['close'], current['close'] + 40, current['close'] - 20, current['close'] + 20
                    has_averaged = False
                    for k in range(i+1, len(data)):
                        f = data[k]
                        if not has_averaged:
                            if f['low'] <= target1: outcome, total_points, end_idx = "WIN", total_points + 20, k; break
                            if f['high'] >= sl1: outcome, total_points, end_idx = "LOSS", total_points - 40, k; break
                            if f['high'] >= avg_entry: has_averaged, c_sl, c_target = True, avg_entry + 20, entry1
                        else:
                            if f['low'] <= c_target: outcome, total_points, end_idx = "WIN_AVG", total_points + 20, k; break
                            if f['high'] >= c_sl: outcome, total_points, end_idx = "LOSS_AVG", total_points - 40, k; break
            
            if outcome:
                total_trades += 1
                if "WIN" in outcome: wins += 1
                else: losses += 1
                i, trade_triggered = end_idx + 1, True
                break
        
        if not trade_triggered: i += 1
                        
    return {"total_trades": total_trades, "wins": wins, "losses": losses, "win_rate": (wins / total_trades * 100) if total_trades > 0 else 0, "total_points": total_points}

try:
    nifty_data = fetch_history("NSE:NIFTY50-INDEX", days=30)
    results = run_backtest(nifty_data)
    print(f"\n--- SMC BACKTEST RESULTS (Last 30 Days) ---\nTotal Trades: {results['total_trades']}\nWins: {results['wins']}\nLosses: {results['losses']}\nWin Rate: {results['win_rate']:.2f}%\nTotal Points: {results['total_points']}\nAvg P/L: {(results['total_points']/results['total_trades'] if results['total_trades']>0 else 0):.2f} pts")
    print(f"\n--- FINANCIAL IMPACT (650 Qty, 0.60 Delta) ---\nEstimated Cash P/L: ₹{results['total_points'] * 0.60 * 650:,.2f}")
except Exception as e:
    print(f"Error: {e}")
