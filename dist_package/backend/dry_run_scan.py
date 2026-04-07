
import requests
import json
from datetime import datetime, timedelta

def run_dry_scan():
    url = "http://localhost:8000/api/fyers/check-live-signal"
    
    # Mocking what the frontend sends
    now = datetime.now()
    yesterday = now - timedelta(days=3) # OB lookback
    
    payload = {
        "symbol": "NSE:NIFTY50-INDEX",
        "resolution": "5",
        "date_from": yesterday.strftime("%Y-%m-%d"),
        "date_to": now.strftime("%Y-%m-%d"),
        "quantity": 50,
        "delta": 0.60,
        "target": 20,
        "stop_loss": 40,
        "avg_trigger": 20,
        "avg_sl": 20,
        "option_price": 100,
        "metadata": {}, # No active position
        "enable_averaging": True,
        "start_time": "09:15",
        "end_time": "23:59",
        "strike_offset": 100,
        "session_start_ts": now.timestamp(),
        "signal_buffer_mins": 10,
        "halt_scanning_when_open": True
    }
    
    print(f"Testing live signal check at {datetime.now().strftime('%H:%M:%S')}...")
    print(f"Request: 5m Index scan for {payload['symbol']}")
    
    try:
        response = requests.post(url, json=payload)
        if response.status_code == 200:
            res_data = response.json()
            if res_data.get('success'):
                if res_data.get('has_signal'):
                    sig = res_data.get('signal')
                    print(f"✅ SIGNAL FOUND: {sig.get('type')} at {sig.get('entry_time')}")
                    print(f"   Outcome: {sig.get('outcome')}, Points: {sig.get('points')}")
                else:
                    print(f"ℹ️ {res_data.get('debug') or 'No signal found'}")
                    print(f"   Today's Signal Count: {res_data.get('all_today', 0)}")
            else:
                print(f"❌ Error from server: {res_data.get('message')}")
        else:
            print(f"❌ HTTP Error {response.status_code}: {response.text}")
    except Exception as e:
        print(f"❌ Connection Failed: {str(e)}")

if __name__ == "__main__":
    run_dry_scan()
