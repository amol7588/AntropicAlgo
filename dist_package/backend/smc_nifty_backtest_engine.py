import os
import time
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Optional
import fyers_config
from nifty50_stocks import NIFTY50_SYMBOLS

class SMCNiftyBacktestEngine:
    """
    SMC (Smart Money Concepts) Backtest Engine for Nifty 50 Stocks.
    
    Configurable Improvements:
    - FVG Confirmation: Only enter OBs with a Fair Value Gap above/below
    - Liquidity Sweep: Only enter if a swing high/low was swept before the OB retest
    - Session Filter: Skip OBs forming in first 45 min of trading (9:15-10:00)
    - Premium/Discount Zone: Buy in discount (<50% of swing), sell in premium (>50%)
    - ATR-Based SL: Dynamic stop-loss using ATR(14) instead of OB edge
    - Max Daily Loss: Halt trading after N consecutive losses per day
    - Trailing SL: Progressive 1R-step trailing stop-loss
    """
    def __init__(self,
                 risk_per_trade: float = 1000.0,
                 rr_ratio: float = 2.0,
                 resolution: str = "15",
                 lookback_days: int = 30,
                 ob_expansion_ratio: float = 1.5,
                 session_close_time: int = 920,
                 trailing_sl: bool = True,
                 # New configurable improvements
                 fvg_filter: bool = False,
                 liquidity_sweep_filter: bool = False,
                 session_filter: bool = False,     # skip 9:15-10:00 AM OBs
                 premium_discount_filter: bool = False,
                 atr_sl: bool = False,
                 max_daily_loss: int = 0           # 0 = disabled
                 ):
        self.risk_per_trade = risk_per_trade
        self.rr_ratio = rr_ratio
        self.resolution = resolution
        self.lookback_days = lookback_days
        self.ob_expansion_ratio = ob_expansion_ratio
        self.session_close_time = session_close_time
        self.trailing_sl = trailing_sl
        self.fvg_filter = fvg_filter
        self.liquidity_sweep_filter = liquidity_sweep_filter
        self.session_filter = session_filter
        self.premium_discount_filter = premium_discount_filter
        self.atr_sl = atr_sl
        self.max_daily_loss = max_daily_loss

        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

        if not self.fyers:
            print("ERROR: Fyers session not initialized. Please login first.")

        self.results_summary = []
        self.all_trades = []

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        if not self.fyers:
            return None
        to_date = datetime.now()
        from_date = to_date - timedelta(days=self.lookback_days + 30)  # extra for ATR warmup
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
            if response.get('s') != 'ok':
                data["date_format"] = "0"
                data["range_from"] = str(int(from_date.timestamp()))
                data["range_to"] = str(int(to_date.timestamp()))
                response = self.fyers.history(data=data)
            if response.get('s') == 'ok':
                df = pd.DataFrame(response.get('candles', []),
                                  columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['timestamp'], unit='s') + pd.Timedelta(hours=5, minutes=30)
                df = df.reset_index(drop=True)
                # Add ATR
                df['tr'] = np.maximum(df['high'] - df['low'],
                           np.maximum(abs(df['high'] - df['close'].shift(1)),
                                      abs(df['low'] - df['close'].shift(1))))
                df['atr14'] = df['tr'].ewm(span=14, adjust=False).mean()
                return df
            print(f"Failed to fetch {symbol}: {response.get('message')}")
        except Exception as e:
            print(f"Exception fetching {symbol}: {e}")
        return None

    # ─── SMC Feature Detection ─────────────────────────────────────────────────
    def _has_fvg(self, df: pd.DataFrame, idx: int, direction: str) -> bool:
        """Check if a Fair Value Gap exists at the 3-candle sequence around idx."""
        if idx < 1 or idx + 1 >= len(df):
            return False
        c1 = df.iloc[idx - 1]
        c3 = df.iloc[idx + 1]
        if direction == 'bullish':
            # Bullish FVG: c1 low > c3 high (gap above)
            return c1['low'] > c3['high']
        else:
            # Bearish FVG: c1 high < c3 low (gap below)
            return c1['high'] < c3['low']

    def _swing_swept(self, df: pd.DataFrame, ob_idx: int, direction: str, lookback: int = 10) -> bool:
        """Check if a swing high/low was swept just before the OB formed."""
        start = max(0, ob_idx - lookback)
        segment = df.iloc[start:ob_idx]
        if direction == 'bullish':
            # For bullish OB: expect a recent swing low sweep (wick below prior low)
            prior_low = segment['low'].min()
            # The OB candle or candle before it should wick below the segment low
            ob_candle = df.iloc[ob_idx]
            return ob_candle['low'] < prior_low
        else:
            prior_high = segment['high'].max()
            ob_candle = df.iloc[ob_idx]
            return ob_candle['high'] > prior_high

    def _get_swing_range(self, df: pd.DataFrame, end_idx: int, lookback: int = 30):
        """Returns (swing_high, swing_low) over the last `lookback` bars."""
        start = max(0, end_idx - lookback)
        segment = df.iloc[start:end_idx]
        return segment['high'].max(), segment['low'].min()

    def detect_smc_features(self, df: pd.DataFrame):
        obs = []
        for i in range(1, len(df) - 2):
            curr_candle = df.iloc[i]
            next_candles = df.iloc[i + 1:i + 3]
            prev_range = curr_candle['high'] - curr_candle['low']

            for _, next_c in next_candles.iterrows():
                body_bull = next_c['close'] - next_c['open']
                body_bear = next_c['open'] - next_c['close']

                # Bullish OB: bearish/small candle followed by strong bullish expansion
                if next_c['close'] > next_c['open'] and body_bull > (prev_range * self.ob_expansion_ratio):
                    if curr_candle['close'] < curr_candle['open'] or abs(curr_candle['close'] - curr_candle['open']) < (prev_range * 0.3):
                        # FVG check
                        fvg_ok = (not self.fvg_filter) or self._has_fvg(df, i, 'bullish')
                        # Liquidity sweep check
                        sweep_ok = (not self.liquidity_sweep_filter) or self._swing_swept(df, i, 'bullish')
                        # Session filter: skip OBs formed in first 45 mins (9:15–10:00)
                        session_ok = True
                        if self.session_filter:
                            t = curr_candle['datetime'].hour * 60 + curr_candle['datetime'].minute
                            session_ok = t >= 600  # 10:00 AM
                        if fvg_ok and sweep_ok and session_ok:
                            obs.append({
                                'type': 'bullish',
                                'top': curr_candle['high'],
                                'bottom': curr_candle['low'],
                                'time': curr_candle['datetime'],
                                'idx': i,
                                'mitigated': False
                            })
                    break

                # Bearish OB: bullish/small candle followed by strong bearish expansion
                if next_c['close'] < next_c['open'] and body_bear > (prev_range * self.ob_expansion_ratio):
                    if curr_candle['close'] > curr_candle['open'] or abs(curr_candle['close'] - curr_candle['open']) < (prev_range * 0.3):
                        fvg_ok = (not self.fvg_filter) or self._has_fvg(df, i, 'bearish')
                        sweep_ok = (not self.liquidity_sweep_filter) or self._swing_swept(df, i, 'bearish')
                        session_ok = True
                        if self.session_filter:
                            t = curr_candle['datetime'].hour * 60 + curr_candle['datetime'].minute
                            session_ok = t >= 600
                        if fvg_ok and sweep_ok and session_ok:
                            obs.append({
                                'type': 'bearish',
                                'top': curr_candle['high'],
                                'bottom': curr_candle['low'],
                                'time': curr_candle['datetime'],
                                'idx': i,
                                'mitigated': False
                            })
                    break

        return obs

    def _ob_age_limit_seconds(self):
        """Return max OB age based on resolution."""
        res_map = {'5': 5, '15': 15, '30': 30, '60': 60, 'D': 1440}
        mins = res_map.get(self.resolution, 15)
        return 50 * mins * 60

    def run_backtest(self, symbol: str):
        print(f"Backtesting {symbol}...")
        df = self.fetch_history(symbol)
        if df is None or len(df) < 50:
            return

        obs = self.detect_smc_features(df)
        trades = []
        active_trade = None
        daily_loss_count = {}  # date -> consecutive loss count

        for i in range(20, len(df)):
            curr = df.iloc[i]
            dt = curr['datetime']
            time_val = dt.hour * 60 + dt.minute
            today = dt.date()

            # Basic intraday bounds
            if time_val < 555 or time_val >= self.session_close_time:
                continue

            # ── 1. Manage Active Trade ────────────────────────────────
            if active_trade:
                exit_triggered = False
                risk = active_trade['risk_per_share']

                # Trailing SL
                if self.trailing_sl and risk > 0:
                    if active_trade['type'] == 'bullish':
                        curr_rr = (curr['high'] - active_trade['entry_price']) / risk
                        if curr_rr >= 1.0:
                            new_sl = active_trade['entry_price'] + (int(curr_rr) - 1) * risk
                            if new_sl > active_trade['sl']:
                                active_trade['sl'] = new_sl
                                active_trade['tsl_active'] = True
                    else:
                        curr_rr = (active_trade['entry_price'] - curr['low']) / risk
                        if curr_rr >= 1.0:
                            new_sl = active_trade['entry_price'] - (int(curr_rr) - 1) * risk
                            if new_sl < active_trade['sl']:
                                active_trade['sl'] = new_sl
                                active_trade['tsl_active'] = True

                # Check TP/SL
                if active_trade['type'] == 'bullish':
                    if curr['high'] >= active_trade['tp']:
                        active_trade.update(exit_price=active_trade['tp'], outcome='WIN')
                        exit_triggered = True
                    elif curr['low'] <= active_trade['sl']:
                        active_trade.update(exit_price=active_trade['sl'],
                                            outcome='TSL-EXIT' if active_trade.get('tsl_active') else 'LOSS')
                        exit_triggered = True
                else:
                    if curr['low'] <= active_trade['tp']:
                        active_trade.update(exit_price=active_trade['tp'], outcome='WIN')
                        exit_triggered = True
                    elif curr['high'] >= active_trade['sl']:
                        active_trade.update(exit_price=active_trade['sl'],
                                            outcome='TSL-EXIT' if active_trade.get('tsl_active') else 'LOSS')
                        exit_triggered = True

                # EOD square-off
                if not exit_triggered and time_val >= (self.session_close_time - 15):
                    active_trade.update(exit_price=curr['close'], outcome='EOD-EXIT')
                    exit_triggered = True

                if exit_triggered:
                    active_trade['exit_time'] = dt
                    ep = active_trade['entry_price']
                    xp = active_trade['exit_price']
                    qty = active_trade['quantity']
                    gross = qty * (xp - ep) if active_trade['type'] == 'bullish' else qty * (ep - xp)
                    turnover = qty * (ep + xp)
                    active_trade['charges'] = turnover * 0.0005
                    active_trade['pnl'] = gross - active_trade['charges']
                    active_trade['investment'] = qty * ep

                    # Track daily consecutive losses
                    if active_trade['outcome'] in ('LOSS',):
                        daily_loss_count[today] = daily_loss_count.get(today, 0) + 1
                    else:
                        daily_loss_count[today] = 0  # reset on win/EOD

                    trades.append(active_trade)
                    active_trade = None
                    continue

            # ── 2. Look for New Entry ─────────────────────────────────
            if active_trade is None:
                # Max daily loss halt
                if self.max_daily_loss > 0 and daily_loss_count.get(today, 0) >= self.max_daily_loss:
                    continue

                for ob in obs:
                    if ob['mitigated'] or ob['time'] >= dt:
                        continue
                    if (dt - ob['time']).total_seconds() > self._ob_age_limit_seconds():
                        continue

                    triggered = False
                    entry_price = sl = tp = 0

                    atr = curr['atr14'] if self.atr_sl and pd.notnull(curr['atr14']) else None

                    if ob['type'] == 'bullish':
                        if curr['low'] <= ob['top'] and curr['close'] > ob['top']:
                            # Premium/Discount filter: only buy in discount zone
                            if self.premium_discount_filter:
                                swing_hi, swing_lo = self._get_swing_range(df, i)
                                midpoint = (swing_hi + swing_lo) / 2
                                if curr['close'] > midpoint:
                                    continue  # price is in Premium — skip buy

                            triggered = True
                            entry_price = curr['close']
                            if atr:
                                sl = entry_price - (atr * 1.5)
                            else:
                                sl = ob['bottom'] - (entry_price * 0.001)
                            risk = entry_price - sl
                            if risk <= 0: continue
                            tp = entry_price + (risk * self.rr_ratio)

                    elif ob['type'] == 'bearish':
                        if curr['high'] >= ob['bottom'] and curr['close'] < ob['bottom']:
                            # Premium/Discount filter: only sell in premium zone
                            if self.premium_discount_filter:
                                swing_hi, swing_lo = self._get_swing_range(df, i)
                                midpoint = (swing_hi + swing_lo) / 2
                                if curr['close'] < midpoint:
                                    continue  # price is in Discount — skip sell

                            triggered = True
                            entry_price = curr['close']
                            if atr:
                                sl = entry_price + (atr * 1.5)
                            else:
                                sl = ob['top'] + (entry_price * 0.001)
                            risk = sl - entry_price
                            if risk <= 0: continue
                            tp = entry_price - (risk * self.rr_ratio)

                    if triggered:
                        ob['mitigated'] = True
                        ob['mitigation_time'] = dt
                        risk_per_share = abs(entry_price - sl)
                        qty = int(self.risk_per_trade / risk_per_share) if risk_per_share > 0 else 0
                        if qty > 0:
                            active_trade = {
                                'symbol': symbol,
                                'type': ob['type'],
                                'entry_time': dt,
                                'entry_price': entry_price,
                                'sl': sl,
                                'tp': tp,
                                'quantity': qty,
                                'risk_per_share': risk_per_share,
                                'risk': risk_per_share * qty,
                                'outcome': 'OPEN',
                                'tsl_active': False
                            }
                            break

        # ── Finalize Symbol Results ───────────────────────────────────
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
                'avg_pnl': net_pnl / total
            })
            self.all_trades.extend(trades)
            print(f"Finished {symbol}: {total} trades, PnL: {net_pnl:.2f}")

    def run_all(self):
        start_time = time.time()
        for symbol in NIFTY50_SYMBOLS:
            try:
                self.run_backtest(symbol)
            except Exception as e:
                print(f"Error {symbol}: {e}")
        self.report()
        print(f"Total Backtest Time: {time.time() - start_time:.2f} seconds")

    def report(self):
        if not self.results_summary:
            print("No trades found.")
            return
        summary_df = pd.DataFrame(self.results_summary)
        print(f"\n{'='*50}\nSMC NIFTY 50 BACKTEST SUMMARY\nRisk: {self.risk_per_trade} | R:R: {self.rr_ratio} | Lookback: {self.lookback_days}d")
        print(f"Symbols: {len(self.results_summary)} | Trades: {len(self.all_trades)}")
        print(f"Total PnL: {summary_df['pnl'].sum():.2f} | Avg Win Rate: {summary_df['win_rate'].mean():.2f}%")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        pd.DataFrame(self.all_trades).to_csv(f"smc_nifty_backtest_{timestamp}.csv", index=False)
        print(f"Detailed trade log saved to smc_nifty_backtest_{timestamp}.csv")

if __name__ == "__main__":
    engine = SMCNiftyBacktestEngine(risk_per_trade=1000, rr_ratio=2.0, lookback_days=30)
    engine.run_all()
