import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
import fyers_config
import email_utils
from nifty50_stocks import NIFTY50_SYMBOLS

class VolumeSpikeScanner:
    def __init__(self, resolution: str = "1", lookback: int = 100):
        self.resolution = resolution
        self.lookback = lookback
        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

    def fetch_data(self, symbol: str) -> Optional[pd.DataFrame]:
        if not self.fyers:
            return None
        
        to_date = datetime.now()
        # Fetch enough data for lookback + RSI/VWAP buffer
        # For 1-min, 3 days is plenty.
        from_date = to_date - timedelta(days=3)
        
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
                # Convert to IST
                df['datetime'] = pd.to_datetime(df['timestamp'], unit='s') + pd.Timedelta(hours=5, minutes=30)
                return df
        except Exception:
            pass
        return None

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty: return df
        
        # VWAP (Intraday cumulative)
        df['date'] = df['datetime'].dt.date
        df['tp'] = (df['high'] + df['low'] + df['close']) / 3
        df['tpv'] = df['tp'] * df['volume']
        
        # Compute VWAP per day efficiently
        df['vwap'] = df.groupby('date').apply(
            lambda x: x['tpv'].cumsum() / x['volume'].cumsum()
        ).reset_index(level=0, drop=True)
        
        # RSI 14
        delta = df['close'].diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        avg_gain = gain.ewm(com=14 - 1, min_periods=14).mean()
        avg_loss = loss.ewm(com=14 - 1, min_periods=14).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        df['rsi14'] = 100 - (100 / (1 + rs))
        
        return df

    def scan_all(self) -> List[Dict[str, Any]]:
        results = []
        for symbol in NIFTY50_SYMBOLS:
            try:
                df = self.fetch_data(symbol)
                if df is None or len(df) < self.lookback + 1:
                    continue
                
                df = self.calculate_indicators(df)
                if df.empty: continue
                
                last_candle = df.iloc[-1]
                # Look back N candles excluding the current one
                prev_candles = df.iloc[-(self.lookback + 1):-1]
                
                max_prev_volume = prev_candles['volume'].max()
                current_volume = last_candle['volume']
                
                if current_volume > max_prev_volume:
                    close_price = float(last_candle['close'])
                    vwap = float(last_candle['vwap'])
                    rsi = float(last_candle['rsi14'])
                    
                    results.append({
                        "symbol": symbol,
                        "time": last_candle['datetime'].strftime("%H:%M:%S"),
                        "price": round(close_price, 2),
                        "volume": int(current_volume),
                        "max_volume_100": int(max_prev_volume),
                        "vwap": round(vwap, 2),
                        "rsi": round(rsi, 2) if not np.isnan(rsi) else None,
                        "vwap_signal": "ABOVE" if close_price > vwap else "BELOW",
                        "rsi_signal": "OVERBOUGHT" if rsi > 70 else ("OVERSOLD" if rsi < 30 else "NEUTRAL"),
                        "volume_multiple": round(current_volume / max_prev_volume, 2)
                    })
            except Exception as e:
                print(f"Error scanning {symbol}: {e}")
    def calculate_beta_for_symbols(self, symbols: List[str], lookback_days: int = 40) -> Dict[str, float]:
        """
        Calculate Beta for a list of symbols relative to Nifty 50 Index.
        """
        betas = {sym: 1.0 for sym in symbols}
        if not self.fyers: return betas
        try:
            to_date = datetime.now().strftime("%Y-%m-%d")
            from_date = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
            n_res = self.fyers.history(data={"symbol": "NSE:NIFTY50-INDEX", "resolution": "D", "date_format": "1", "range_from": from_date, "range_to": to_date, "cont_flag": "1"})
            if n_res.get('s') == 'ok':
                n_df = pd.DataFrame(n_res.get('candles', []), columns=['t','o','h','l','c','v'])
                n_returns = n_df['c'].pct_change().dropna()
                n_var = n_returns.var()
                for sym in symbols:
                    try:
                        s_res = self.fyers.history(data={"symbol": sym, "resolution": "D", "date_format": "1", "range_from": from_date, "range_to": to_date, "cont_flag": "1"})
                        if s_res.get('s') == 'ok':
                            s_df = pd.DataFrame(s_res.get('candles', []), columns=['t','o','h','l','c','v'])
                            s_returns = s_df['c'].pct_change().dropna()
                            common_len = min(len(s_returns), len(n_returns))
                            if common_len > 10:
                                cov = np.cov(s_returns.iloc[-common_len:], n_returns.iloc[-common_len:])[0, 1]
                                betas[sym] = round(float(cov / n_var), 2)
                    except Exception: pass
        except Exception: pass
        return betas

    def scan_all(self) -> List[Dict[str, Any]]:
        results = []
        for symbol in NIFTY50_SYMBOLS:
            try:
                df = self.fetch_data(symbol)
                if df is None or len(df) < self.lookback + 1:
                    continue
                
                df = self.calculate_indicators(df)
                if df.empty: continue
                
                last_candle = df.iloc[-1]
                # Look back N candles excluding the current one
                prev_candles = df.iloc[-(self.lookback + 1):-1]
                
                max_prev_volume = prev_candles['volume'].max()
                current_volume = last_candle['volume']
                
                if current_volume > max_prev_volume:
                    close_price = float(last_candle['close'])
                    vwap = float(last_candle['vwap'])
                    rsi = float(last_candle['rsi14'])
                    
                    results.append({
                        "symbol": symbol,
                        "time": last_candle['datetime'].strftime("%H:%M:%S"),
                        "price": round(close_price, 2),
                        "volume": int(current_volume),
                        "max_volume_100": int(max_prev_volume),
                        "vwap": round(vwap, 2),
                        "rsi": round(rsi, 2) if not np.isnan(rsi) else None,
                        "vwap_signal": "ABOVE" if close_price > vwap else "BELOW",
                        "rsi_signal": "OVERBOUGHT" if rsi > 70 else ("OVERSOLD" if rsi < 30 else "NEUTRAL"),
                        "volume_multiple": round(current_volume / max_prev_volume, 2)
                    })
            except Exception as e:
                print(f"Error scanning {symbol}: {e}")
        
        # 4. Add BETA for the top spike candidates
        spike_symbols = [s["symbol"] for s in results]
        if spike_symbols:
            beta_map = self.calculate_beta_for_symbols(spike_symbols)
            for s in results:
                s["beta"] = beta_map.get(s["symbol"], 1.0)

        # 5. Filter and Send Alert for the top spike only
        sorted_results = sorted(results, key=lambda x: x['volume_multiple'], reverse=True)
        if sorted_results:
            email_utils.send_scanner_alert_email(sorted_results[0], "VOLUME")
            
        return sorted_results
