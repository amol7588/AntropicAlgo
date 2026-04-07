
from fyers_apiv3 import fyersModel
import json
import os

def check_ltp():
    client_id = "5GXZ20FQ6G-200"
    with open('fyers_token.txt', 'r') as f:
        token = f.read().strip()
    
    fyers = fyersModel.FyersModel(client_id=client_id, token=token, is_async=False, log_path=os.getcwd())
    
    symbol = "NSE:NIFTY50-INDEX"
    res = fyers.quotes({"symbols": symbol})
    
    if 'd' in res and res['d']:
        ltp = res['d'][0]['v']['lp']
        print(f"SYMBOL: {symbol}")
        print(f"LTP: {ltp}")
    else:
        print("Failed to fetch quotes")
        print(json.dumps(res, indent=2))

if __name__ == "__main__":
    check_ltp()
