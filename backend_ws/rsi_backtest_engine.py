import pandas as pd
import numpy as np
from datetime import datetime
import fyers_config

class RsiBacktestEngine:
    def __init__(self, params):
        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

        self.symbol = params.get('symbol', 'NSE:RELIANCE-EQ')
        self.resolution = params.get('resolution', '5')
        self.date_from = params.get('date_from')
        self.date_to = params.get('date_to')
        self.max_loss = float(params.get('max_loss', 1000.0))
        self.max_price = float(params.get('max_price', 2000.0))
        self.rsi_period = int(params.get('rsi_period', 14))
        self.oversold = float(params.get('oversold', 30))
        self.overbought = float(params.get('overbought', 70))
        self.stop_loss = float(params.get('stop_loss', 0.5)) 
        self.rr_ratio = float(params.get('rr_ratio', 2.0))
        self.trailing_sl = params.get('trailing_sl', False)
        
        self.trade_log = []
        self.wins = 0
        self.losses = 0
        self.total_points = 0.0
        self.total_cash_pl = 0.0

    def calculate_rsi(self, df, period=14):
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        if loss.empty or (hasattr(loss, 'iloc') and loss.iloc[-1] == 0): return 100
        rs = gain / loss
        return 100 - (100 / (1 + rs))

    def run(self, history):
        if history is None or (isinstance(history, pd.DataFrame) and history.empty) or (isinstance(history, list) and not history):
            return {"error": "Empty history"}
            
        df = pd.DataFrame(history) if isinstance(history, list) else history.copy()
        if df.empty: return {"error": "Empty history"}

        current_price = df['close'].iloc[-1]
        if self.max_price > 0 and current_price > self.max_price:
            return {
                "performance": {
                    "total_trades": 0, "wins": 0, "losses": 0, "win_rate": 0,
                    "total_points": 0, "cash_pl": 0, "error": f"Price ₹{current_price} > ₹{self.max_price}"
                },
                "trade_log": []
            }

        df['rsi'] = self.calculate_rsi(df, self.rsi_period)
        if len(df) <= self.rsi_period: return {"error": "Not enough data"}

        active_trade = None
        
        for i in range(self.rsi_period, len(df)):
            current = df.iloc[i]
            prev = df.iloc[i-1]
            dt = datetime.fromtimestamp(int(current['time']))
            time_val = dt.hour * 100 + dt.minute
            
            if active_trade and time_val >= 1515:
                self.close_trade(active_trade, current['close'], dt, "EOD Square-off")
                active_trade = None
                continue

            if active_trade:
                if self.trailing_sl:
                    sl_dist = active_trade['entry_price'] * (self.stop_loss / 100)
                    if active_trade['type'] == 'bullish':
                        new_sl = current['high'] - sl_dist
                        if new_sl > active_trade['sl_price']:
                            active_trade['sl_price'] = new_sl
                    else:
                        new_sl = current['low'] + sl_dist
                        if new_sl < active_trade['sl_price']:
                            active_trade['sl_price'] = new_sl

                trade_type = active_trade['type']
                sl_price = active_trade['sl_price']
                tp_price = active_trade['tp_price']
                
                if (trade_type == 'bullish' and current['low'] <= sl_price) or \
                   (trade_type == 'bearish' and current['high'] >= sl_price):
                    self.close_trade(active_trade, sl_price, dt, "STOP LOSS")
                    active_trade = None
                    continue
                
                if (trade_type == 'bullish' and current['high'] >= tp_price) or \
                   (trade_type == 'bearish' and current['low'] <= tp_price):
                    self.close_trade(active_trade, tp_price, dt, "TAKE PROFIT")
                    active_trade = None
                    continue
                
                continue 

            if time_val > 1500: continue

            sl_points = current['close'] * (self.stop_loss / 100)
            if sl_points <= 0: continue
            qty = int(self.max_loss / sl_points) if sl_points > 0 else 1
            if qty < 1: qty = 1

            if prev['rsi'] < self.oversold and current['rsi'] >= self.oversold:
                initial_sl = current['close'] - sl_points
                initial_tp = current['close'] + (sl_points * self.rr_ratio)
                active_trade = {
                    'type': 'bullish', 'entry_time': dt, 'entry_price': current['close'],
                    'sl_price': initial_sl,
                    'tp_price': initial_tp,
                    'sl_at_entry': initial_sl,
                    'tp_at_entry': initial_tp,
                    'quantity': qty
                }

            elif prev['rsi'] > self.overbought and current['rsi'] <= self.overbought:
                initial_sl = current['close'] + sl_points
                initial_tp = current['close'] - (sl_points * self.rr_ratio)
                active_trade = {
                    'type': 'bearish', 'entry_time': dt, 'entry_price': current['close'],
                    'sl_price': initial_sl,
                    'tp_price': initial_tp,
                    'sl_at_entry': initial_sl,
                    'tp_at_entry': initial_tp,
                    'quantity': qty
                }

        total_trades = self.wins + self.losses
        win_rate = round((self.wins / total_trades * 100) if total_trades > 0 else 0, 2)
        
        return {
            "performance": {
                "total_trades": total_trades, "wins": self.wins, "losses": self.losses,
                "win_rate": win_rate, "total_points": round(self.total_points, 2),
                "cash_pl": round(self.total_cash_pl, 2), "roi": 0
            },
            "trade_log": list(reversed(self.trade_log))
        }

    def close_trade(self, trade, exit_price, exit_time, outcome_reason):
        entry_price = trade['entry_price']
        qty = trade['quantity']
        points = (exit_price - entry_price) if trade['type'] == 'bullish' else (entry_price - exit_price)
        cash_pnl = points * qty
        
        if points > 0: self.wins += 1; outcome = f"WIN ({outcome_reason})"
        else: self.losses += 1; outcome = f"LOSS ({outcome_reason})"
            
        self.total_points += points
        self.total_cash_pl += cash_pnl
        self.trade_log.append({
            "entry_time": trade['entry_time'].strftime('%Y-%m-%d %H:%M:%S'),
            "exit_time": exit_time.strftime('%Y-%m-%d %H:%M:%S'),
            "type": trade['type'],
            "entry_price": round(entry_price, 2),
            "exit_price": round(exit_price, 2),
            "initial_sl": round(trade['sl_at_entry'], 2),
            "initial_tp": round(trade['tp_at_entry'], 2),
            "points": round(points, 2),
            "quantity": qty, "cash_pnl": round(cash_pnl, 2), "outcome": outcome
        })
