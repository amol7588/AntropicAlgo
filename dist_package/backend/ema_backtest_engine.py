import pandas as pd
import numpy as np
from datetime import datetime
from typing import Dict, Any, List

class EmaRetracementEngine:
    def __init__(self, params: Dict[str, Any]):
        self.params = params
        self.symbol = params.get('symbol', 'NSE:NIFTY50-INDEX')
        self.target = float(params.get('target', 20.0))
        self.stop_loss = float(params.get('stop_loss', 40.0))
        self.avg_trigger = float(params.get('avg_trigger', 20.0))
        self.quantity = int(params.get('quantity', 50))
        
        self.trade_log = []
        self.wins = 0
        self.losses = 0
        self.total_points = 0.0

    def calculate_emas(self, df: pd.DataFrame) -> pd.DataFrame:
        df['ema_20'] = df['close'].ewm(span=20, adjust=False).mean()
        df['ema_50'] = df['close'].ewm(span=50, adjust=False).mean()
        df['ema_200'] = df['close'].ewm(span=200, adjust=False).mean()
        return df

    def run(self, historical_candles: List[Dict[str, Any]]):
        if len(historical_candles) < 200:
            return {"error": f"Not enough candles to calculate EMA 200. Found {len(historical_candles)}, need 200."}
            
        df = pd.DataFrame(historical_candles)
        df = self.calculate_emas(df)
        
        filter_date = self.params.get('filter_date') # YYYY-MM-DD
        
        in_trade = False
        trade_details = {}
        
        for i in range(200, len(df)):
            current = df.iloc[i]
            prev = df.iloc[i-1]
            
            # Extract values
            close, high, low = float(current['close']), float(current['high']), float(current['low'])
            e20, e50, e200 = float(current['ema_20']), float(current['ema_50']), float(current['ema_200'])
            ts = datetime.fromtimestamp(int(current['time'])).strftime('%Y-%m-%d %H:%M:%S')
            
            # Check if this candle is within our reporting range
            is_valid_range = True
            if filter_date and ts.split(' ')[0] < filter_date:
                is_valid_range = False

            # Manage Open Trade
            if in_trade:
                t_type = trade_details['type']
                entry = float(trade_details['entry'])
                has_avg = bool(trade_details['has_averaged'])
                avg_price = float(trade_details['avg_price'])
                
                if t_type == 'bullish':
                    sl = entry - self.stop_loss
                    target = entry + self.target if not has_avg else avg_price + self.target
                    
                    if not has_avg and low <= (entry - self.avg_trigger):
                        # Trigger average
                        trade_details['has_averaged'] = True
                        trade_details['avg_price'] = (entry + (entry - self.avg_trigger)) / 2
                        target = float(trade_details['avg_price']) + self.target
                    
                    if high >= target:
                        # WIN
                        trade_details['exit'] = float(target)
                        trade_details['exit_time'] = ts
                        trade_details['outcome'] = 'WIN_AVG' if trade_details['has_averaged'] else 'WIN'
                        pts = (float(target) - entry) + (float(target) - (entry - self.avg_trigger)) if trade_details['has_averaged'] else (float(target) - entry)
                        trade_details['points'] = float(pts)
                        if is_valid_range or trade_details.get('is_visible'):
                            self.trade_log.append(trade_details)
                            self.wins += 1
                            self.total_points += float(pts)
                        in_trade = False
                    elif low <= sl:
                        # LOSS
                        trade_details['exit'] = float(sl)
                        trade_details['exit_time'] = ts
                        trade_details['outcome'] = 'LOSS_AVG' if trade_details['has_averaged'] else 'LOSS'
                        pts = (float(sl) - entry) + (float(sl) - (entry - self.avg_trigger)) if trade_details['has_averaged'] else (float(sl) - entry)
                        trade_details['points'] = float(pts)
                        if is_valid_range or trade_details.get('is_visible'):
                            self.trade_log.append(trade_details)
                            self.losses += 1
                            self.total_points += float(pts)
                        in_trade = False

                elif t_type == 'bearish':
                    sl = entry + self.stop_loss
                    target = entry - self.target if not has_avg else avg_price - self.target
                    
                    if not has_avg and high >= (entry + self.avg_trigger):
                        # Trigger average
                        trade_details['has_averaged'] = True
                        trade_details['avg_price'] = (entry + (entry + self.avg_trigger)) / 2
                        target = float(trade_details['avg_price']) - self.target
                    
                    if low <= target:
                        # WIN
                        trade_details['exit'] = float(target)
                        trade_details['exit_time'] = ts
                        trade_details['outcome'] = 'WIN_AVG' if trade_details['has_averaged'] else 'WIN'
                        pts = (entry - float(target)) + ((entry + self.avg_trigger) - float(target)) if trade_details['has_averaged'] else (entry - float(target))
                        trade_details['points'] = float(pts)
                        if is_valid_range or trade_details.get('is_visible'):
                            self.trade_log.append(trade_details)
                            self.wins += 1
                            self.total_points += float(pts)
                        in_trade = False
                    elif high >= sl:
                        # LOSS
                        trade_details['exit'] = float(sl)
                        trade_details['exit_time'] = ts
                        trade_details['outcome'] = 'LOSS_AVG' if trade_details['has_averaged'] else 'LOSS'
                        pts = (entry - float(sl)) + ((entry + self.avg_trigger) - float(sl)) if trade_details['has_averaged'] else (entry - float(sl))
                        trade_details['points'] = float(pts)
                        if is_valid_range or trade_details.get('is_visible'):
                            self.trade_log.append(trade_details)
                            self.losses += 1
                            self.total_points += float(pts)
                        in_trade = False
                continue

            # Check for New Entries if not in a trade
            if not in_trade and is_valid_range:
                # Long Setup: e20 > e50 > e200
                if e20 > e50 and e50 > e200:
                    # Check pullback to e20 or e50
                    if low <= e20 and close > e20 and float(prev['close']) > float(prev['ema_20']):
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bullish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_20",
                            "is_visible": True
                        }
                    elif low <= e50 and close > e50:
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bullish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_50",
                            "is_visible": True
                        }
                    elif low <= e200 and close > e200:
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bullish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_200",
                            "is_visible": True
                        }

                # Short Setup: e20 < e50 < e200
                elif e20 < e50 and e50 < e200:
                    if high >= e20 and close < e20 and float(prev['close']) < float(prev['ema_20']):
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bearish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_20",
                            "is_visible": True
                        }
                    elif high >= e50 and close < e50:
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bearish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_50",
                            "is_visible": True
                        }
                    elif high >= e200 and close < e200:
                        in_trade = True
                        trade_details = {
                            "entry_time": ts,
                            "type": "bearish",
                            "entry": float(close),
                            "has_averaged": False,
                            "avg_price": float(close),
                            "level": "EMA_200",
                            "is_visible": True
                        }

        # Record the last held trade if still open
        if in_trade and (is_valid_range or trade_details.get('is_visible')):
            last_candle = df.iloc[-1]
            ts = datetime.fromtimestamp(int(last_candle['time'])).strftime('%Y-%m-%d %H:%M:%S')
            current_price = float(last_candle['close'])
            trade_details['exit'] = current_price
            trade_details['exit_time'] = ts
            trade_details['outcome'] = 'ACTIVE_AVG' if trade_details['has_averaged'] else 'ACTIVE'
            
            entry = float(trade_details['entry'])
            has_avg = bool(trade_details['has_averaged'])
            if trade_details['type'] == 'bullish':
                pts = (current_price - entry) + (current_price - (entry - self.avg_trigger)) if has_avg else (current_price - entry)
            else:
                pts = (entry - current_price) + ((entry + self.avg_trigger) - current_price) if has_avg else (entry - current_price)
            
            trade_details['points'] = float(pts)
            self.trade_log.append(trade_details)
            self.total_points += float(pts)

        # Calculate final performance
        total_trades = len(self.trade_log)
        win_rate = round((self.wins / total_trades * 100) if total_trades > 0 else 0, 2)
        cash_pl = self.total_points * self.quantity
        
        return {
            "performance": {
                "total_trades": total_trades,
                "wins": self.wins,
                "losses": self.losses,
                "win_rate": win_rate,
                "total_points": round(self.total_points, 2),
                "cash_pl": round(cash_pl, 2),
            },
            "trade_log": list(reversed(self.trade_log))
        }

