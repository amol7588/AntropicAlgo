# sector_momentum_scanner.py
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import fyers_config
from sector_mapping import SECTOR_MAPPING
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor
import email_utils

class SectorMomentumScanner:
    def __init__(self, resolution: str = "15"):
        self.resolution = str(resolution)
        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Any]:
        """Fetch real-time quotes for a list of symbols"""
        if not self.fyers:
            return {}
        
        try:
            chunk_size = 50
            all_quotes = {}
            for i in range(0, len(symbols), chunk_size):
                chunk = symbols[i:i+chunk_size]
                data = {"symbols": ",".join(chunk)}
                response = self.fyers.quotes(data=data)
                if response.get('code') == 200:
                    for item in response.get('d', []):
                        symbol = item.get('n')
                        all_quotes[symbol] = item.get('v', {})
            return all_quotes
        except Exception as e:
            print(f"Error fetching quotes: {e}")
            return {}

    def fetch_rsi_for_symbols(self, symbols: List[str]) -> Dict[str, float]:
        """Fetch RSI(14) on 15m timeframe for multiple symbols concurrently"""
        results = {}
        if not self.fyers or not symbols:
            return results

        from_date = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
        to_date = datetime.now().strftime("%Y-%m-%d")

        def get_rsi_task(symbol):
            try:
                history_params = {
                    "symbol": symbol,
                    "resolution": self.resolution,
                    "date_format": "1",
                    "range_from": from_date,
                    "range_to": to_date,
                    "cont_flag": "1"
                }
                response = self.fyers.history(data=history_params)
                if response.get('s') == 'ok':
                    candles = response.get('candles', [])
                    if len(candles) < 15:
                        return symbol, 0
                    
                    df = pd.DataFrame(candles, columns=['t','o','h','l','c','v'])
                    delta = df['c'].diff()
                    gain = delta.where(delta > 0, 0.0)
                    loss = -delta.where(delta < 0, 0.0)
                    avg_gain = gain.ewm(com=13, min_periods=14).mean()
                    avg_loss = loss.ewm(com=13, min_periods=14).mean()
                    rs = avg_gain / avg_loss.replace(0, np.nan)
                    rsi = 100 - (100 / (1 + rs))
                    return symbol, round(float(rsi.iloc[-1]), 2)
            except Exception as e:
                print(f"RSI Error for {symbol}: {e}")
            return symbol, 0

        # Run history fetching concurrently (up to 10 threads)
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(get_rsi_task, sym) for sym in symbols]
            for future in futures:
                sym, rsi_val = future.result()
                results[sym] = rsi_val
                
        return results

    def calculate_beta_for_symbols(self, symbols: List[str], lookback_days: int = 40) -> Dict[str, float]:
        """
        Calculate Beta for a list of symbols relative to Nifty 50 Index.
        Beta = Cov(Stock, Nifty) / Var(Nifty)
        """
        betas = {sym: 1.0 for sym in symbols} # Default 1.0
        if not self.fyers: return betas

        try:
            # 1. Fetch Nifty 50 History (Market Benchmark)
            to_date = datetime.now().strftime("%Y-%m-%d")
            from_date = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
            
            nifty_data = {
                "symbol": "NSE:NIFTY50-INDEX",
                "resolution": "D", # Beta usually calculated on daily bars
                "date_format": "1",
                "range_from": from_date,
                "range_to": to_date,
                "cont_flag": "1"
            }
            n_res = self.fyers.history(data=nifty_data)
            if n_res.get('s') != 'ok': return betas
            
            n_df = pd.DataFrame(n_res.get('candles', []), columns=['t','o','h','l','c','v'])
            n_returns = n_df['c'].pct_change().dropna()
            n_var = n_returns.var()

            # 2. Fetch Stock Histories and Calculate Beta
            def get_beta_task(symbol):
                try:
                    s_data = {
                        "symbol": symbol,
                        "resolution": "D",
                        "date_format": "1",
                        "range_from": from_date,
                        "range_to": to_date,
                        "cont_flag": "1"
                    }
                    s_res = self.fyers.history(data=s_data)
                    if s_res.get('s') == 'ok':
                        s_df = pd.DataFrame(s_res.get('candles', []), columns=['t','o','h','l','c','v'])
                        s_returns = s_df['c'].pct_change().dropna()
                        
                        # Align returns using timestamp if necessary, but D resolution usually aligns
                        # Simple covariance over common indices
                        common_len = min(len(s_returns), len(n_returns))
                        if common_len > 10:
                            cov = np.cov(s_returns.iloc[-common_len:], n_returns.iloc[-common_len:])[0, 1]
                            beta = cov / n_var
                            return symbol, round(float(beta), 2)
                except Exception:
                    pass
                return symbol, 1.0

            with ThreadPoolExecutor(max_workers=5) as executor:
                results = list(executor.map(get_beta_task, symbols))
                for sym, b_val in results:
                    betas[sym] = b_val
        except Exception as e:
            print(f"Global Beta calculation error: {e}")
            
        return betas

    def scan(self) -> Dict[str, Any]:
        """Perform a full sectoral momentum scan"""
        if not self.fyers:
            return {"success": False, "message": "Fyers not authenticated"}

        # 1. Fetch data for all sector indices
        index_symbols = [info["index"] for info in SECTOR_MAPPING.values()]
        index_quotes = self.fetch_quotes(index_symbols)
        
        sector_results = []
        for name, info in SECTOR_MAPPING.items():
            symbol = info["index"]
            quote = index_quotes.get(symbol, {})
            
            if not quote:
                continue
                
            ltp = quote.get('lp', 0)
            open_price = quote.get('op', 0)
            
            if open_price > 0:
                chg_from_open_pct = ((ltp - open_price) / open_price) * 100
            else:
                chg_from_open_pct = 0
                
            chg_from_prev_pct = quote.get('chp', 0)
            
            sector_results.append({
                "name": name,
                "symbol": symbol,
                "ltp": ltp,
                "open": open_price,
                "pct_change": round(chg_from_prev_pct, 2),
                "intraday_momentum": round(chg_from_open_pct, 2),
                "stocks": info["stocks"]
            })

        # 2. Rank Sectors
        ranked_sectors = sorted(sector_results, key=lambda x: x["intraday_momentum"], reverse=True)
        top_sectors = ranked_sectors[:2]
        bottom_sectors = ranked_sectors[-2:]
        
        # 3. Fetch quotes for candidate stocks (all stocks in top/bottom sectors)
        stock_symbols = []
        for s in top_sectors + bottom_sectors:
            stock_symbols.extend(s["stocks"])
        stock_quotes = self.fetch_quotes(list(set(stock_symbols)))
        
        # 4. Preliminary filtering for momentum candidates
        buy_candidates = []
        for sector in top_sectors:
            for symbol in sector["stocks"]:
                quote = stock_quotes.get(symbol, {})
                if not quote: continue
                ltp = quote.get('lp', 0)
                open_p = quote.get('op', 0)
                chg_pct = quote.get('chp', 0)
                if ltp > open_p and chg_pct > 0:
                    buy_candidates.append({
                        "symbol": symbol,
                        "sector": sector["name"],
                        "ltp": ltp,
                        "pct_change": chg_pct,
                        "vwap": quote.get('atp', 0), # ATP is daily VWAP
                        "momentum_score": round(chg_pct + sector["intraday_momentum"], 2),
                        "signal": "BUY"
                    })

        sell_candidates = []
        for sector in bottom_sectors:
            for symbol in sector["stocks"]:
                quote = stock_quotes.get(symbol, {})
                if not quote: continue
                ltp = quote.get('lp', 0)
                open_p = quote.get('op', 0)
                chg_pct = quote.get('chp', 0)
                if ltp < open_p and chg_pct < 0:
                    sell_candidates.append({
                        "symbol": symbol,
                        "sector": sector["name"],
                        "ltp": ltp,
                        "pct_change": chg_pct,
                        "vwap": quote.get('atp', 0),
                        "momentum_score": round(abs(chg_pct) + abs(sector["intraday_momentum"]), 2),
                        "signal": "SELL"
                    })

        # Sort and take top 5
        buy_suggestions = sorted(buy_candidates, key=lambda x: x["momentum_score"], reverse=True)[:5]
        sell_suggestions = sorted(sell_candidates, key=lambda x: x["momentum_score"], reverse=True)[:5]

        # 5. Enrich with RSI & BETA (Concurrent Fetching)
        final_symbols = [s["symbol"] for s in buy_suggestions + sell_suggestions]
        rsi_map = self.fetch_rsi_for_symbols(final_symbols)
        beta_map = self.calculate_beta_for_symbols(final_symbols)

        for s in buy_suggestions:
            s["rsi"] = rsi_map.get(s["symbol"], 0)
            s["beta"] = beta_map.get(s["symbol"], 1.0)
        for s in sell_suggestions:
            s["rsi"] = rsi_map.get(s["symbol"], 0)
            s["beta"] = beta_map.get(s["symbol"], 1.0)
            
        # 6. Send Alerts for top candidates (limit to 2 per scan to avoid clutter)
        for s in buy_suggestions[:1]:
            email_utils.send_scanner_alert_email(s, "SECTOR")
        for s in sell_suggestions[:1]:
            email_utils.send_scanner_alert_email(s, "SECTOR")

        return {
            "success": True,
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "sectors": ranked_sectors,
            "top_buys": buy_suggestions,
            "top_sells": sell_suggestions
        }
