import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Optional
import fyers_config
from nifty50_stocks import NIFTY50_SYMBOLS

class FirstCandleBacktestEngine:
    """
    General Momentum Strategy (Whole Day Scanning):
    Scans every candle of the day for momentum signals matching:
    - Strong Body (Momentum)
    - VWAP Orientation
    - Nifty ADR (Real-time per-bar)
    - PDH/PDL Breakout
    - EMA & RSI Filters
    - ORB + VWAP Combined Entry (Opening Range Breakout confirmed by VWAP)
    - Stock-level ADR% Filter (reject slow-moving stocks < threshold)
    """
    def __init__(self, 
                 risk_per_trade: float = 1000.0, 
                 rr_ratio: float = 2.0, 
                 resolution: str = "15", 
                 lookback_days: int = 30,
                 session_close_time: int = 920,
                 trailing_sl: bool = True,
                 # Filters
                 trend_filter: bool = False,
                 volume_filter: bool = False,
                 gap_filter: bool = False,
                 body_size_filter: bool = False,
                 second_candle_confirm: bool = False,
                 rsi_filter: bool = False,
                 day_of_week_filter: bool = False,
                 allowed_days: list = None,   # 0=Mon..4=Fri, default Tue-Thu
                 adr_filter: bool = False,
                 adr_threshold: int = 30,     # Min stocks advancing/declining (out of 50)
                 vwap_filter: bool = False,
                 strong_body_filter: bool = False,
                 pdh_pdl_filter: bool = False,
                 # ── NEW: ORB + VWAP combined filter ──────────────────────────
                 orb_vwap_filter: bool = False,
                 # ── NEW: Per-stock ADR% filter ───────────────────────────────
                 stock_adr_filter: bool = False,
                 stock_adr_min_pct: float = 0.8   # Reject stocks with avg daily range < 0.8%
                 ):
         self.risk_per_trade = risk_per_trade
         self.rr_ratio = rr_ratio
         self.resolution = resolution
         self.lookback_days = lookback_days
         self.session_close_time = session_close_time
         self.trailing_sl = trailing_sl
         self.trend_filter = trend_filter
         self.volume_filter = volume_filter
         self.gap_filter = gap_filter
         self.body_size_filter = body_size_filter
         self.second_candle_confirm = second_candle_confirm
         self.rsi_filter = rsi_filter
         self.day_of_week_filter = day_of_week_filter
         self.allowed_days = allowed_days if allowed_days is not None else [1, 2, 3]  # Tue, Wed, Thu
         self.adr_filter = adr_filter
         self.adr_threshold = adr_threshold
         self.vwap_filter = vwap_filter
         self.strong_body_filter = strong_body_filter
         self.pdh_pdl_filter = pdh_pdl_filter
         self.orb_vwap_filter = orb_vwap_filter
         self.stock_adr_filter = stock_adr_filter
         self.stock_adr_min_pct = stock_adr_min_pct
         self.adr_data = {}  # (date, time) -> {'adv': count, 'dec': count}
         self._stock_adr_cache = {}  # symbol -> avg daily range %
         
         try:
             self.fyers = fyers_config.get_fyers_session()
         except Exception:
             fyers_config.load_persisted_session()
             self.fyers = fyers_config.fyers_session
             
         self.results_summary = []
         self.all_trades = []
         self._history_cache = {}
         self.filter_stats = {
            'total_opportunities': 0,
            'day_of_week_skip': 0,
            'gap_skip': 0,
            'body_size_skip': 0,
            'trend_skip': 0,
            'rsi_skip': 0,
            'volume_skip': 0,
            'adr_skip': 0,
            'vwap_skip': 0,
            'pdh_pdl_skip': 0,
            'body_skip': 0,
            'doji_skip': 0,
            'second_candle_confirm_skip': 0,
            'stock_adr_skip': 0,
            'orb_vwap_skip': 0
        }

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        if not self.fyers:
            return None
            
        if symbol in self._history_cache:
            return self._history_cache[symbol]

        to_date = datetime.now()
        from_date = to_date - timedelta(days=self.lookback_days + 60)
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

    def calculate_ema(self, series, period=20):
        return series.ewm(span=period, adjust=False).mean()

    def calculate_rsi(self, series, period=14):
        delta = series.diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
        avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def get_stock_adr_pct(self, symbol: str) -> float:
        """
        Computes the average daily range percentage for a stock over the
        last 20 trading days using daily (D) candles.
        ADR% = mean((High - Low) / Low * 100) over 20 days.
        Caches the result per-symbol so it is only computed once.
        """
        if symbol in self._stock_adr_cache:
            return self._stock_adr_cache[symbol]

        if not self.fyers:
            return 0.0

        to_date = datetime.now()
        from_date = to_date - timedelta(days=40)  # Fetch extra buffer for weekends/holidays
        data = {
            "symbol": symbol,
            "resolution": "D",
            "date_format": "1",
            "range_from": from_date.strftime("%Y-%m-%d"),
            "range_to": to_date.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        }
        try:
            response = self.fyers.history(data=data)
            if response.get('s') == 'ok':
                candles = response.get('candles', [])
                if len(candles) >= 5:
                    df_d = pd.DataFrame(candles[-20:],  # Last 20 days max
                                        columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                    adr_pct = ((df_d['high'] - df_d['low']) / df_d['low'] * 100).mean()
                    self._stock_adr_cache[symbol] = round(adr_pct, 4)
                    return self._stock_adr_cache[symbol]
        except Exception as e:
            print(f"ADR% fetch error for {symbol}: {e}")

        self._stock_adr_cache[symbol] = 0.0
        return 0.0

    def precompute_nifty_adr(self):
        """Precomputes per-bar ADR for Nifty 50 stocks for the lookback period."""
        if not self.adr_filter or self.adr_data:
            return
        
        print("Precomputing Per-Bar Nifty ADR for the session...")
        self.adr_data = {}
        
        for symbol in NIFTY50_SYMBOLS:
            df = self.fetch_history(symbol)
            if df is None or df.empty:
                continue
            
            for _, row in df.iterrows():
                d = row['date']
                t = row['datetime'].time()
                key = (d, t)
                
                if key not in self.adr_data:
                    self.adr_data[key] = {'adv': 0, 'dec': 0}
                
                if row['close'] > row['open']:
                    self.adr_data[key]['adv'] += 1
                elif row['close'] < row['open']:
                    self.adr_data[key]['dec'] += 1
        
        print(f"ADR Precomputation complete for {len(self.adr_data)} slots.")

    def run_backtest(self, symbol: str):
        if self.adr_filter:
            self.precompute_nifty_adr()

        # ── Stock ADR% gate — checked once per symbol before fetching intraday data ──
        if self.stock_adr_filter:
            adr_pct = self.get_stock_adr_pct(symbol)
            if adr_pct < self.stock_adr_min_pct:
                print(f"[STOCK-ADR SKIP] {symbol}: ADR%={adr_pct:.2f}% < {self.stock_adr_min_pct}%")
                self.filter_stats['stock_adr_skip'] += 1
                return

        df = self.fetch_history(symbol)
        if df is None or len(df) < 25:
            return

        df = df.reset_index(drop=True)
        df['ema20'] = self.calculate_ema(df['close'], 20)
        df['rsi14'] = self.calculate_rsi(df['close'], 14)

        # Build daily summary
        daily_sum = df.groupby('date').agg({'close': 'last', 'high': 'max', 'low': 'min'}).reset_index()
        daily_sum.columns = ['date', 'curr_close', 'curr_high', 'curr_low']
        daily_sum['prev_close'] = daily_sum['curr_close'].shift(1)
        daily_sum['pdh'] = daily_sum['curr_high'].shift(1)
        daily_sum['pdl'] = daily_sum['curr_low'].shift(1)

        # ── Pre-compute ORB (first candle H/L) per trading day ─────────────────
        # orb_map[date] = {'orb_high': float, 'orb_low': float}
        orb_map = {}
        if self.orb_vwap_filter:
            for _date, day_grp in df.groupby('date'):
                day_grp = day_grp.sort_values('datetime')
                first_row = day_grp.iloc[0]
                orb_map[_date] = {
                    'orb_high': first_row['high'],
                    'orb_low': first_row['low']
                }

        trades = []

        for date, day_data in df.groupby('date'):
            if (datetime.now().date() - date).days > self.lookback_days:
                continue
            if len(day_data) < 2:
                continue

            day_data = day_data.reset_index(drop=True)
            day_row = daily_sum[daily_sum['date'] == date]
            pdh = day_row.iloc[0]['pdh'] if not day_row.empty else None
            pdl = day_row.iloc[0]['pdl'] if not day_row.empty else None
            prev_close = day_row.iloc[0]['prev_close'] if not day_row.empty else None

            # Retrieve pre-computed ORB for this day (used by orb_vwap_filter)
            day_orb = orb_map.get(date) if self.orb_vwap_filter else None

            # Calculate daily VWAP
            day_data['typical_price'] = (day_data['high'] + day_data['low'] + day_data['close']) / 3
            day_data['tp_v'] = day_data['typical_price'] * day_data['volume']
            day_data['vwap'] = day_data['tp_v'].cumsum() / day_data['volume'].cumsum()

            active_trade = None
            
            for i, cand in day_data.iterrows():
                dt = cand['datetime']
                time_val = dt.hour * 60 + dt.minute
                
                if active_trade:
                    # Manage Active Trade
                    direction = active_trade['type']
                    exit_triggered = False
                    
                    if self.trailing_sl:
                        risk_per_share = active_trade['risk_per_share']
                        entry_price = active_trade['entry_price']
                        if direction == 'bullish':
                            curr_rr = (cand['high'] - entry_price) / risk_per_share
                            if curr_rr >= 1.0:
                                new_sl = entry_price + (int(curr_rr) - 1) * risk_per_share
                                if new_sl > active_trade['sl']:
                                    active_trade['sl'] = new_sl
                                    active_trade['tsl_active'] = True
                        else:
                            curr_rr = (entry_price - cand['low']) / risk_per_share
                            if curr_rr >= 1.0:
                                new_sl = entry_price - (int(curr_rr) - 1) * risk_per_share
                                if new_sl < active_trade['sl']:
                                    active_trade['sl'] = new_sl
                                    active_trade['tsl_active'] = True

                    if direction == 'bullish':
                        if cand['high'] >= active_trade['tp']:
                            active_trade.update(exit_price=active_trade['tp'], outcome='WIN')
                            exit_triggered = True
                        elif cand['low'] <= active_trade['sl']:
                            active_trade.update(exit_price=active_trade['sl'],
                                                outcome='TSL-EXIT' if active_trade['tsl_active'] else 'LOSS')
                            exit_triggered = True
                    else:
                        if cand['low'] <= active_trade['tp']:
                            active_trade.update(exit_price=active_trade['tp'], outcome='WIN')
                            exit_triggered = True
                        elif cand['high'] >= active_trade['sl']:
                            active_trade.update(exit_price=active_trade['sl'],
                                                outcome='TSL-EXIT' if active_trade['tsl_active'] else 'LOSS')
                            exit_triggered = True

                    if not exit_triggered and time_val >= (self.session_close_time + 355): # ~3:15 PM check
                        # session_close_time is usually 9:20/9:30 mins from midnight? 
                        # Wait, original code was time_val >= (self.session_close_time - 15) which is wrong for EOD.
                        # Nifty market closes at 15:30. 15*60+30 = 930.
                        if time_val >= 915: # 3:15 PM
                            active_trade.update(exit_price=cand['close'], outcome='EOD-EXIT')
                            exit_triggered = True

                    if exit_triggered:
                        active_trade['exit_time'] = dt
                        ep, xp = active_trade['entry_price'], active_trade['exit_price']
                        qty = active_trade['quantity']
                        gross = qty * (xp - ep) if direction == 'bullish' else qty * (ep - xp)
                        active_trade['charges'] = qty * (ep + xp) * 0.0005
                        active_trade['pnl'] = gross - active_trade['charges']
                        active_trade['investment'] = qty * ep
                        trades.append(active_trade)
                        active_trade = None
                    continue

                # Scan for Entry
                if time_val >= 900: continue # Skip very late entries after 3:00 PM
                
                self.filter_stats['total_opportunities'] += 1
                if cand['close'] == cand['open']:
                    self.filter_stats['doji_skip'] += 1
                    continue
                
                direction = 'bullish' if cand['close'] > cand['open'] else 'bearish'

                if self.day_of_week_filter and dt.weekday() not in self.allowed_days:
                    self.filter_stats['day_of_week_skip'] += 1
                    continue

                if self.gap_filter and pd.notnull(prev_close):
                    if abs(day_data.iloc[0]['open'] - prev_close) / prev_close > 0.005:
                        self.filter_stats['gap_skip'] += 1
                        continue

                if self.body_size_filter:
                    body_pct = abs(cand['close'] - cand['open']) / cand['open']
                    if body_pct < 0.001 or body_pct > 0.015:
                        self.filter_stats['body_size_skip'] += 1
                        continue
                
                if self.strong_body_filter:
                    fr = cand['high'] - cand['low']
                    if fr > 0 and (abs(cand['close'] - cand['open']) / fr) < 0.6:
                        self.filter_stats['body_skip'] += 1
                        continue

                if self.trend_filter:
                    full_idx = df[df['datetime'] == dt].index[0]
                    if full_idx > 0:
                        prev_ema = df.loc[full_idx - 1, 'ema20']
                        if (direction == 'bullish' and cand['close'] < prev_ema) or \
                           (direction == 'bearish' and cand['close'] > prev_ema):
                            self.filter_stats['trend_skip'] += 1
                            continue

                if self.rsi_filter:
                    full_idx = df[df['datetime'] == dt].index[0]
                    if full_idx > 0:
                        rsi_val = df.loc[full_idx - 1, 'rsi14']
                        if (direction == 'bullish' and rsi_val > 60) or \
                           (direction == 'bearish' and rsi_val < 40):
                            self.filter_stats['rsi_skip'] += 1
                            continue

                if self.adr_filter:
                    slot_adr = self.adr_data.get((date, dt.time()))
                    if slot_adr:
                        if (direction == 'bullish' and slot_adr['adv'] < self.adr_threshold) or \
                           (direction == 'bearish' and slot_adr['dec'] < self.adr_threshold):
                            self.filter_stats['adr_skip'] += 1
                            continue
                    else:
                        self.filter_stats['adr_skip'] += 1
                        continue

                if self.vwap_filter:
                    cv = cand['vwap']
                    if (direction == 'bullish' and cand['close'] < cv) or \
                       (direction == 'bearish' and cand['close'] > cv):
                        self.filter_stats['vwap_skip'] += 1
                        continue

                if self.pdh_pdl_filter and pd.notnull(pdh) and pd.notnull(pdl):
                    if (direction == 'bullish' and cand['close'] < pdh) or \
                       (direction == 'bearish' and cand['close'] > pdl):
                        self.filter_stats['pdh_pdl_skip'] += 1
                        continue

                # ── ORB + VWAP Combined Filter ──────────────────────────────────────
                # Entry allowed only when:
                #   Bullish: close > ORB High  AND  close > VWAP
                #   Bearish: close < ORB Low   AND  close < VWAP
                if self.orb_vwap_filter:
                    day_orb = orb_map.get(date)
                    cv = cand['vwap']
                    if day_orb is None:
                        self.filter_stats['orb_vwap_skip'] += 1
                        continue
                    orb_high = day_orb['orb_high']
                    orb_low  = day_orb['orb_low']
                    if direction == 'bullish':
                        if not (cand['close'] > orb_high and cand['close'] > cv):
                            self.filter_stats['orb_vwap_skip'] += 1
                            continue
                    else:  # bearish
                        if not (cand['close'] < orb_low and cand['close'] < cv):
                            self.filter_stats['orb_vwap_skip'] += 1
                            continue

                # Entry Logic
                entry_price = cand['close']
                if direction == 'bullish':
                    sl = cand['low'] - (cand['open'] * 0.001)
                else:
                    sl = cand['high'] + (cand['open'] * 0.001)
                
                risk_per_share = abs(entry_price - sl)
                qty = int(self.risk_per_trade / risk_per_share) if risk_per_share > 0 else 0
                if qty <= 0: continue
                
                active_trade = {
                    'symbol': symbol,
                    'type': direction,
                    'entry_time': dt,
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': entry_price + (risk_per_share * self.rr_ratio) if direction == 'bullish' else \
                          entry_price - (risk_per_share * self.rr_ratio),
                    'quantity': qty,
                    'risk_per_share': risk_per_share,
                    'tsl_active': False,
                    'outcome': 'OPEN'
                }

        if trades:
            wins = sum(1 for t in trades if t['outcome'] == 'WIN')
            total = len(trades)
            net_pnl = sum(t['pnl'] for t in trades)
            self.results_summary.append({
                'symbol': symbol,
                'trades': total,
                'win_rate': (wins / total) * 100,
                'pnl': net_pnl,
                'charges': sum(t['charges'] for t in trades),
                'max_investment': max(t['investment'] for t in trades),
                'avg_pnl': net_pnl / total,
                'filter_stats': self.filter_stats
            })
            self.all_trades.extend(trades)

    def run_all(self):
        if self.adr_filter:
            self.precompute_nifty_adr()

        for symbol in NIFTY50_SYMBOLS:
            try:
                self.run_backtest(symbol)
            except Exception as e:
                print(f"Error scanning {symbol}: {e}")
