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
                 trailing_sl: bool = True,
                 sl_pct: float = 0.7,
                 momentum_threshold: float = 0.3,
                 max_trades_per_day: int = 1,
                 eod_exit_time: int = 915):
        """
        sl_pct             : stop-loss distance as % of entry price (default 0.7 %)
        momentum_threshold : min sector momentum % to qualify for scan (default 0.3 %)
        max_trades_per_day : cap on trades per calendar day (default 1)
        eod_exit_time      : HH*60+MM to force-close open positions (default 915 = 15:15)
        trailing_sl        : activate trailing stop-loss that locks in profit as price moves
        """
        self.lookback_days       = lookback_days
        self.risk_per_trade      = risk_per_trade
        self.rr_ratio            = rr_ratio
        self.resolution          = str(resolution)
        self.rsi_period          = int(rsi_period)
        self.trailing_sl         = trailing_sl
        self.sl_pct              = sl_pct / 100.0        # store as fraction
        self.momentum_threshold  = momentum_threshold
        self.max_trades_per_day  = max_trades_per_day
        self.eod_exit_time       = eod_exit_time

        try:
            self.fyers = fyers_config.get_fyers_session()
        except Exception:
            fyers_config.load_persisted_session()
            self.fyers = fyers_config.fyers_session

        self.history_cache    = {}
        self.all_stock_symbols = list(set(
            [s for info in SECTOR_MAPPING.values() for s in info["stocks"]]
        ))

    # ──────────────────────────────────────────────────────────────────────────
    # Data fetch
    # ──────────────────────────────────────────────────────────────────────────

    def fetch_history(self, symbol: str) -> Optional[pd.DataFrame]:
        """Fetch and cache OHLCV + indicators for one symbol."""
        if not symbol:
            return None
        if symbol in self.history_cache:
            return self.history_cache[symbol]

        try:
            to_date   = datetime.now()
            from_date = to_date - timedelta(days=self.lookback_days + 35)  # warmup buffer

            data = {
                "symbol":     symbol,
                "resolution": self.resolution,
                "date_format": "1",
                "range_from": from_date.strftime("%Y-%m-%d"),
                "range_to":   to_date.strftime("%Y-%m-%d"),
                "cont_flag":  "1",
            }

            response = self.fyers.history(data=data)

            # Single retry on rate-limit
            if response and response.get('s') != 'ok':
                code = response.get('code', 0)
                msg  = str(response.get('message', ''))
                if code == -300 or 'Too many' in msg:
                    py_time.sleep(1)
                    response = self.fyers.history(data=data)

            if not (response and response.get('s') == 'ok'):
                return None

            candles = response.get('candles', [])
            if not candles:
                return None

            df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['datetime'] = pd.to_datetime(df['timestamp'], unit='s') + pd.Timedelta(hours=5, minutes=30)
            df['date']     = df['datetime'].dt.date

            # ── VWAP (resets each day) ────────────────────────────────────────
            df['tp']      = (df['high'] + df['low'] + df['close']) / 3
            df['tpv']     = df['tp'] * df['volume']
            df['cum_tpv'] = df.groupby('date')['tpv'].cumsum()
            df['cum_vol'] = df.groupby('date')['volume'].cumsum()
            df['vwap']    = (df['cum_tpv'] / df['cum_vol'].replace(0, np.nan)).fillna(0)

            # ── RSI (EWM Wilder) ──────────────────────────────────────────────
            delta    = df['close'].diff()
            gain     = delta.where(delta > 0, 0.0)
            loss     = -delta.where(delta < 0, 0.0)
            avg_gain = gain.ewm(com=self.rsi_period - 1, min_periods=self.rsi_period).mean()
            avg_loss = loss.ewm(com=self.rsi_period - 1, min_periods=self.rsi_period).mean()
            rs       = (avg_gain / avg_loss.replace(0, np.nan)).fillna(0)
            df['rsi'] = (100 - (100 / (1 + rs))).fillna(0)

            # ── Intraday momentum (from day open) ─────────────────────────────
            day_open_map       = df.groupby('date')['open'].first().to_dict()
            df['day_open']     = df['date'].map(day_open_map)
            df['momentum_pct'] = (
                (df['close'] - df['day_open']) / df['day_open'].replace(0, np.nan) * 100
            ).fillna(0)

            # ── Volume ratio (bar vol / avg daily vol last 10 bars) ───────────
            df['vol_ma']    = df['volume'].rolling(10, min_periods=1).mean()
            df['vol_ratio'] = (df['volume'] / df['vol_ma'].replace(0, np.nan)).fillna(1)

            self.history_cache[symbol] = df
            return df

        except Exception as e:
            print(f"!!! FETCH FAIL [{symbol}]: {e}")
            traceback.print_exc()
        return None

    # ──────────────────────────────────────────────────────────────────────────
    # Core run
    # ──────────────────────────────────────────────────────────────────────────

    def run(self) -> Dict[str, Any]:
        if not self.fyers:
            return {"success": False, "message": "Fyers session unavailable. Please re-login."}

        # 1. Concurrent fetch ─────────────────────────────────────────────────
        index_symbols = [info["index"] for info in SECTOR_MAPPING.values()]
        all_to_fetch  = list(set(
            index_symbols + ["NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX"] + self.all_stock_symbols
        ))

        try:
            with ThreadPoolExecutor(max_workers=8) as executor:
                list(executor.map(self.fetch_history, all_to_fetch))
        except Exception as e:
            return {"success": False, "message": f"Data fetch failed: {e}"}

        # 2. Timeline ─────────────────────────────────────────────────────────
        nifty_df = self.history_cache.get("NSE:NIFTY50-INDEX") or \
                   self.history_cache.get("NSE:NIFTYBANK-INDEX")
        if nifty_df is None or nifty_df.empty:
            return {"success": False, "message": "Timeline unavailable (Nifty 50/Bank). Refresh login."}

        all_dates  = sorted(nifty_df['date'].unique())
        test_dates = all_dates[-self.lookback_days:] if len(all_dates) >= self.lookback_days else all_dates

        trades        = []
        equity_curve  = [0.0]     # cumulative PnL per closed trade
        sector_stats  = {}        # per-sector win/loss counts

        for date in test_dates:
            # per-day sector index slice
            day_indices = {}
            for name, info in SECTOR_MAPPING.items():
                idx_sym = info["index"]
                if idx_sym in self.history_cache:
                    df_idx = self.history_cache[idx_sym]
                    day_indices[name] = df_idx[df_idx['date'] == date]

            day_slots   = nifty_df[nifty_df['date'] == date].sort_values('datetime')
            active_trade = None
            trades_today = 0

            for _, slot in day_slots.iterrows():
                ts       = slot['datetime']
                time_val = ts.hour * 60 + ts.minute

                # ── A. Manage active position ─────────────────────────────────
                if active_trade:
                    stock_df = self.history_cache.get(active_trade['symbol'])
                    closed   = False

                    if stock_df is not None:
                        cand_bar = stock_df[stock_df['datetime'] == ts]
                        if not cand_bar.empty:
                            cand       = cand_bar.iloc[0]
                            exit_price = None
                            outcome    = None

                            if active_trade['type'] == 'bullish':
                                if cand['high'] >= active_trade['tp']:
                                    exit_price, outcome = active_trade['tp'], 'WIN'
                                elif cand['low'] <= active_trade['sl']:
                                    exit_price, outcome = active_trade['sl'], 'LOSS'
                                elif time_val >= self.eod_exit_time:
                                    exit_price, outcome = cand['close'], 'EOD-EXIT'
                                elif self.trailing_sl and outcome is None:
                                    # Trail SL up when price moves in favour
                                    new_sl = round(cand['close'] - (active_trade['entry_price'] * self.sl_pct), 2)
                                    if new_sl > active_trade['sl']:
                                        active_trade['sl'] = new_sl
                            else:  # bearish
                                if cand['low'] <= active_trade['tp']:
                                    exit_price, outcome = active_trade['tp'], 'WIN'
                                elif cand['high'] >= active_trade['sl']:
                                    exit_price, outcome = active_trade['sl'], 'LOSS'
                                elif time_val >= self.eod_exit_time:
                                    exit_price, outcome = cand['close'], 'EOD-EXIT'
                                elif self.trailing_sl and outcome is None:
                                    new_sl = round(cand['close'] + (active_trade['entry_price'] * self.sl_pct), 2)
                                    if new_sl < active_trade['sl']:
                                        active_trade['sl'] = new_sl

                            if outcome:
                                closed = True
                                self._close_trade(active_trade, exit_price, outcome, ts, trades, equity_curve, sector_stats)
                                active_trade = None

                    elif time_val >= self.eod_exit_time:
                        # Stock data unavailable — force close at last known nifty close as proxy
                        closed = True
                        self._close_trade(active_trade, active_trade['entry_price'],
                                          'EOD-EXIT', ts, trades, equity_curve, sector_stats)
                        active_trade = None

                    if not closed:
                        continue   # still managing — skip entry scan

                # ── B. Entry scan (9:30 AM – 2:30 PM, within trade cap) ───────
                if time_val < 570 or time_val > 870:
                    continue
                if trades_today >= self.max_trades_per_day:
                    continue

                # Rank sectors by momentum
                sector_scores = []
                for name, i_df in day_indices.items():
                    bar = i_df[i_df['datetime'] == ts]
                    if not bar.empty:
                        sector_scores.append({
                            "name":     name,
                            "momentum": bar.iloc[0]['momentum_pct'],
                        })

                if not sector_scores:
                    continue

                ranked = sorted(sector_scores, key=lambda x: x["momentum"], reverse=True)

                # Build candidate directions from top/bottom sector
                target_cfgs = []
                if ranked[0]['momentum']  >  self.momentum_threshold:
                    target_cfgs.append({"name": ranked[0]['name'],  "dir": "bullish", "sector_mom": ranked[0]['momentum']})
                if ranked[-1]['momentum'] < -self.momentum_threshold:
                    target_cfgs.append({"name": ranked[-1]['name'], "dir": "bearish", "sector_mom": ranked[-1]['momentum']})

                candidates = []
                for cfg in target_cfgs:
                    stock_list = SECTOR_MAPPING[cfg["name"]]["stocks"]
                    for sym in stock_list:
                        s_df = self.history_cache.get(sym)
                        if s_df is None:
                            continue
                        s_bar_list = s_df[s_df['datetime'] == ts]
                        if s_bar_list.empty:
                            continue
                        s_bar = s_bar_list.iloc[0]

                        if cfg["dir"] == "bullish":
                            aligned = (
                                s_bar['close'] > s_bar['day_open'] and
                                s_bar['close'] > s_bar['vwap']     and
                                s_bar['rsi']   > 50                and
                                s_bar['vol_ratio'] >= 1.0            # volume above average
                            )
                            if aligned:
                                # Score = stock momentum + sector momentum + RSI strength + vol
                                score = (s_bar['momentum_pct'] +
                                         cfg["sector_mom"] +
                                         (s_bar['rsi'] - 50) * 0.1 +
                                         s_bar['vol_ratio'] * 0.1)
                                candidates.append({
                                    "symbol": sym, "sector": cfg["name"],
                                    "type": "bullish", "score": score, "bar": s_bar,
                                })
                        else:  # bearish
                            aligned = (
                                s_bar['close'] < s_bar['day_open'] and
                                s_bar['close'] < s_bar['vwap']     and
                                s_bar['rsi']   < 50                and
                                s_bar['vol_ratio'] >= 1.0
                            )
                            if aligned:
                                score = (abs(s_bar['momentum_pct']) +
                                         abs(cfg["sector_mom"]) +
                                         (50 - s_bar['rsi']) * 0.1 +
                                         s_bar['vol_ratio'] * 0.1)
                                candidates.append({
                                    "symbol": sym, "sector": cfg["name"],
                                    "type": "bearish", "score": score, "bar": s_bar,
                                })

                if not candidates:
                    continue

                best    = sorted(candidates, key=lambda x: x["score"], reverse=True)[0]
                ep      = float(best['bar']['close'])
                sl_dist = ep * self.sl_pct
                if sl_dist <= 0:
                    continue

                qty = max(1, int(self.risk_per_trade / sl_dist))

                active_trade = {
                    "symbol":       best['symbol'],
                    "sector":       best['sector'],
                    "type":         best['type'],
                    "entry_time":   ts.strftime("%Y-%m-%d %H:%M"),
                    "entry_price":  ep,
                    "sl":  round(ep - sl_dist if best['type'] == 'bullish' else ep + sl_dist, 2),
                    "tp":  round(ep + sl_dist * self.rr_ratio if best['type'] == 'bullish' else ep - sl_dist * self.rr_ratio, 2),
                    "quantity":     qty,
                    "outcome":      "OPEN",
                }
                trades_today += 1

            # End of day — close any still-open trade at last bar's close
            if active_trade:
                last_bars = day_slots.tail(1)
                if not last_bars.empty:
                    last_ts    = last_bars.iloc[0]['datetime']
                    last_close = last_bars.iloc[0]['close']
                    self._close_trade(active_trade, last_close, 'EOD-EXIT',
                                      last_ts, trades, equity_curve, sector_stats)
                active_trade = None

        # 3. Results ──────────────────────────────────────────────────────────
        if not trades:
            return {"success": False, "message": "No trades matched strategy criteria."}

        return {
            "success":    True,
            "summary":    self._build_summary(trades, equity_curve, sector_stats),
            "trade_log":  list(reversed(trades)),
        }

    # ──────────────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────────────

    def _close_trade(self, trade: dict, exit_price: float, outcome: str,
                     ts, trades: list, equity_curve: list, sector_stats: dict):
        ep  = trade['entry_price']
        xp  = exit_price
        qty = trade['quantity']

        gross   = qty * (xp - ep) if trade['type'] == 'bullish' else qty * (ep - xp)
        charges = qty * (ep + xp) * 0.0005
        net_pnl = round(gross - charges, 2)

        finalized = {
            "symbol":       trade['symbol'],
            "sector":       trade.get('sector', ''),
            "type":         trade['type'],
            "entry_time":   trade['entry_time'],
            "entry_price":  round(ep, 2),
            "exit_time":    ts.strftime("%Y-%m-%d %H:%M"),
            "exit_price":   round(xp, 2),
            "sl":           trade['sl'],
            "tp":           trade['tp'],
            "quantity":     qty,
            "outcome":      outcome,
            "pnl":          net_pnl,
            "charges":      round(charges, 2),
        }
        trades.append(finalized)

        # Equity curve
        equity_curve.append(equity_curve[-1] + net_pnl)

        # Per-sector stats
        sec = trade.get('sector', 'Unknown')
        if sec not in sector_stats:
            sector_stats[sec] = {"wins": 0, "losses": 0, "pnl": 0.0}
        if outcome == 'WIN':
            sector_stats[sec]['wins']   += 1
        elif outcome == 'LOSS':
            sector_stats[sec]['losses'] += 1
        sector_stats[sec]['pnl'] = round(sector_stats[sec]['pnl'] + net_pnl, 2)

    def _build_summary(self, trades: list, equity_curve: list,
                       sector_stats: dict) -> dict:
        total      = len(trades)
        wins       = sum(1 for t in trades if t['outcome'] == 'WIN')
        losses     = sum(1 for t in trades if t['outcome'] == 'LOSS')
        eod_exits  = sum(1 for t in trades if t['outcome'] == 'EOD-EXIT')
        total_pnl  = sum(t['pnl']  for t in trades)
        gross_wins = sum(t['pnl']  for t in trades if t['outcome'] == 'WIN')
        gross_loss = sum(t['pnl']  for t in trades if t['outcome'] == 'LOSS')

        # Profit factor
        profit_factor = (
            round(gross_wins / abs(gross_loss), 2) if gross_loss != 0 else float('inf')
        )

        # Max drawdown from equity curve
        peak = equity_curve[0]
        max_dd = 0.0
        for val in equity_curve:
            if val > peak:
                peak = val
            dd = peak - val
            if dd > max_dd:
                max_dd = dd

        # Consecutive losses
        max_consec_loss = 0
        cur_consec      = 0
        for t in trades:
            if t['outcome'] == 'LOSS':
                cur_consec += 1
                max_consec_loss = max(max_consec_loss, cur_consec)
            else:
                cur_consec = 0

        # Per-sector summary
        sector_summary = {
            sec: {
                "wins":     v['wins'],
                "losses":   v['losses'],
                "pnl":      v['pnl'],
                "win_rate": round(v['wins'] / max(v['wins'] + v['losses'], 1) * 100, 1),
            }
            for sec, v in sector_stats.items()
        }

        return {
            "total_trades":    total,
            "wins":            wins,
            "losses":          losses,
            "eod_exits":       eod_exits,
            "win_rate":        round(wins / total * 100, 2) if total else 0,
            "net_pnl":         round(total_pnl, 2),
            "avg_pnl":         round(total_pnl / total, 2) if total else 0,
            "gross_wins":      round(gross_wins, 2),
            "gross_loss":      round(gross_loss, 2),
            "profit_factor":   profit_factor,
            "max_drawdown":    round(max_dd, 2),
            "max_consec_loss": max_consec_loss,
            "sector_breakdown": sector_summary,
        }
