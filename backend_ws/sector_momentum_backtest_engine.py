# sector_momentum_backtest_engine.py
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import fyers_config
from sector_mapping import SECTOR_MAPPING
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor
import time as py_time
import traceback

class SectorMomentumBacktestEngine:
    def __init__(self, 
                 lookback_days: int = 30,
                 risk_per_trade: float = 1000.0,
                 rr_ratio: float = 2.0,
                 resolution: str = "15",
                 rsi_period: int = 14,
                 trailing_sl: bool = True):
        
        self.lookback_days = lookback_days
        self.risk_per_trade = risk_per_trade
        self.rr_ratio = rr_ratio
        self.resolution = str(resolution) # Ensure string
        self.rsi_period = int(rsi_period)
        self.trailing_sl = trailing_sl
        
        # Initialize Fyers
        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session
            
        self.history_cache = {} 
        self.all_stock_symbols = list(set([s for info in SECTOR_MAPPING.values() for s in info["stocks"]]))

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        """Fetch and cache history for a symbol with basic rate limit protection"""
        if not symbol or symbol in self.history_cache:
            return self.history_cache.get(symbol)

        try:
            to_date = datetime.now()
            from_date = to_date - timedelta(days=self.lookback_days + 35) # Buffer for indicator warmup
            
            data = {
                "symbol": symbol,
                "resolution": self.resolution,
                "date_format": "1",
                "range_from": from_date.strftime("%Y-%m-%d"),
                "range_to": to_date.strftime("%Y-%m-%d"),
                "cont_flag": "1"
            }
            
            response = self.fyers.history(data=data)
            
            # Trace for timeline symbols
            if symbol in ["NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX"]:
                print(f"DEBUG: Timeline Fetch for {symbol}: status={response.get('s')}, code={response.get('code')}, candles_len={len(response.get('candles', [])) if response.get('candles') else 0}")
                if response.get('s') != 'ok':
                    print(f"DEBUG: Error message: {response.get('message')}")
            
            # Catch common error codes
            if not response or response.get('s') != 'ok':
                # Retry once if it looks like a rate limit or transient error
                if response and (response.get('code') == -300 or 'Too many' in str(response.get('message', ''))):
                    py_time.sleep(1)
                    response = self.fyers.history(data=data)
                
            if response and response.get('s') == 'ok':
                candles = response.get('candles', [])
                if not candles:
                    return None

                df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['timestamp'], unit='s') + pd.Timedelta(hours=5, minutes=30)
                df['date'] = df['datetime'].dt.date
                
                # Vectorized Technicals
                df['tp'] = (df['high'] + df['low'] + df['close']) / 3
                df['tpv'] = df['tp'] * df['volume']
                
                # Cumulative VWAP
                df['cum_tpv'] = df.groupby('date')['tpv'].cumsum()
                df['cum_vol'] = df.groupby('date')['volume'].cumsum()
                df['vwap'] = (df['cum_tpv'] / df['cum_vol'].replace(0, np.nan)).fillna(0)
                
                # RSI calculation
                delta = df['close'].diff()
                gain = delta.where(delta > 0, 0.0)
                loss = -delta.where(delta < 0, 0.0)
                avg_gain = gain.ewm(com=self.rsi_period - 1, min_periods=self.rsi_period).mean()
                avg_loss = loss.ewm(com=self.rsi_period - 1, min_periods=self.rsi_period).mean()
                rs = (avg_gain / avg_loss.replace(0, np.nan)).fillna(0)
                df['rsi'] = (100 - (100 / (1 + rs))).fillna(0)
                
                # Intraday momentum (from daily open)
                daily_open_map = df.groupby('date')['open'].first().to_dict()
                df['day_open'] = df['date'].map(daily_open_map)
                df['momentum_pct'] = ((df['close'] - df['day_open']) / df['day_open'].replace(0, np.nan) * 100).fillna(0)
                
                self.history_cache[symbol] = df
                return df
        except Exception as e:
            print(f"!!! CRITICAL FAIL for {symbol}: {str(e)}")
            # Log the full traceback to stdout so the user can see it in logs
            traceback.print_exc()
        return None

    def run(self) -> Dict[str, Any]:
        """Main backtest loop with safer pre-fetching"""
        if not self.fyers:
            return {"success": False, "message": "Fyers API session not initialized. Please Re-login."}

        # 1. Concurrent Fetch with list() to force evaluation and catch exceptions
        index_symbols = [info["index"] for info in SECTOR_MAPPING.values()]
        all_to_fetch = list(set(index_symbols + ["NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX"] + self.all_stock_symbols))
        
        try:
            # Using list() forces all threads to complete and unrolls any errors
            with ThreadPoolExecutor(max_workers=5) as executor:
                list(executor.map(self.fetch_history, all_to_fetch))
        except Exception as e:
            return {"success": False, "message": f"Data fetching crash: {str(e)}"}

        # 2. Timeline setup
        nifty_df = self.history_cache.get("NSE:NIFTY50-INDEX")
        if nifty_df is None or nifty_df.empty:
            nifty_df = self.history_cache.get("NSE:NIFTYBANK-INDEX")
            
        if nifty_df is None or nifty_df.empty:
            return {"success": False, "message": "Timeline data unavailable (Nifty 50). Try refreshing login."}
            
        all_dates = sorted(nifty_df['date'].unique())
        test_dates = all_dates[-self.lookback_days:] if len(all_dates) >= self.lookback_days else all_dates
        
        trades = []
        
        for date in test_dates:
            # Filter bar data for this day
            day_indices = {}
            for name, info in SECTOR_MAPPING.items():
                idx_sym = info["index"]
                if idx_sym in self.history_cache:
                    df_idx = self.history_cache[idx_sym]
                    day_indices[name] = df_idx[df_idx['date'] == date]

            day_slots = nifty_df[nifty_df['date'] == date].sort_values('datetime')
            active_trade = None
            
            for _, slot in day_slots.iterrows():
                ts = slot['datetime']
                time_val = ts.hour * 60 + ts.minute
                
                # A. Handle Active Position
                if active_trade:
                    stock_df = self.history_cache.get(active_trade['symbol'])
                    if stock_df is not None:
                        cand_bar = stock_df[stock_df['datetime'] == ts]
                        if not cand_bar.empty:
                            cand = cand_bar.iloc[0]
                            exit_price = None
                            outcome = None
                            
                            if active_trade['type'] == 'bullish':
                                if cand['high'] >= active_trade['tp']:
                                    exit_price, outcome = active_trade['tp'], 'WIN'
                                elif cand['low'] <= active_trade['sl']:
                                    exit_price, outcome = active_trade['sl'], 'LOSS'
                            else:
                                if cand['low'] <= active_trade['tp']:
                                    exit_price, outcome = active_trade['tp'], 'WIN'
                                elif cand['high'] >= active_trade['sl']:
                                    exit_price, outcome = active_trade['sl'], 'LOSS'
                            
                            # Square off at 3:15 PM
                            if not outcome and time_val >= 915:
                                exit_price, outcome = cand['close'], 'EOD-EXIT'
                                
                            if outcome:
                                ep, xp = active_trade['entry_price'], exit_price
                                qty = active_trade['quantity']
                                gross = qty * (xp - ep) if active_trade['type'] == 'bullish' else qty * (ep - xp)
                                charges = qty * (ep + xp) * 0.0005
                                
                                finalized = {
                                    "symbol": active_trade['symbol'],
                                    "sector": active_trade.get('sector', ''),
                                    "type": active_trade['type'],
                                    "entry_time": active_trade['entry_time'],
                                    "entry_price": float(round(ep, 2)),
                                    "exit_time": ts.strftime("%Y-%m-%d %H:%M"),
                                    "exit_price": float(round(xp, 2)),
                                    "quantity": qty,
                                    "outcome": outcome,
                                    "pnl": float(round(gross - charges, 2)),
                                    "charges": float(round(charges, 2))
                                }
                                trades.append(finalized)
                                active_trade = None
                    continue

                # B. Entry Scanning (9:30 AM to 2:30 PM)
                if time_val < 570 or time_val > 870: continue
                
                # Check sectors
                sector_scores = []
                for name, i_df in day_indices.items():
                    bar = i_df[i_df['datetime'] == ts]
                    if not bar.empty:
                        sector_scores.append({"name": name, "momentum": bar.iloc[0]['momentum_pct']})
                
                if not sector_scores: continue
                ranked = sorted(sector_scores, key=lambda x: x["momentum"], reverse=True)
                
                # Look for alignment
                candidates = []
                target_sector_configs = []
                if ranked[0]['momentum'] > 0.3: target_sector_configs.append({"name": ranked[0]['name'], "dir": "bullish"})
                if ranked[-1]['momentum'] < -0.3: target_sector_configs.append({"name": ranked[-1]['name'], "dir": "bearish"})
                
                for cfg in target_sector_configs:
                    stock_list = SECTOR_MAPPING[cfg["name"]]["stocks"]
                    for sym in stock_list:
                        s_df = self.history_cache.get(sym)
                        if s_df is None: continue
                        s_bar_list = s_df[s_df['datetime'] == ts]
                        if s_bar_list.empty: continue
                        s_bar = s_bar_list.iloc[0]
                        
                        if cfg["dir"] == "bullish":
                            if s_bar['close'] > s_bar['day_open'] and s_bar['close'] > s_bar['vwap'] and s_bar['rsi'] > 50:
                                candidates.append({"symbol": sym, "sector": cfg["name"], "type": "bullish", "score": s_bar['momentum_pct'] + ranked[0]['momentum'], "bar": s_bar})
                        else:
                            if s_bar['close'] < s_bar['day_open'] and s_bar['close'] < s_bar['vwap'] and s_bar['rsi'] < 50:
                                candidates.append({"symbol": sym, "sector": cfg["name"], "type": "bearish", "score": abs(s_bar['momentum_pct']) + abs(ranked[-1]['momentum']), "bar": s_bar})
                
                if candidates:
                    best = sorted(candidates, key=lambda x: x["score"], reverse=True)[0]
                    ep = float(best['bar']['close'])
                    sl_dist = ep * 0.007
                    if sl_dist <= 0: continue
                    
                    active_trade = {
                        "symbol": best['symbol'],
                        "sector": best.get('sector', 'Unknown'),
                        "type": best['type'],
                        "entry_time": ts.strftime("%Y-%m-%d %H:%M"),
                        "entry_price": ep,
                        "sl": float(round(ep - sl_dist if best['type'] == 'bullish' else ep + sl_dist, 2)),
                        "tp": float(round(ep + (sl_dist * self.rr_ratio) if best['type'] == 'bullish' else ep - (sl_dist * self.rr_ratio), 2)),
                        "quantity": int(self.risk_per_trade / sl_dist),
                        "outcome": "OPEN"
                    }

        if trades:
            wins = sum(1 for t in trades if t['outcome'] == 'WIN')
            total_pnl = sum(t['pnl'] for t in trades)
            return {
                "success": True,
                "summary": {
                    "total_trades": len(trades),
                    "win_rate": round(wins/len(trades)*100, 2),
                    "net_pnl": round(total_pnl, 2),
                    "avg_pnl": round(total_pnl/len(trades), 2)
                },
                "trade_log": list(reversed(trades)) 
            }
        
        return {"success": False, "message": "Successfully simulated, but no trades matched the criteria."}
