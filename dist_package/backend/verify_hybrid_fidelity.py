
import sys
import os
import time
from datetime import datetime, timedelta
import pandas as pd

# Add current directory to path for imports
sys.path.append(os.getcwd())

import fyers_config
from main import process_smc_strategy, SmcBacktestRequest

def aggregate_to_5m(df_1m):
    """Aggregates 1m OHLC data into 5m buckets."""
    df_1m['dt'] = pd.to_datetime(df_1m['time'], unit='s')
    df_1m.set_index('dt', inplace=True)
    
    # Standard 5-minute floor resample
    resampled = df_1m.resample('5min').agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'time': 'first'
    }).dropna()
    
    return resampled.reset_index(drop=True)

def verify_hybrid_logic(symbol="NSE:NIFTY50-INDEX"):
    fyers = fyers_config.get_fyers_session()
    if not fyers:
        print("❌ Fyers not logged in.")
        return

    print(f"SEARCH Fetching 1-minute historical data for {symbol}...")
    now = datetime.now()
    # Test for the last 2 trading days to find some action
    date_to = now.strftime("%Y-%m-%d")
    date_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    
    # 1. Fetch 1m data
    data_1m = {
        "symbol": symbol,
        "resolution": "1",
        "date_format": 1,
        "range_from": date_from,
        "range_to": date_to,
        "cont_flag": 1
    }
    
    res = fyers.history(data=data_1m)
    if res.get('s') != 'ok':
        print(f"❌ Error fetching 1m history: {res.get('message')}")
        return
        
    candles_1m = res.get('candles', [])
    if not candles_1m:
        print("❌ No 1m data found.")
        return
        
    df_all_1m = pd.DataFrame(candles_1m, columns=['time', 'open', 'high', 'low', 'close', 'v'])
    # Convert 'time' to integer if it's string (date_format 1)
    if isinstance(df_all_1m['time'].iloc[0], str):
        df_all_1m['time'] = df_all_1m['time'].apply(lambda x: int(datetime.strptime(x, "%Y-%m-%d %H:%M:%S").timestamp()))

    print(f"✅ Fetched {len(df_all_1m)} 1-minute bars.")

    # Simulation State
    active_trade = None # Metadata simulation
    results_log = []
    
    # Group bars into 5-minute chunks for processing
    # We iterate by 1m bars to simulate "real-time" arrival
    
    # Setup base strategy params
    req_params = SmcBacktestRequest(
        symbol=symbol,
        resolution="5",
        date_from=date_from,
        date_to=date_to,
        quantity=50,
        delta=0.60,
        target=25,      # 25 pts target
        stop_loss=40,   # 40 pts SL
        avg_trigger=20, # Average at 20 pts down
        avg_sl=20,      # SL 20 pts from avg
        start_time="09:15",
        end_time="15:30",
        metadata={}
    )

    # Main Loop (Minute by Minute)
    # We maintain a buffer of "Available CLOSED 5m candles"
    closed_5m_candles = []
    
    # Start from index 100 to have some history for OB detection
    for i in range(100, len(df_all_1m)):
        current_1m = df_all_1m.iloc[i]
        curr_time = datetime.fromtimestamp(current_1m['time'])
        
        # Check if a 5m bar JUST closed (at 00, 05, 10, etc.)
        if curr_time.minute % 5 == 0 and curr_time.second == 0:
            # The PREVIOUS 5 minutes of 1m bars form a closed 5m bar
            prev_5m_bars = df_all_1m.iloc[i-5:i]
            new_5m = {
                "time":  int(prev_5m_bars.iloc[0]['time']),
                "open":  float(prev_5m_bars.iloc[0]['open']),
                "high":  float(prev_5m_bars['high'].max()),
                "low":   float(prev_5m_bars['low'].min()),
                "close": float(prev_5m_bars.iloc[-1]['close'])
            }
            closed_5m_candles.append(new_5m)
        
        # --- HYBRID LOGIC SIMULATION ---
        
        # Prepare strategy data
        strategy_data = closed_5m_candles.copy()
        
        if active_trade:
            # We HAVE a position: Inject CURRENT 1m bar as a "synthetic" 5m bar (Active Mode)
            # This bar represents the "forming" 5m candle using data seen so far in this 5m window
            # For simplicity in this test, we just use the current 1m bar as the "forming" tip.
            last_5m_time = closed_5m_candles[-1]['time'] if closed_5m_candles else 0
            forming_start = (int(current_1m['time']) // 300) * 300
            
            # Find all 1m bars in the current 5m window so far
            window_bars = df_all_1m[(df_all_1m['time'] >= forming_start) & (df_all_1m['time'] <= current_1m['time'])]
            
            synthetic = {
                "time":  forming_start,
                "open":  float(window_bars.iloc[0]['open']),
                "high":  float(window_bars['high'].max()),
                "low":   float(window_bars['low'].min()),
                "close": float(current_1m['close'])
            }
            strategy_data.append(synthetic)
            req_params.metadata = {active_trade['entry_time']: active_trade}
        else:
            # No position: Only see CLOSED bars (Patient Mode)
            req_params.metadata = {}

        # Run Strategy
        if len(strategy_data) < 25: continue
        trade_log = process_smc_strategy(strategy_data, req_params)
        
        # Process Results
        today_str = curr_time.strftime("%Y-%m-%d")
        todays = [t for t in trade_log if t.get('entry_time', '').startswith(today_str)]
        
        if not active_trade:
            # Look for NEW entry
            active_signals = [t for t in todays if t.get('outcome') == 'ACTIVE']
            if active_signals:
                sig = active_signals[-1]
                active_trade = {
                    "entry_time": sig['entry_time'],
                    "spot_entry": sig['entry'],
                    "target": sig['target'],
                    "sl": sig['sl'],
                    "type": sig['type']
                }
                print(f"🚀 [SIM ENTRY] {sig['type']} at {sig['entry_time']} | Price: {sig['entry']}")
        else:
            # Manage existing trade
            # Find our trade in the log
            our_trade = next((t for t in todays if t.get('entry_time') == active_trade['entry_time']), None)
            
            if our_trade:
                outcome = our_trade.get('outcome')
                if outcome == 'ACTIVE_AVG' and not active_trade.get('has_averaged'):
                    active_trade['has_averaged'] = True
                    # Update metadata with averaged SL/Target
                    active_trade['sl'] = our_trade.get('sl')
                    active_trade['target'] = our_trade.get('target')
                    active_trade['spot_avg_entry'] = our_trade.get('option_avg_entry') or our_trade.get('avg_price')
                    print(f"AVG Triggered at {curr_time.strftime('%H:%M:%S')}! Price: {current_1m['close']} (Low: {current_1m['low']})")
                    print(f"   New SL: {active_trade['sl']}, New Target: {active_trade['target']}")
                
                elif outcome in ['WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG']:
                    print(f"EXIT {outcome} at {curr_time.strftime('%H:%M:%S')}! Price: {current_1m['close']} (Pts: {our_trade.get('points')})")
                    results_log.append(our_trade)
                    active_trade = None # Position closed

    # Final Summary
    print("\n--- Simulation Summary ---")
    print(f"Total Trades Simulated: {len(results_log)}")
    for t in results_log:
        print(f"- {t['entry_time']} | {t['type']} | {t['outcome']} | Pts: {t.get('points')}")

if __name__ == "__main__":
    verify_hybrid_logic()
