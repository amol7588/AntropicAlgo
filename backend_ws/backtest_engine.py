import time
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
import fyers_config

class BacktestTradingEngine:
    def __init__(self, params: Dict[str, Any]):
        self.params = params
        self.symbol = params.get('symbol', 'NSE:NIFTY50-INDEX')
        self.resolution = str(params.get('resolution', '5'))
        self.quantity = int(params.get('quantity', 65))
        
        # Strategy Parameters
        self.target = float(params.get('target', 20))
        self.stop_loss = float(params.get('stop_loss', 40))
        self.avg_trigger = float(params.get('avg_trigger', 20))
        self.avg_sl = float(params.get('avg_sl', 20))
        self.enable_averaging = bool(params.get('enable_averaging', True))
        self.start_time_str = params.get('start_time', '09:15')
        self.end_time_str = params.get('end_time', '14:30')
        self.strike_offset = int(params.get('strike_offset', 100))
        
        # Risk Parameters
        self.max_loss_points = int(params.get('max_loss_points', 30))
        self.max_trade_limit = int(params.get('max_trade_limit', 2))
        self.enable_per_trade_max_loss = bool(params.get('enable_per_trade_max_loss', True))
        self.enable_daily_max_loss = bool(params.get('enable_daily_max_loss', True))
        self.delta = float(params.get('delta', 0.60))
        self.halt_scanning_when_open = bool(params.get('halt_scanning_when_open', True))  # Match live terminal default
        self.signal_buffer_mins = int(params.get('signal_buffer_mins', 10))

        # Internal State
        self.daily_realized_pnl = 0.0
        self.total_points = 0.0
        self.trades_today = 0
        self.is_daily_halted = False
        self.trade_log = []
        
        # Performance Metrics
        self.wins = 0
        self.losses = 0
        self.invested_cap = 0.0
        self.cash_pl = 0.0

    def _parse_time(self, ts):
        try:
            h, m = map(int, ts.split(':'))
            return h * 60 + m
        except: return 555

    def _calc_exit_for_trade(self, candles, entry_idx, entry_price, sig_type):
        """Forward-search from entry_idx+1 to find the exit bar for a trade."""
        target = (entry_price + self.target) if sig_type == 'bullish' else (entry_price - self.target)
        sl = (entry_price - self.stop_loss) if sig_type == 'bullish' else (entry_price + self.stop_loss)
        has_averaged = False
        actual_avg_price = None
        avg_time = None
        outcome, end_idx, profit_pts = None, len(candles) - 1, 0.0

        for k in range(entry_idx + 1, len(candles)):
            f = candles[k]
            if not has_averaged:
                # Check original target/SL first — before any averaging decision.
                # This ensures a bar that simultaneously hits the original target AND
                # the averaging trigger correctly exits at the original target (WIN/LOSS),
                # not at the post-averaging levels.
                if sig_type == 'bullish':
                    if f['high'] >= target:
                        outcome, end_idx, profit_pts = "WIN", k, self.target; break
                    if f['low'] <= sl:
                        outcome, end_idx, profit_pts = "LOSS", k, -self.stop_loss; break
                    # Original levels not hit — check averaging trigger
                    if self.enable_averaging and f['low'] <= (entry_price - self.avg_trigger):
                        avg_price = entry_price - self.avg_trigger
                        has_averaged, actual_avg_price = True, avg_price
                        avg_time = datetime.fromtimestamp(f['time']).strftime("%Y-%m-%d %H:%M:%S")
                        sl = avg_price - self.avg_sl
                        target = (entry_price + avg_price) / 2 + self.target
                        if f['low'] <= sl:
                            outcome, end_idx = "LOSS_AVG", k
                            profit_pts = (sl - entry_price) + (sl - actual_avg_price); break
                        if f['high'] >= target:
                            outcome, end_idx = "WIN_AVG", k
                            profit_pts = (target - entry_price) + (target - actual_avg_price); break
                else:  # bearish
                    if f['low'] <= target:
                        outcome, end_idx, profit_pts = "WIN", k, self.target; break
                    if f['high'] >= sl:
                        outcome, end_idx, profit_pts = "LOSS", k, -self.stop_loss; break
                    # Original levels not hit — check averaging trigger
                    if self.enable_averaging and f['high'] >= (entry_price + self.avg_trigger):
                        avg_price = entry_price + self.avg_trigger
                        has_averaged, actual_avg_price = True, avg_price
                        avg_time = datetime.fromtimestamp(f['time']).strftime("%Y-%m-%d %H:%M:%S")
                        sl = avg_price + self.avg_sl
                        target = (entry_price + avg_price) / 2 - self.target
                        if f['high'] >= sl:
                            outcome, end_idx = "LOSS_AVG", k
                            profit_pts = (entry_price - sl) + (actual_avg_price - sl); break
                        if f['low'] <= target:
                            outcome, end_idx = "WIN_AVG", k
                            profit_pts = (entry_price - target) + (actual_avg_price - target); break
            else:
                # Post-avg exit
                if sig_type == 'bullish':
                    if f['high'] >= target:
                        outcome, end_idx = "WIN_AVG", k
                        profit_pts = (target - entry_price) + (target - actual_avg_price); break
                    if f['low'] <= sl:
                        outcome, end_idx = "LOSS_AVG", k
                        profit_pts = (sl - entry_price) + (sl - actual_avg_price); break
                else:
                    if f['low'] <= target:
                        outcome, end_idx = "WIN_AVG", k
                        profit_pts = (entry_price - target) + (actual_avg_price - target); break
                    if f['high'] >= sl:
                        outcome, end_idx = "LOSS_AVG", k
                        profit_pts = (entry_price - sl) + (actual_avg_price - sl); break

        if not outcome:
            outcome = "ACTIVE_AVG" if has_averaged else "ACTIVE"
            last = candles[end_idx]
            if has_averaged and actual_avg_price:
                profit_pts = ((last['close'] - entry_price) + (last['close'] - actual_avg_price)) if sig_type == 'bullish' else ((entry_price - last['close']) + (actual_avg_price - last['close']))
            else:
                profit_pts = (last['close'] - entry_price) if sig_type == 'bullish' else (entry_price - last['close'])

        if outcome in ("ACTIVE", "ACTIVE_AVG"):
            exit_val = candles[end_idx]['close']
        elif "WIN" in outcome:
            exit_val = target
        else:  # LOSS
            exit_val = sl
        return outcome, end_idx, profit_pts, has_averaged, actual_avg_price, avg_time, exit_val, target, sl

    def _record_trade(self, entry_time_str, exit_time_str, sig_type, entry_price, exit_val,
                      outcome, profit_pts, has_averaged, actual_avg_price, avg_time,
                      final_target=None, final_sl=None):
        points = round(profit_pts * self.delta, 2)
        trade_pl_cash = round(points * self.quantity, 2)
        self.daily_realized_pnl += trade_pl_cash
        self.cash_pl += trade_pl_cash
        self.total_points += points
        if "WIN" in outcome: self.wins += 1
        elif "LOSS" in outcome: self.losses += 1

        invested = round(entry_price / 200, 2) * self.quantity
        if has_averaged:
            invested += (round(entry_price / 200, 2) * 0.8) * self.quantity
        self.invested_cap += invested

        # Use final (post-averaging) target/SL if provided, else use initial levels
        if final_target is None:
            final_target = (entry_price + self.target) if sig_type == 'bullish' else (entry_price - self.target)
        if final_sl is None:
            final_sl = (entry_price - self.stop_loss) if sig_type == 'bullish' else (entry_price + self.stop_loss)

        trade = {
            "entry_time": entry_time_str,
            "exit_time": exit_time_str,
            "type": sig_type,
            "entry": round(entry_price, 2),
            "exit": round(exit_val, 2),
            "option_entry": round(entry_price / 200, 2),
            "target": round(final_target, 2),
            "sl": round(final_sl, 2),
            "avg_price": round(actual_avg_price, 2) if actual_avg_price else None,
            "average_time": avg_time,
            "has_averaged": has_averaged,
            "outcome": outcome,
            "points": points,
            "cash_pl": trade_pl_cash
        }
        self.trade_log.append(trade)
        return trade_pl_cash

    def run(self, historical_candles: List[Dict[str, Any]]):
        m_open = self._parse_time(self.start_time_str)
        m_close = self._parse_time(self.end_time_str)
        bar_secs = int(self.resolution) * 60

        # 1. Pre-calculate Order Blocks
        order_blocks = []
        for i in range(1, len(historical_candles) - 4):
            c = historical_candles[i]
            is_strong, ob_type = False, ""
            for j in range(1, 4):
                next_c = historical_candles[i+j]
                body = abs(next_c['close'] - next_c['open'])
                prev_range = abs(historical_candles[i+j-1]['high'] - historical_candles[i+j-1]['low'])
                if next_c['close'] > next_c['open'] and body > prev_range * 1.2:
                    is_strong, ob_type = True, 'bullish'; break
                if next_c['close'] < next_c['open'] and body > prev_range * 1.2:
                    is_strong, ob_type = True, 'bearish'; break
            if is_strong:
                order_blocks.append({"time": c['time'], "high": c['high'], "low": c['low'], "type": ob_type})

        # 2. Pre-calculate FVG zones
        fvg_zones = []
        for idx in range(1, len(historical_candles) - 1):
            c1 = historical_candles[idx - 1]
            c2 = historical_candles[idx]
            c3 = historical_candles[idx + 1]
            if c1['low'] > c3['high']:
                fvg_zones.append({"time": c2['time'], "high": c1['low'], "low": c3['high'], "type": 'bullish'})
            elif c1['high'] < c3['low']:
                fvg_zones.append({"time": c2['time'], "high": c3['low'], "low": c1['high'], "type": 'bearish'})

        if self.halt_scanning_when_open:
            # ── HALT ON: bar-by-bar, one trade at a time ─────────────────────────
            current_day = None
            current_trade = None
            used_zone_times: set = set()
            i = 20

            while i < len(historical_candles):
                current = historical_candles[i]
                dt = datetime.fromtimestamp(current['time'])
                date_str = dt.strftime("%Y-%m-%d")
                time_min = dt.hour * 60 + dt.minute

                if current_day != date_str:
                    current_day = date_str
                    used_zone_times = set()
                    self.daily_realized_pnl = 0.0
                    self.trades_today = 0
                    self.is_daily_halted = False

                if time_min < m_open or time_min > m_close:
                    i += 1; continue
                if self.is_daily_halted:
                    i += 1; continue

                if not current_trade:
                    # Scan for new signal — OB first, then FVG fallback
                    found_entry = False
                    sig_type = None
                    triggered_zone_time = None
                    for ob in order_blocks:
                        if ob['time'] >= current['time'] or (current['time'] - ob['time']) > 50 * bar_secs:
                            continue
                        if (current['time'] - ob['time']) < self.signal_buffer_mins * 60:
                            continue
                        if ob['time'] in used_zone_times:
                            continue
                        triggered = False
                        if ob['type'] == 'bullish' and current['low'] <= ob['high'] and current['high'] >= ob['low']:
                            triggered, sig_type = True, 'bullish'
                        elif ob['type'] == 'bearish' and current['high'] >= ob['low'] and current['low'] <= ob['high']:
                            triggered, sig_type = True, 'bearish'
                        if triggered:
                            found_entry = True
                            triggered_zone_time = ob['time']
                            break
                    if not found_entry:
                        for fvg in fvg_zones:
                            if fvg['time'] >= current['time'] or (current['time'] - fvg['time']) > 50 * bar_secs:
                                continue
                            if (current['time'] - fvg['time']) < self.signal_buffer_mins * 60:
                                continue
                            if fvg['time'] in used_zone_times:
                                continue
                            triggered = False
                            if fvg['type'] == 'bullish' and current['low'] <= fvg['high'] and current['high'] >= fvg['low']:
                                triggered, sig_type = True, 'bullish'
                            elif fvg['type'] == 'bearish' and current['high'] >= fvg['low'] and current['low'] <= fvg['high']:
                                triggered, sig_type = True, 'bearish'
                            if triggered:
                                found_entry = True
                                triggered_zone_time = fvg['time']
                                break
                    if found_entry:
                        used_zone_times.add(triggered_zone_time)
                        entry_price = current['close']
                        current_trade = {
                            "entry_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                            "type": sig_type, "entry": entry_price,
                            "option_entry": round(entry_price / 200, 2),
                            "target": (entry_price + self.target) if sig_type == 'bullish' else (entry_price - self.target),
                            "sl": (entry_price - self.stop_loss) if sig_type == 'bullish' else (entry_price + self.stop_loss),
                            "has_averaged": False, "actual_avg_price": None, "outcome": "ACTIVE"
                        }
                        self.trades_today += 1
                    i += 1
                    continue

                # Manage open trade
                trade = current_trade
                high, low = current['high'], current['low']
                exit_price, outcome = None, None

                if trade['type'] == 'bullish':
                    if not trade['has_averaged']:
                        # Check original target/SL before averaging decision
                        if high >= trade['target']:
                            exit_price, outcome = trade['target'], "WIN"
                        elif low <= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS"
                        elif self.enable_averaging:
                            ap = trade['entry'] - self.avg_trigger
                            if low <= ap:
                                avg_entry = (trade['entry'] + ap) / 2
                                trade['has_averaged'], trade['actual_avg_price'] = True, ap
                                trade['sl'] = ap - self.avg_sl
                                trade['target'] = avg_entry + self.target
                                if high >= trade['target']:
                                    exit_price, outcome = trade['target'], "WIN_AVG"
                                elif low <= trade['sl']:
                                    exit_price, outcome = trade['sl'], "LOSS_AVG"
                    else:
                        if high >= trade['target']:
                            exit_price, outcome = trade['target'], "WIN_AVG"
                        elif low <= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS_AVG"
                else:
                    if not trade['has_averaged']:
                        # Check original target/SL before averaging decision
                        if low <= trade['target']:
                            exit_price, outcome = trade['target'], "WIN"
                        elif high >= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS"
                        elif self.enable_averaging:
                            ap = trade['entry'] + self.avg_trigger
                            if high >= ap:
                                avg_entry = (trade['entry'] + ap) / 2
                                trade['has_averaged'], trade['actual_avg_price'] = True, ap
                                trade['sl'] = ap + self.avg_sl
                                trade['target'] = avg_entry - self.target
                                if low <= trade['target']:
                                    exit_price, outcome = trade['target'], "WIN_AVG"
                                elif high >= trade['sl']:
                                    exit_price, outcome = trade['sl'], "LOSS_AVG"
                    else:
                        if low <= trade['target']:
                            exit_price, outcome = trade['target'], "WIN_AVG"
                        elif high >= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS_AVG"

                if outcome:
                    has_avg = trade['has_averaged']
                    if has_avg:
                        pts = ((exit_price - trade['entry']) + (exit_price - trade['actual_avg_price'])) if trade['type'] == 'bullish' else ((trade['entry'] - exit_price) + (trade['actual_avg_price'] - exit_price))
                    else:
                        pts = (exit_price - trade['entry']) if trade['type'] == 'bullish' else (trade['entry'] - exit_price)
                    self._record_trade(
                        trade['entry_time'], dt.strftime("%Y-%m-%d %H:%M:%S"),
                        trade['type'], trade['entry'], exit_price,
                        outcome, pts, has_avg, trade.get('actual_avg_price'), None,
                        final_target=trade['target'], final_sl=trade['sl']
                    )
                    current_trade = None
                    if self.enable_daily_max_loss:
                        ml = self.max_loss_points * self.quantity * self.max_trade_limit
                        if self.daily_realized_pnl < 0 and abs(self.daily_realized_pnl) >= ml:
                            self.is_daily_halted = True
                else:
                    trade["exit"] = round(current["close"], 2)
                    trade["exit_time"] = dt.strftime("%Y-%m-%d %H:%M:%S")
                    trade["outcome"] = "ACTIVE_AVG" if trade.get("has_averaged") else "ACTIVE"

                i += 1
            
            # Record the last held trade if still open
            if current_trade:
                # Calculate unsettled points
                cur_exit = current_trade.get('exit', current_trade['entry'])
                if current_trade['has_averaged']:
                    pts = ((cur_exit - current_trade['entry']) + (cur_exit - current_trade['actual_avg_price'])) if current_trade['type'] == 'bullish' else ((current_trade['entry'] - cur_exit) + (current_trade['actual_avg_price'] - cur_exit))
                else:
                    pts = (cur_exit - current_trade['entry']) if current_trade['type'] == 'bullish' else (current_trade['entry'] - cur_exit)

                self._record_trade(
                    current_trade['entry_time'], current_trade.get('exit_time', '-'),
                    current_trade['type'], current_trade['entry'], cur_exit,
                    current_trade['outcome'], pts, current_trade['has_averaged'],
                    current_trade.get('actual_avg_price'), None,
                    final_target=current_trade['target'], final_sl=current_trade['sl']
                )

        else:
            # ── HALT OFF: per-OB forward-search ─────────────────────────────────
            # Each OB that touches a candle gets its own independent trade with
            # a forward-search for exit. This naturally produces MORE signals
            # because signals overlapping in time are all captured.
            current_day = None
            i = 20

            while i < len(historical_candles):
                current = historical_candles[i]
                dt = datetime.fromtimestamp(current['time'])
                date_str = dt.strftime("%Y-%m-%d")
                time_min = dt.hour * 60 + dt.minute

                if current_day != date_str:
                    current_day = date_str
                    self.daily_realized_pnl = 0.0
                    self.trades_today = 0
                    self.is_daily_halted = False

                if time_min < m_open or time_min > m_close:
                    i += 1; continue
                if self.is_daily_halted:
                    i += 1; continue

                trade_found = False
                for ob in order_blocks:
                    if ob['time'] >= current['time'] or (current['time'] - ob['time']) > 50 * bar_secs:
                        continue
                    if (current['time'] - ob['time']) < self.signal_buffer_mins * 60:
                        continue

                    triggered = False
                    if ob['type'] == 'bullish' and current['low'] <= ob['high'] and current['high'] >= ob['low']:
                        triggered, sig_type = True, 'bullish'
                    elif ob['type'] == 'bearish' and current['high'] >= ob['low'] and current['low'] <= ob['high']:
                        triggered, sig_type = True, 'bearish'

                    if triggered:
                        entry_price = current['close']
                        entry_time_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                        (outcome, end_idx, profit_pts, has_averaged,
                         actual_avg_price, avg_time, exit_price, final_target, final_sl) = self._calc_exit_for_trade(
                            historical_candles, i, entry_price, sig_type)

                        exit_dt = datetime.fromtimestamp(historical_candles[end_idx]['time'])
                        exit_time_str = exit_dt.strftime("%Y-%m-%d %H:%M:%S")

                        self._record_trade(
                            entry_time_str, exit_time_str, sig_type, entry_price, exit_price,
                            outcome, profit_pts, has_averaged, actual_avg_price, avg_time,
                            final_target=final_target, final_sl=final_sl
                        )
                        self.trades_today += 1
                        trade_found = True

                        if self.enable_daily_max_loss:
                            ml = self.max_loss_points * self.quantity * self.max_trade_limit
                            if self.daily_realized_pnl < 0 and abs(self.daily_realized_pnl) >= ml:
                                self.is_daily_halted = True
                                break

                # FVG scan (only if no OB triggered on this bar)
                if not trade_found and not self.is_daily_halted:
                    for fvg in fvg_zones:
                        if fvg['time'] >= current['time'] or (current['time'] - fvg['time']) > 50 * bar_secs:
                            continue
                        if (current['time'] - fvg['time']) < self.signal_buffer_mins * 60:
                            continue

                        triggered = False
                        if fvg['type'] == 'bullish' and current['low'] <= fvg['high'] and current['high'] >= fvg['low']:
                            triggered, sig_type = True, 'bullish'
                        elif fvg['type'] == 'bearish' and current['high'] >= fvg['low'] and current['low'] <= fvg['high']:
                            triggered, sig_type = True, 'bearish'

                        if triggered:
                            entry_price = current['close']
                            entry_time_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                            (outcome, end_idx, profit_pts, has_averaged,
                             actual_avg_price, avg_time, exit_price, final_target, final_sl) = self._calc_exit_for_trade(
                                historical_candles, i, entry_price, sig_type)

                            exit_dt = datetime.fromtimestamp(historical_candles[end_idx]['time'])
                            exit_time_str = exit_dt.strftime("%Y-%m-%d %H:%M:%S")

                            self._record_trade(
                                entry_time_str, exit_time_str, sig_type, entry_price, exit_price,
                                outcome, profit_pts, has_averaged, actual_avg_price, avg_time,
                                final_target=final_target, final_sl=final_sl
                            )
                            self.trades_today += 1

                            if self.enable_daily_max_loss:
                                ml = self.max_loss_points * self.quantity * self.max_trade_limit
                                if self.daily_realized_pnl < 0 and abs(self.daily_realized_pnl) >= ml:
                                    self.is_daily_halted = True
                                    break

                i += 1  # Always advance one bar at a time in halt-off mode

        # Calculate final performance
        total_trades = len(self.trade_log)
        win_rate = round((self.wins / total_trades * 100) if total_trades > 0 else 0, 2)
        roi = round((self.cash_pl / self.invested_cap * 100) if self.invested_cap > 0 else 0, 2)
        avg_per_trade = round(self.total_points / total_trades, 2) if total_trades > 0 else 0
        
        return {
            "performance": {
                "total_trades": total_trades,
                "wins": self.wins,
                "losses": self.losses,
                "win_rate": win_rate,
                "total_points": round(self.total_points, 2),
                "cash_pl": round(self.cash_pl, 2),
                "invested": round(self.invested_cap, 2),
                "roi": roi,
                "avg_per_trade": avg_per_trade
            },
            "trade_log": list(reversed(self.trade_log))
        }
