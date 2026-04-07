import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
import fyers_config
from nifty50_stocks import NIFTY50_SYMBOLS

class VolumeSpikeBacktestEngine:
    """
    Backtest engine for Volume Spike strategy:
    - Entry: Volume > Max(last N candles)
    - Filters: VWAP orientation, RSI thresholds
    - Exits: TP/SL based on RR, or EOD exit.
    """
    def __init__(self, 
                 lookback_candles: int = 100,
                 risk_per_trade: float = 1000.0, 
                 rr_ratio: float = 2.0, 
                 resolution: str = "1", 
                 lookback_days: int = 30,
                 vwap_filter: bool = True,
                 rsi_filter: bool = False,
                 rsi_buy_above: float = 50.0,
                 rsi_sell_below: float = 50.0
                 ):
         self.lookback_candles = lookback_candles
         self.risk_per_trade = risk_per_trade
         self.rr_ratio = rr_ratio
         self.resolution = resolution
         self.lookback_days = lookback_days
         self.vwap_filter = vwap_filter
         self.rsi_filter = rsi_filter
         self.rsi_buy_above = rsi_buy_above
         self.rsi_sell_below = rsi_sell_below
         
         try:
             self.fyers = fyers_config.get_fyers_session()
         except Exception:
             fyers_config.load_persisted_session()
             self.fyers = fyers_config.fyers_session
             
         self.results_summary = []
         self.all_trades = []
         self._history_cache = {}

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        if not self.fyers:
            return None
            
        if symbol in self._history_cache:
            return self._history_cache[symbol]

        to_date = datetime.now()
        from_date = to_date - timedelta(days=self.lookback_days + 5)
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
                df['date'] = df['datetime'].dt.date
                self._history_cache[symbol] = df
                return df
        except Exception as e:
            print(f"Exception fetching {symbol}: {e}")
        return None

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        # VWAP
        df['tp'] = (df['high'] + df['low'] + df['close']) / 3
        df['tpv'] = df['tp'] * df['volume']
        df['cum_tpv'] = df.groupby('date')['tpv'].cumsum()
        df['cum_vol'] = df.groupby('date')['volume'].cumsum()
        df['vwap'] = (df['cum_tpv'] / df['cum_vol'].replace(0, np.nan)).fillna(0)
        
        # RSI 14
        delta = df['close'].diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        avg_gain = gain.ewm(com=14 - 1, min_periods=14).mean()
        avg_loss = loss.ewm(com=14 - 1, min_periods=14).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        df['rsi'] = 100 - (100 / (1 + rs))
        
        # Volume Spike (Max of last N)
        df['max_vol_prev'] = df['volume'].shift(1).rolling(window=self.lookback_candles).max()
        
        return df

    def run_backtest(self, symbol: str):
        df = self.fetch_history(symbol)
        if df is None or len(df) < self.lookback_candles + 20:
            return

        df = self.calculate_indicators(df)
        trades = []
        
        for date, day_data in df.groupby('date'):
            day_data = day_data.reset_index(drop=True)
            active_trade = None
            
            for i, row in day_data.iterrows():
                dt = row['datetime']
                time_val = dt.hour * 60 + dt.minute
                
                if active_trade:
                    # Manage Trade
                    direction = active_trade['type']
                    exit_price = None
                    outcome = None
                    
                    if direction == 'bullish':
                        if row['high'] >= active_trade['tp']:
                            exit_price = active_trade['tp']
                            outcome = 'WIN'
                        elif row['low'] <= active_trade['sl']:
                            exit_price = active_trade['sl']
                            outcome = 'LOSS'
                    else:
                        if row['low'] <= active_trade['tp']:
                            exit_price = active_trade['tp']
                            outcome = 'WIN'
                        elif row['high'] >= active_trade['sl']:
                            exit_price = active_trade['sl']
                            outcome = 'LOSS'
                            
                    # Time exit (3:15 PM)
                    if not outcome and time_val >= 915:
                        exit_price = row['close']
                        outcome = 'EOD-EXIT'
                        
                    if outcome:
                        active_trade.update(
                            exit_price=exit_price,
                            exit_time=dt,
                            outcome=outcome,
                            pnl=(exit_price - active_trade['entry_price']) * active_trade['quantity'] if direction == 'bullish' else \
                                (active_trade['entry_price'] - exit_price) * active_trade['quantity']
                        )
                        trades.append(active_trade)
                        active_trade = None
                    continue

                # Scan for Entry
                if time_val >= 900: continue # No new entries after 3:00 PM
                
                # Volume Spike Check
                if row['volume'] > row['max_vol_prev']:
                    # Potential Signal
                    direction = 'bullish' if row['close'] > row['open'] else 'bearish'
                    
                    # VWAP Filter
                    if self.vwap_filter:
                        if direction == 'bullish' and row['close'] < row['vwap']: continue
                        if direction == 'bearish' and row['close'] > row['vwap']: continue
                        
                    # RSI Filter
                    if self.rsi_filter:
                        if direction == 'bullish' and row['rsi'] < self.rsi_buy_above: continue
                        if direction == 'bearish' and row['rsi'] > self.rsi_sell_below: continue
                    
                    # Compute SL/TP
                    entry_price = row['close']
                    # SL is low of spike candle for long, high for short (with 0.1% buffer)
                    if direction == 'bullish':
                        sl = row['low'] - (entry_price * 0.001)
                    else:
                        sl = row['high'] + (entry_price * 0.001)
                        
                    risk_per_share = abs(entry_price - sl)
                    if risk_per_share == 0: continue
                    
                    qty = int(self.risk_per_trade / risk_per_share)
                    if qty <= 0: continue
                    
                    tp = entry_price + (risk_per_share * self.rr_ratio) if direction == 'bullish' else \
                         entry_price - (risk_per_share * self.rr_ratio)
                         
                    active_trade = {
                        'symbol': symbol,
                        'type': direction,
                        'entry_time': dt,
                        'entry_price': entry_price,
                        'sl': sl,
                        'tp': tp,
                        'quantity': qty,
                        'outcome': 'OPEN'
                    }

        if trades:
            wins = sum(1 for t in trades if t['outcome'] == 'WIN')
            total = len(trades)
            net_pnl = sum(t['pnl'] for t in trades)
            self.results_summary.append({
                'symbol': symbol,
                'trades': total,
                'win_rate': (wins / total) * 100 if total > 0 else 0,
                'pnl': round(net_pnl, 2)
            })
            self.all_trades.extend(trades)

    def run_all(self):
        for symbol in NIFTY50_SYMBOLS:
            try:
                self.run_backtest(symbol)
            except Exception as e:
                print(f"Error backtesting {symbol}: {e}")
