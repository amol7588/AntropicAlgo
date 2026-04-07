# smc_scanner.py
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import fyers_config
from nifty100_stocks import NIFTY100_SYMBOLS
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor
import email_utils

class SMCScanner:
    def __init__(self, resolution: str = "15"):
        self.resolution = str(resolution)
        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        if not self.fyers:
            return None
        
        # Fetch last 5-10 days depending on resolution
        to_date = datetime.now()
        days_back = 10 if self.resolution in ['15', '30', '60'] else 5
        from_date = to_date - timedelta(days=days_back)
        
        data = {
            "symbol": symbol,
            "resolution": self.resolution,
            "date_format": "1",
            "range_from": from_date.strftime("%Y-%m-%d"),
            "range_to": to_date.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        }
        
        try:
            response = self.fyers.history(data=data)
            if response.get('s') == 'ok':
                df = pd.DataFrame(response.get('candles', []),
                                  columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['timestamp'], unit='s') + pd.Timedelta(hours=5, minutes=30)
                return df
        except Exception:
            pass
        return None

    def detect_smc_patterns(self, df: pd.DataFrame) -> List[Dict[str, Any]]:
        if df is None or len(df) < 50:
            return []
            
        signals = []
        last_idx = len(df) - 1
        curr = df.iloc[-1]
        
        # 1. Detect FVGs (Fair Value Gaps) in the last 5 candles
        for i in range(last_idx - 5, last_idx):
            if i < 2: continue
            c1, c2, c3 = df.iloc[i-2], df.iloc[i-1], df.iloc[i]
            
            # Bullish FVG (Gap up: c1 High < c3 Low)
            if c1['high'] < c3['low']:
                signals.append({
                    "pattern": "BULLISH FVG",
                    "price_range": f"{round(c1['high'], 2)} - {round(c3['low'], 2)}",
                    "time": c2['datetime'].strftime("%H:%M:%S"),
                    "strength": "High" if (c3['low'] - c1['high']) > (c2['high']-c2['low']) * 0.5 else "Medium"
                })
            # Bearish FVG (Gap down: c1 Low > c3 High)
            elif c1['low'] > c3['high']:
                signals.append({
                    "pattern": "BEARISH FVG",
                    "price_range": f"{round(c3['high'], 2)} - {round(c1['low'], 2)}",
                    "time": c2['datetime'].strftime("%H:%M:%S"),
                    "strength": "High" if (c1['low'] - c3['high']) > (c2['high']-c2['low']) * 0.5 else "Medium"
                })

        # 2. Detect BOS (Break of Structure) - simplified
        # Look for break of recent swing high/low
        recent_segment = df.iloc[-20:-1]
        swing_hi = recent_segment['high'].max()
        swing_lo = recent_segment['low'].min()
        
        if curr['close'] > swing_hi:
            signals.append({
                "pattern": "BOS (BULLISH)",
                "price_range": f"Above {round(swing_hi, 2)}",
                "time": curr['datetime'].strftime("%H:%M:%S"),
                "strength": "High"
            })
        elif curr['close'] < swing_lo:
            signals.append({
                "pattern": "BOS (BEARISH)",
                "price_range": f"Below {round(swing_lo, 2)}",
                "time": curr['datetime'].strftime("%H:%M:%S"),
                "strength": "High"
            })

        return signals

    def scan_symbol(self, symbol: str) -> List[Dict[str, Any]]:
        df = self.fetch_history(symbol)
        if df is not None:
            patterns = self.detect_smc_patterns(df)
            for p in patterns:
                p['symbol'] = symbol
                p['ltp'] = round(float(df.iloc[-1]['close']), 2)
            return patterns
        return []

    def scan_all(self) -> Dict[str, Any]:
        all_signals = []
        
        # Use ThreadPool to scan Nifty 100 concurrently
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(self.scan_symbol, sym) for sym in NIFTY100_SYMBOLS]
            for future in futures:
                try:
                    signals = future.result()
                    if signals:
                        all_signals.extend(signals)
                except Exception:
                    continue

        # Sort by time then strength
        all_signals.sort(key=lambda x: x['time'], reverse=True)
        
        return {
            "success": True,
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "resolution": self.resolution,
            "signals": all_signals[:50] # Top 50 signals
        }
