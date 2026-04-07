
import sys
import os
import time
from datetime import datetime, timedelta

# Add current directory to path
sys.path.append(os.getcwd())

import fyers_config
import main
from main import SmcBacktestRequest

def process_smc_strategy_debug(data, request):
    print(f"DEBUG: Processing SMC Strategy. Data length: {len(data)}")
    # 0. Time setup
    def parse_time(ts):
        try:
            h, m = map(int, ts.split(':'))
            return h * 60 + m
        except: return 570 # 9:30
    m_open = parse_time(request.start_time)
    m_close = parse_time(request.end_time)

    # 1. Identify Order Blocks
    order_blocks = []
    for i in range(1, len(data) - 4):
        c = data[i]
        is_strong, ob_type = False, ""
        for j in range(1, 4):
            next_c = data[i+j]
            body = abs(next_c['close'] - next_c['open'])
            prev_range = abs(data[i+j-1]['high'] - data[i+j-1]['low'])
            if next_c['close'] > next_c['open'] and body > prev_range * 1.2:
                is_strong, ob_type = True, 'bullish'
                break
            if next_c['close'] < next_c['open'] and body > prev_range * 1.2:
                is_strong, ob_type = True, 'bearish'
                break
        if is_strong:
            # print(f"DEBUG: Found OB at {datetime.fromtimestamp(c['time'])} - {ob_type}")
            order_blocks.append({"time": c['time'], "high": c['high'], "low": c['low'], "type": ob_type})

    print(f"DEBUG: Total Order Blocks: {len(order_blocks)}")
    
    # 2. Simulation
    trade_log = []
    i = 20
    halt_when_open = getattr(request, 'halt_scanning_when_open', True)

    while i < len(data):
        current = data[i]
        dt = datetime.fromtimestamp(current['time'])
        time_min = dt.hour * 60 + dt.minute
        
        if time_min < m_open or time_min > m_close:
            i += 1
            continue

        trade_triggered = False
        for ob in order_blocks:
            if ob['time'] >= current['time'] or (current['time'] - ob['time']) > 50 * (int(request.resolution) * 60): continue
            
            outcome, end_idx, profit_pts = None, i, 0
            if ob['type'] == 'bullish':
                if current['low'] <= ob['high'] and current['high'] >= ob['low']:
                    # Triggered!
                    print(f"DEBUG: Bullish Signal at {dt} (Price: {current['close']})")
                    entry1, sl1, target1, avg_entry = current['close'], current['close'] - request.stop_loss, current['close'] + request.target, current['close'] - request.avg_trigger
                    # ... rest of simulation ...
                    trade_triggered = True
                    # Let's just mock the rest for now to see if it even triggers
                    outcome = "WIN"
                    end_idx = i + 2
                    break
            elif ob['type'] == 'bearish':
                if current['high'] >= ob['low'] and current['low'] <= ob['high']:
                    print(f"DEBUG: Bearish Signal at {dt} (Price: {current['close']})")
                    trade_triggered = True
                    outcome = "WIN"
                    end_idx = i + 2
                    break
        
        if trade_triggered and halt_when_open:
            i = end_idx + 1
        else:
            i += 1
    
    return []

# Replace the function in main for this script instance
main.process_smc_strategy = process_smc_strategy_debug

def verify():
    fyers = fyers_config.get_fyers_session()
    symbol = "NSE:NIFTY50-INDEX"
    now = datetime.now()
    date_from = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    date_to = now.strftime("%Y-%m-%d")
    res = fyers.history(data={"symbol": symbol, "resolution": "5", "date_format": 1, "range_from": date_from, "range_to": date_to, "cont_flag": 1})
    candles = res.get('candles', [])
    formatted_data = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]} for c in candles]
    req = SmcBacktestRequest(symbol=symbol, resolution="5", date_from=date_from, date_to=date_to, quantity=50, delta=0.6, target=20, stop_loss=40, avg_trigger=20, avg_sl=20, enable_averaging=True, start_time="09:15", end_time="15:30", halt_scanning_when_open=True)
    main.process_smc_strategy(formatted_data, req)

if __name__ == "__main__":
    verify()
