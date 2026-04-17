"""
LiveTradingEngineV3
====================
Runs the IDENTICAL bar-by-bar loop as BacktestTradingEngine (halt_scanning_when_open=True)
and places real broker orders at each event point.

Architecture:
  - No signal oracle (no check_live_signal calls)
  - No handled_signals / signal_states / ignored_signals complexity
  - current_trade is the single source of truth (like backtest's current_trade)
  - processed_bar_times ensures each closed bar is processed exactly once
  - Intra-candle synthetic bar used for averaging / target / SL checks between closes
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional

import fyers_config
import email_utils
import whatsapp_utils
import trade_journal
import logger_utils

# Singleton
_engine_instance_v3 = None
_engine_lock_v3 = threading.Lock()


class LiveTradingEngineV3:

    # ──────────────────────────────────────────────────────────────────────────
    # Init
    # ──────────────────────────────────────────────────────────────────────────

    def __init__(self, app_context=None):
        self.app_context = app_context

        # ── Engine lifecycle ───────────────────────────────────────────────────
        self.is_live = False
        self.is_daily_halted = False
        self.is_day_done = False
        self.is_scanning = False
        self.auto_trade_enabled = True
        self._pulse_lock = threading.Lock()  # prevents concurrent pulse execution

        # ── Simulation mode ────────────────────────────────────────────────────
        # When True, no real broker orders are placed.  The engine runs the full
        # bar-by-bar loop and logs every event as if it were live, but all order
        # calls are simulated locally so nothing touches the broker.
        self.simulation_mode: bool = False

        self._stop_event = threading.Event()
        self._state_lock = threading.RLock()   # required by logger_utils.UIHandler
        self.executor = ThreadPoolExecutor(max_workers=1)

        # ── Display / UI ───────────────────────────────────────────────────────
        self.monitor_start_time = "-"
        self.last_update_time = "-"
        self.status_message = "Ready for Live SMC Trading (V3)..."
        self.process_logs: list = []

        # ── Market data ────────────────────────────────────────────────────────
        self.live_spot_price: float = 0.0
        self.live_positions: list = []
        self.order_history: list = []
        self._all_positions: list = []

        # ── Strategy state — mirrors backtest's current_trade ──────────────────
        self.current_trade: Optional[dict] = None
        # current_signal is an alias so the UI/status endpoint sees the same field name as V1
        self.current_signal: Optional[dict] = None

        # ── Candle engine state ────────────────────────────────────────────────
        self.order_blocks: list = []                   # rebuilt on each boundary fetch
        self.fvg_zones: list = []                      # Fair Value Gaps rebuilt on each boundary fetch
        self.processed_bar_times: set = set()          # closed bar timestamps already processed
        self._last_history_candles: list = []          # raw closed candles from last fetch
        self._last_scanned_candle_time: float = 0.0   # last boundary timestamp we processed
        self.session_day_str: str = ""                 # "YYYY-MM-DD" — detect new trading day
        self._market_open_reset_done: bool = False     # 09:15 reset guard

        # ── Intra-candle running extremes (same fix as V1) ─────────────────────
        self._intra_candle_slot: int = 0
        self._intra_candle_high: float = 0.0
        self._intra_candle_low: float = float('inf')
        self._has_received_tick: bool = False

        # ── Session / P&L ──────────────────────────────────────────────────────
        self.session_start_timestamp: float = 0.0
        self.daily_realized_pnl: float = 0.0
        self.trades_today: int = 0
        self.signal_history: list = []                 # completed + active trades for UI
        self.duration_alerts_sent: set = set()

        # ── Risk settings (filled in start_session) ────────────────────────────
        self.params: dict = {}
        self.max_loss_points: int = 30
        self.max_daily_loss_amount: float = 9_999_999
        self.max_trade_limit: int = 2                  # kept for amount calculation only
        self.enable_per_trade_max_loss: bool = True
        self.enable_daily_max_loss: bool = True
        self.enable_averaging: bool = True
        self.target: float = 30.0
        self.stop_loss: float = 40.0
        self.avg_trigger: float = 20.0
        self.avg_sl: float = 20.0
        self.delta: float = 0.60
        self.post_trade_cooldown_mins: int = 10
        self._post_trade_halt_until: float = 0.0

        # ── Zone consumption — one-touch-per-zone-per-day ─────────────────────
        # OBs/FVGs are rebuilt from scratch on every candle boundary, so we track
        # consumed zone timestamps in a persistent set rather than relying on a
        # "used" flag on the zone dict (which gets discarded on each rebuild).
        self._used_zone_times: set = set()

        # ── Risk trigger flags ─────────────────────────────────────────────────
        self.max_loss_triggered: bool = False
        self.daily_loss_triggered: bool = False
        self._last_entry_placed_time: float = 0.0

        # ── Logger ────────────────────────────────────────────────────────────
        self.logger = logger_utils.setup_logger("LiveEngineV3", engine=self)
        logger_utils.set_ui_engine(self)

    # ──────────────────────────────────────────────────────────────────────────
    # Logging
    # ──────────────────────────────────────────────────────────────────────────

    def log(self, msg: str, level: str = "INFO"):
        if level == "INFO":
            self.logger.info(msg)
        elif level == "ERROR":
            self.logger.error(msg)
        elif level == "WARNING":
            self.logger.warning(msg)
        elif level == "CRITICAL":
            self.logger.critical(msg)

    # ──────────────────────────────────────────────────────────────────────────
    # Session lifecycle
    # ──────────────────────────────────────────────────────────────────────────

    def start_session(self, params: dict) -> bool:
        if self.is_daily_halted:
            self.status_message = "🚫 Daily limit reached. Reset guard to trade again."
            return False
        if self.is_day_done:
            self.status_message = "🚫 Trading day is already over. Reset the Daily Guard to trade again."
            return False

        self.params = params
        self.is_live = True
        self.session_start_timestamp = time.time()
        self.monitor_start_time = datetime.now().strftime("%I:%M:%S %p")
        self.status_message = "Live Terminal Active (V3) — Monitoring SMC signals..."

        # Strategy params
        self.target        = float(params.get('target', 30))
        self.stop_loss     = float(params.get('stop_loss', 40))
        self.avg_trigger   = float(params.get('avg_trigger', 20))
        self.avg_sl        = float(params.get('avg_sl', 20))
        self.enable_averaging = bool(params.get('enable_averaging', True))
        self.post_trade_cooldown_mins = int(params.get('post_trade_cooldown_mins', 10))
        self.delta         = float(params.get('delta', 0.60))
        self.simulation_mode = bool(params.get('simulation_mode', False))

        # Risk params
        self.max_loss_points        = int(params.get('max_loss_points', 30))
        self.max_trade_limit        = int(params.get('max_trade_limit', 2))
        self.enable_per_trade_max_loss = bool(params.get('enable_per_trade_max_loss', True))
        self.enable_daily_max_loss     = bool(params.get('enable_daily_max_loss', True))
        qty = params.get('quantity', 65)
        self.max_daily_loss_amount = (qty * self.max_loss_points) * self.max_trade_limit

        # Reset trigger flags
        self.max_loss_triggered = False
        self.daily_loss_triggered = False
        self._stop_event.clear()
        self.session_day_str = datetime.now().strftime("%Y-%m-%d")

        mode_tag = "[SIM]" if self.simulation_mode else "[LIVE]"
        self.log(f"🟢 {mode_tag} [V3] Terminal Started")
        if self.simulation_mode:
            self.log("🧪 [SIM] Simulation mode ON — no real orders will be placed.")
            self.status_message = "Live Terminal Active (V3) — SIMULATION MODE (no real orders)"
        self.log(f"⚙️ Config — Target:{self.target} | SL:{self.stop_loss} | AvgTrigger:{self.avg_trigger} | MaxLoss:{self.max_loss_points}pts")

        # ── Bootstrap candles + OBs ───────────────────────────────────────────
        target_symbol = params.get('symbol', 'NSE:NIFTY50-INDEX')
        fyers_session = None
        try:
            fyers_session = fyers_config.get_fyers_session()
        except Exception as e:
            self.log(f"❌ Could not create Fyers session: {e}")

        if fyers_session:
            # Fetch initial LTP
            try:
                quote_res = fyers_session.quotes({"symbols": target_symbol})
                if quote_res.get('s') == 'ok' and quote_res.get('d'):
                    ltp = float(quote_res['d'][0]['v'].get('lp', 0))
                    if ltp > 0:
                        self.live_spot_price = ltp
                        self.log(f"💰 Initial price: {ltp}")
            except Exception as e:
                self.log(f"⚠️ Could not fetch initial LTP: {e}")

            # Fetch 7-day historical candles
            try:
                now = datetime.now()
                date_from = (now - timedelta(days=7)).strftime("%Y-%m-%d")
                date_to = now.strftime("%Y-%m-%d")
                res = fyers_session.history(data={
                    "symbol": target_symbol,
                    "resolution": str(params.get('resolution', '5')),
                    "date_format": 1,
                    "range_from": date_from,
                    "range_to": date_to,
                    "cont_flag": 1
                })
                if res.get('s') == 'ok':
                    candles = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]}
                               for c in res.get('candles', [])]
                    self._last_history_candles = candles
                    self._compute_order_blocks(candles)   # also calls _compute_fvgs internally
                    self.log(f"📊 Bootstrapped {len(candles)} candles, {len(self.order_blocks)} OBs, {len(self.fvg_zones)} FVGs detected.")
                else:
                    self.log(f"⚠️ History bootstrap failed: {res.get('message')}")
            except Exception as e:
                self.log(f"⚠️ Exception during candle bootstrap: {e}")

            # Bootstrap open positions (cold-start recovery)
            self._bootstrap_open_positions(fyers_session)
        else:
            self.log("⚠️ Skipping bootstrap — Fyers session unavailable.")

        return True

    def stop_session(self, reason: str = None):
        if not self.is_live:
            return
        self.is_live = False
        self._stop_event.set()
        if reason and 'trading day over' in reason.lower():
            self.is_day_done = True
        self.status_message = reason if reason else "Live Terminal Stopped."
        self.log(f"🔴 [V3] Terminal Stopped{(' — ' + reason) if reason else ''}")

    def reset_daily_guard(self):
        self.daily_loss_triggered = False
        self.is_daily_halted = False
        self.is_day_done = False
        self.daily_realized_pnl = 0.0
        self._all_positions = []
        self.duration_alerts_sent = set()
        self.log("🔄 [V3] Daily guard reset — Ready to trade.")
        self.status_message = "Daily guard reset. Ready for Live SMC Trading (V3)..."

    # ──────────────────────────────────────────────────────────────────────────
    # OB detection — IDENTICAL to backtest_engine.py lines 186–198
    # ──────────────────────────────────────────────────────────────────────────

    def _compute_order_blocks(self, candles: list):
        """Recompute all OBs from candle list. Called after every boundary fetch."""
        obs = []
        for i in range(1, len(candles) - 4):
            c = candles[i]
            is_strong, ob_type = False, ""
            for j in range(1, 4):
                next_c = candles[i + j]
                body = abs(next_c['close'] - next_c['open'])
                prev_range = abs(candles[i + j - 1]['high'] - candles[i + j - 1]['low'])
                if next_c['close'] > next_c['open'] and body > prev_range * 1.2:
                    is_strong, ob_type = True, 'bullish'
                    break
                if next_c['close'] < next_c['open'] and body > prev_range * 1.2:
                    is_strong, ob_type = True, 'bearish'
                    break
            if is_strong:
                obs.append({"time": c['time'], "high": c['high'], "low": c['low'], "type": ob_type})
        self.order_blocks = obs
        # Always recompute FVGs alongside OBs so both are in sync
        self._compute_fvgs(candles)

    def _compute_fvgs(self, candles: list):
        """
        Detect Fair Value Gaps (3-candle price imbalance zones).
        Bullish FVG : candle[i-1].low  > candle[i+1].high  → gap zone [c3.high, c1.low]
        Bearish FVG : candle[i-1].high < candle[i+1].low   → gap zone [c1.high, c3.low]
        Entry fires when price retraces into the gap (same touch logic as OBs).
        """
        fvgs = []
        for i in range(1, len(candles) - 1):
            c1 = candles[i - 1]
            c2 = candles[i]      # middle candle — used for timestamp
            c3 = candles[i + 1]
            if c1['low'] > c3['high']:
                # Bullish FVG — gap between c1 bottom and c3 top
                fvgs.append({"time": c2['time'], "high": c1['low'], "low": c3['high'], "type": 'bullish'})
            elif c1['high'] < c3['low']:
                # Bearish FVG — gap between c1 top and c3 bottom
                fvgs.append({"time": c2['time'], "high": c3['low'], "low": c1['high'], "type": 'bearish'})
        self.fvg_zones = fvgs

    # ──────────────────────────────────────────────────────────────────────────
    # Cold-start position recovery
    # ──────────────────────────────────────────────────────────────────────────

    def _bootstrap_open_positions(self, fyers_session=None):
        """Pre-populate live_positions and reconstruct current_trade from an open broker position."""
        if self.simulation_mode:
            self.log("🧪 [SIM] Bootstrap skipped — simulation mode, no real broker positions.")
            return
        try:
            sess = fyers_session or fyers_config.get_fyers_session()
            if not sess:
                return
            pos_res = sess.positions()
            if pos_res.get('s') == 'ok':
                all_pos = pos_res.get('netPositions', [])
                self._all_positions = all_pos
                open_pos = [p for p in all_pos if abs(p.get('netQty', p.get('qty', 0))) > 0]
                self.live_positions = open_pos
                self.daily_realized_pnl = sum(p.get('realized_profit', 0) for p in all_pos)

                if open_pos:
                    self.log(f"🔄 Bootstrap: {len(open_pos)} open position(s) found.")
                    # Reconstruct current_trade from first open position
                    pos = open_pos[0]
                    sym = pos.get('symbol', '')
                    sig_type = 'bullish' if sym.endswith('CE') else 'bearish'
                    avg_price = pos.get('avg_price', 0)
                    entry_price = avg_price  # best guess for index price — no exact data on restart
                    entry_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                    target = (entry_price + self.target) if sig_type == 'bullish' else (entry_price - self.target)
                    sl = (entry_price - self.stop_loss) if sig_type == 'bullish' else (entry_price + self.stop_loss)

                    qty = abs(pos.get('netQty', pos.get('qty', 0)))
                    base_qty = self.params.get('quantity', 65)
                    has_averaged = (qty >= base_qty * 2)

                    self.current_trade = {
                        "entry_time": entry_time,
                        "type": sig_type,
                        "entry": entry_price,
                        "option_entry": avg_price,
                        "option_symbol": sym,
                        "target": target,
                        "sl": sl,
                        "has_averaged": has_averaged,
                        "actual_avg_price": (entry_price + self.avg_trigger if sig_type == 'bearish' else entry_price - self.avg_trigger) if has_averaged else None,
                        "outcome": "ACTIVE_AVG" if has_averaged else "ACTIVE",
                        "quantity": qty,
                    }
                    self.current_signal = self.current_trade
                    self._last_entry_placed_time = time.time()
                    self.log(f"🔄 Cold-start: reconstructed {sig_type.upper()} trade from open {sym} position.")
                else:
                    self.log("✅ Bootstrap: No open positions at startup.")
        except Exception as e:
            self.log(f"⚠️ Bootstrap failed: {e}")

    # ──────────────────────────────────────────────────────────────────────────
    # Intra-candle running extremes + synthetic bar (same as V1)
    # ──────────────────────────────────────────────────────────────────────────

    def _poll_market_data(self, symbol: str):
        """Fetch LTP and update intra-candle running high/low."""
        try:
            fyers = fyers_config.get_fyers_session()
            if not fyers:
                return
            res = fyers.quotes({"symbols": symbol})
            if res.get('s') == 'ok' and res.get('d'):
                ltp = float(res['d'][0]['v'].get('lp', 0))
                if ltp <= 0:
                    return
                self.live_spot_price = ltp
                timestamp = int(time.time())

                res_mins = int(self.params.get('resolution', 5))
                current_slot = (timestamp // (res_mins * 60)) * (res_mins * 60)
                if current_slot != self._intra_candle_slot:
                    self._intra_candle_slot = current_slot
                    self._intra_candle_high = ltp
                    self._intra_candle_low = ltp
                else:
                    if ltp > self._intra_candle_high:
                        self._intra_candle_high = ltp
                    if ltp < self._intra_candle_low:
                        self._intra_candle_low = ltp

                if not self._has_received_tick:
                    self.log(f"🟢 [V3] Price polling active: {ltp}")
                    self._has_received_tick = True
        except Exception as e:
            self.log(f"⚠️ [V3] Price poll error: {e}", level="WARNING")

    def _build_synthetic_bar(self) -> Optional[dict]:
        """Build synthetic forming-candle bar from live LTP + running intra-candle extremes."""
        ltp = self.live_spot_price
        if not self._last_history_candles or ltp <= 0:
            return None

        last_c = self._last_history_candles[-1]
        res_mins = int(self.params.get('resolution', 5))
        slot_start = (int(time.time()) // (res_mins * 60)) * (res_mins * 60)

        if slot_start <= last_c['time']:
            return None  # history already includes this bar

        ic_high = self._intra_candle_high if (self._intra_candle_slot == slot_start and self._intra_candle_high > 0) else ltp
        ic_low  = self._intra_candle_low  if (self._intra_candle_slot == slot_start and self._intra_candle_low < float('inf')) else ltp

        return {
            "time":         slot_start,
            "open":         last_c["close"],
            "high":         max(last_c["close"], ic_high),
            "low":          min(last_c["close"], ic_low),
            "close":        ltp,
            "is_synthetic": True,
        }

    # ──────────────────────────────────────────────────────────────────────────
    # Candle + OB refresh at candle boundary
    # ──────────────────────────────────────────────────────────────────────────

    def _update_candles_and_obs(self) -> list:
        """Fetch fresh closed candles from Fyers, recompute OBs. Returns closed candle list."""
        target_symbol = self.params.get('symbol', 'NSE:NIFTY50-INDEX')
        try:
            fyers = fyers_config.get_fyers_session()
            if not fyers:
                return self._last_history_candles

            now = datetime.now()
            date_from = (now - timedelta(days=7)).strftime("%Y-%m-%d")
            date_to = now.strftime("%Y-%m-%d")

            res = fyers.history(data={
                "symbol": target_symbol,
                "resolution": str(self.params.get('resolution', '5')),
                "date_format": 1,
                "range_from": date_from,
                "range_to": date_to,
                "cont_flag": 1
            })
            if res.get('s') == 'ok':
                candles = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]}
                           for c in res.get('candles', [])]
                self._last_history_candles = candles
                self._compute_order_blocks(candles)   # also calls _compute_fvgs internally
                self.log(f"📦 Candle update: {len(candles)} bars, {len(self.order_blocks)} OBs, {len(self.fvg_zones)} FVGs.")
                return candles
        except Exception as e:
            self.log(f"⚠️ Candle update failed: {e}")
        return self._last_history_candles

    # ──────────────────────────────────────────────────────────────────────────
    # Bar-by-bar loop — IDENTICAL to backtest_engine.py halt_on=True (lines 201–314)
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_time(ts: str) -> int:
        try:
            h, m = map(int, ts.split(':'))
            return h * 60 + m
        except Exception:
            return 555

    def _process_bars(self, candles: list):
        """
        Process a list of candles (closed bars only) through the backtest loop.
        Closed bars are skipped if already in processed_bar_times.
        Synthetic bars are skipped for position management — _check_ltp_management()
        handles all intra-candle management every second using live LTP, so the
        synthetic bar's ic_high/ic_low (which spans the full candle slot including
        pre-averaging prices) cannot produce false exits.
        Closed bar management remains as a safety net for API outage scenarios.
        """
        bar_secs = int(self.params.get('resolution', 5)) * 60
        m_open  = self._parse_time(self.params.get('start_time', '09:15'))
        m_close = self._parse_time(self.params.get('end_time',   '14:30'))

        new_live_bars = 0
        for bar in candles:
            is_synthetic = bar.get('is_synthetic', False)
            bar_time = bar['time']

            # Skip already-processed closed bars
            if not is_synthetic and bar_time in self.processed_bar_times:
                continue

            # ── SESSION START GATE ────────────────────────────────────────────
            # Any bar that fully closed before this session started is historical.
            # Mark it processed (so OBs are available for context) but NEVER place
            # a real order on it. This prevents V3 from trading 7 days of old bars
            # as if they were live signals on startup.
            # bar_time is the candle's OPEN timestamp; the candle closed one
            # resolution period later, so we compare bar_time + bar_secs.
            if not is_synthetic and (bar_time + bar_secs) <= self.session_start_timestamp:
                self.processed_bar_times.add(bar_time)
                continue

            dt = datetime.fromtimestamp(bar_time)
            time_min = dt.hour * 60 + dt.minute

            # Outside trading hours
            if time_min < m_open or time_min > m_close:
                if not is_synthetic:
                    self.processed_bar_times.add(bar_time)
                continue

            # Halted
            if self.is_daily_halted:
                if not is_synthetic:
                    self.processed_bar_times.add(bar_time)
                continue

            if not is_synthetic:
                new_live_bars += 1

            if not self.current_trade:
                # ── ENTRY SCAN — identical to backtest lines 225–247 ──────────
                # Skip new entries on synthetic bar (only position management uses synthetic)
                if is_synthetic:
                    continue

                # Post-trade cooldown — block new entries until cooldown expires
                if time.time() < self._post_trade_halt_until:
                    remaining = int((self._post_trade_halt_until - time.time()) / 60) + 1
                    bar_label = datetime.fromtimestamp(bar_time).strftime('%H:%M')
                    self.log(f"⏳ [V3] {bar_label} — Post-trade cooldown active ({remaining}m left), skipping entry")
                    self.processed_bar_times.add(bar_time)
                    continue

                found_entry = False

                # ── OB scan ──────────────────────────────────────────────────
                for ob in self.order_blocks:
                    if ob['time'] >= bar_time or (bar_time - ob['time']) > 50 * bar_secs:
                        continue
                    if ob['time'] in self._used_zone_times:
                        continue
                    triggered = False
                    sig_type = ""
                    if ob['type'] == 'bullish' and bar['low'] <= ob['high'] and bar['high'] >= ob['low']:
                        triggered, sig_type = True, 'bullish'
                    elif ob['type'] == 'bearish' and bar['high'] >= ob['low'] and bar['low'] <= ob['high']:
                        triggered, sig_type = True, 'bearish'

                    if triggered:
                        entry_price = bar['close']
                        bar_label = datetime.fromtimestamp(bar_time).strftime('%H:%M')
                        self.log(f"📍 [V3] {bar_label} — OB touch ({sig_type})")
                        self._used_zone_times.add(ob['time'])
                        self._on_entry_signal(bar, sig_type, entry_price)
                        found_entry = True
                        self.processed_bar_times.add(bar_time)
                        break

                # ── FVG scan (only if OB didn't trigger) ─────────────────────
                if not found_entry:
                    for fvg in self.fvg_zones:
                        if fvg['time'] >= bar_time or (bar_time - fvg['time']) > 50 * bar_secs:
                            continue
                        if fvg['time'] in self._used_zone_times:
                            continue
                        triggered = False
                        sig_type = ""
                        if fvg['type'] == 'bullish' and bar['low'] <= fvg['high'] and bar['high'] >= fvg['low']:
                            triggered, sig_type = True, 'bullish'
                        elif fvg['type'] == 'bearish' and bar['high'] >= fvg['low'] and bar['low'] <= fvg['high']:
                            triggered, sig_type = True, 'bearish'

                        if triggered:
                            entry_price = bar['close']
                            bar_label = datetime.fromtimestamp(bar_time).strftime('%H:%M')
                            self.log(f"📍 [V3] {bar_label} — FVG touch ({sig_type})")
                            self._used_zone_times.add(fvg['time'])
                            self._on_entry_signal(bar, sig_type, entry_price)
                            found_entry = True
                            self.processed_bar_times.add(bar_time)
                            break

                if not found_entry:
                    self.processed_bar_times.add(bar_time)
                    bar_label = datetime.fromtimestamp(bar_time).strftime('%H:%M')
                    self.log(f"🔍 [V3] {bar_label} — scanned, no OB/FVG touch")

            else:
                # ── POSITION MANAGEMENT — closed bars only (safety net) ────────
                # Synthetic bars are skipped: _check_ltp_management() already
                # handles averaging/target/SL every second from live LTP. Using
                # the synthetic bar here would produce false exits because ic_high/
                # ic_low spans the full candle slot (including pre-averaging prices).
                if is_synthetic:
                    continue

                trade = self.current_trade
                high, low = bar['high'], bar['low']
                exit_price, outcome = None, None

                if trade['type'] == 'bullish':
                    if not trade['has_averaged']:
                        # Check original target/SL before averaging decision
                        if high >= trade['target']:
                            exit_price = trade['target']
                            outcome    = "WIN"
                        elif low <= trade['sl']:
                            exit_price = trade['sl']
                            outcome    = "LOSS"
                        elif self.enable_averaging:
                            ap = trade['entry'] - self.avg_trigger
                            if low <= ap:
                                avg_entry = (trade['entry'] + ap) / 2
                                trade['has_averaged']     = True
                                trade['actual_avg_price'] = ap
                                trade['sl']               = ap - self.avg_sl
                                trade['target']           = avg_entry + self.target
                                self._on_average_signal(bar, trade)
                                if high >= trade['target']:
                                    exit_price = trade['target']
                                    outcome    = "WIN_AVG"
                                elif low <= trade['sl']:
                                    exit_price = trade['sl']
                                    outcome    = "LOSS_AVG"
                    else:
                        if high >= trade['target']:
                            exit_price = trade['target']
                            outcome    = "WIN_AVG"
                        elif low <= trade['sl']:
                            exit_price = trade['sl']
                            outcome    = "LOSS_AVG"

                else:  # bearish
                    if not trade['has_averaged']:
                        # Check original target/SL before averaging decision
                        if low <= trade['target']:
                            exit_price = trade['target']
                            outcome    = "WIN"
                        elif high >= trade['sl']:
                            exit_price = trade['sl']
                            outcome    = "LOSS"
                        elif self.enable_averaging:
                            ap = trade['entry'] + self.avg_trigger
                            if high >= ap:
                                avg_entry = (trade['entry'] + ap) / 2
                                trade['has_averaged']     = True
                                trade['actual_avg_price'] = ap
                                trade['sl']               = ap + self.avg_sl
                                trade['target']           = avg_entry - self.target
                                self._on_average_signal(bar, trade)
                                if low <= trade['target']:
                                    exit_price = trade['target']
                                    outcome    = "WIN_AVG"
                                elif high >= trade['sl']:
                                    exit_price = trade['sl']
                                    outcome    = "LOSS_AVG"
                    else:
                        if low <= trade['target']:
                            exit_price = trade['target']
                            outcome    = "WIN_AVG"
                        elif high >= trade['sl']:
                            exit_price = trade['sl']
                            outcome    = "LOSS_AVG"

                if outcome:
                    self._on_exit_signal(bar, trade, exit_price, outcome)
                    self.current_trade  = None
                    self.current_signal = None
                    self._check_daily_halt()

                if not is_synthetic:
                    self.processed_bar_times.add(bar_time)

        if new_live_bars > 0:
            self.log(f"📋 [V3] Processed {new_live_bars} new live bar(s) this pulse.")

    # ──────────────────────────────────────────────────────────────────────────
    # Order event handlers
    # ──────────────────────────────────────────────────────────────────────────

    def _on_entry_signal(self, bar: dict, sig_type: str, entry_price: float):
        """Called when the bar-by-bar loop detects an OB touch. Place BUY order."""
        entry_time = datetime.fromtimestamp(bar['time']).strftime("%Y-%m-%d %H:%M:%S")
        qty        = self.params.get('quantity', 65)

        target = (entry_price + self.target) if sig_type == 'bullish' else (entry_price - self.target)
        sl     = (entry_price - self.stop_loss) if sig_type == 'bullish' else (entry_price + self.stop_loss)

        # Construct trade (matches backtest structure)
        trade = {
            "entry_time":       entry_time,
            "type":             sig_type,
            "entry":            entry_price,
            "option_entry":     None,
            "option_symbol":    None,
            "target":           target,
            "sl":               sl,
            "has_averaged":     False,
            "actual_avg_price": None,
            "outcome":          "ACTIVE",
            "quantity":         qty,
        }

        self.log(f"📶 [V3] ENTRY Signal: {sig_type.upper()} @ {entry_price} | TGT:{target} | SL:{sl}")
        self.status_message = f"Entry Signal: {sig_type.upper()} @ {entry_price}"

        if self.auto_trade_enabled:
            if self.daily_loss_triggered:
                self.log("🚫 ENTRY BLOCKED: Daily Loss Limit Hit")
                return

            order_result = self._place_order_v3(sig_type, side_action=1, target_symbol=None, qty=qty)
            if order_result['success']:
                trade['option_symbol'] = order_result.get('option_symbol')
                trade['option_entry']  = order_result.get('ltp', 0)
                self.current_trade  = trade
                self.current_signal = trade
                self.trades_today  += 1
                self._last_entry_placed_time = time.time()
                # Add to signal history
                self.signal_history.insert(0, trade)
                self.log(f"✅ [V3] BUY placed: {trade['option_symbol']} @ {trade['option_entry']} | Signals today: {self.trades_today}")
                self._send_alert(trade, "ENTRY")
            else:
                self.log(f"❌ [V3] BUY failed — signal skipped")
        else:
            # Auto-trade off: display only
            self.current_trade  = trade
            self.current_signal = trade
            self.trades_today  += 1
            self.signal_history.insert(0, trade)
            self.log(f"📋 [V3] AUTO-TRADE OFF — signal displayed only: {sig_type.upper()} @ {entry_price} | Signals today: {self.trades_today}")
            self._send_alert(trade, "ENTRY")

    def _on_average_signal(self, bar: dict, trade: dict):
        """Called when averaging trigger is hit on a bar. Place averaging BUY order."""
        qty        = self.params.get('quantity', 65)
        avg_price  = trade['actual_avg_price']

        self.log(f"📊 [V3] AVERAGING triggered @ index {avg_price} | New SL:{trade['sl']} | New TGT:{trade['target']}")

        if self.auto_trade_enabled:
            order_result = self._place_order_v3(trade['type'], side_action=1,
                                                 target_symbol=trade.get('option_symbol'), qty=qty)
            if order_result['success']:
                trade['quantity'] = trade.get('quantity', qty) + qty  # doubled for SELL
                self.log(f"✅ [V3] AVG BUY placed: {order_result.get('option_symbol')} | Total qty: {trade['quantity']}")
                trade['outcome'] = 'ACTIVE_AVG'
                self._send_alert(trade, "AVERAGE")
            else:
                # Revert averaging state — no phantom double-SELL
                trade['has_averaged']     = False
                trade['actual_avg_price'] = None
                # Restore original target/SL
                entry = trade['entry']
                if trade['type'] == 'bullish':
                    trade['sl']     = entry - self.stop_loss
                    trade['target'] = entry + self.target
                else:
                    trade['sl']     = entry + self.stop_loss
                    trade['target'] = entry - self.target
                self.log("❌ [V3] AVG BUY failed — averaging reverted, original SL/TGT restored")
        else:
            trade['outcome'] = 'ACTIVE_AVG'
            self._send_alert(trade, "AVERAGE")

        # Keep current_signal in sync
        self.current_signal = trade

    def _on_exit_signal(self, bar: dict, trade: dict, exit_price: float, outcome: str):
        """Called when target or SL is hit. Place SELL order and record trade."""
        exit_time = datetime.fromtimestamp(bar['time']).strftime("%Y-%m-%d %H:%M:%S")

        trade['outcome']    = outcome
        trade['exit_price'] = exit_price
        trade['exit_time']  = exit_time

        # Points calculation — identical to backtest
        if trade['has_averaged']:
            pts = ((exit_price - trade['entry']) + (exit_price - trade['actual_avg_price'])) \
                  if trade['type'] == 'bullish' \
                  else ((trade['entry'] - exit_price) + (trade['actual_avg_price'] - exit_price))
        else:
            pts = (exit_price - trade['entry']) if trade['type'] == 'bullish' else (trade['entry'] - exit_price)
        trade['points'] = round(pts * self.delta, 2)

        self.log(f"🏁 [V3] EXIT: {outcome} | {trade['points']:.2f} pts | Exit @ {exit_price}")
        self.status_message = f"Exit: {outcome} | {trade['points']:.2f} pts"

        if self.auto_trade_enabled and trade.get('option_symbol'):
            sell_result = self._place_order_v3(trade['type'], side_action=-1,
                                               target_symbol=trade['option_symbol'],
                                               qty=trade.get('quantity', self.params.get('quantity', 65)))
            if not sell_result.get('success'):
                self.log(f"🚨 [V3] SELL FAILED for {trade['option_symbol']} — keeping trade open, manual close required!", level="ERROR")
                self.status_message = f"🚨 SELL FAILED — manual close required for {trade['option_symbol']}"
                # Revert trade state — do NOT clear current_trade since position is still open
                trade['outcome'] = "ACTIVE"
                trade.pop('exit_price', None)
                trade.pop('exit_time', None)
                return

        # Update P&L
        qty    = trade.get('quantity', self.params.get('quantity', 65))
        cash   = round(trade['points'] * qty, 2)
        trade['cash_pl'] = cash
        self.daily_realized_pnl += cash

        # Update signal history
        for i, h in enumerate(self.signal_history):
            if h.get('entry_time') == trade['entry_time']:
                self.signal_history[i] = trade.copy()
                break

        # Journal
        self._journal_trade(trade)
        self._send_alert(trade, "EXIT")
        self.max_loss_triggered = False  # reset guard for next trade
        if self.post_trade_cooldown_mins > 0:
            self._post_trade_halt_until = time.time() + self.post_trade_cooldown_mins * 60

    # ──────────────────────────────────────────────────────────────────────────
    # Order placement
    # ──────────────────────────────────────────────────────────────────────────

    def _place_order_v3(self, side: str, side_action: int,
                        target_symbol: Optional[str] = None,
                        qty: Optional[int] = None) -> dict:
        """
        Place a BUY (side_action=1) or SELL (side_action=-1) order.
        In simulation_mode no real order is sent — the event is logged and a
        synthetic success response is returned so the rest of the engine behaves
        exactly as it would in live mode.
        Returns dict with success, option_symbol, ltp.
        """
        action_label = 'BUY' if side_action == 1 else 'SELL'
        effective_qty = qty or self.params.get('quantity', 65)

        if self.simulation_mode:
            # Derive a simulated option symbol (CE for bullish, PE for bearish)
            if target_symbol and not target_symbol.startswith("SIM_"):
                sim_symbol = target_symbol  # reuse symbol if already assigned
            else:
                sim_symbol = f"SIM_{'CE' if side == 'bullish' else 'PE'}"
            ltp = round(self.live_spot_price, 2) if self.live_spot_price > 0 else 0.0
            sim_order_id = f"SIM-{int(time.time())}"
            self.log(
                f"🧪 [SIM] {action_label} | symbol={sim_symbol} | qty={effective_qty} | "
                f"spot_ltp={ltp} | order_id={sim_order_id}"
            )
            return {"success": True, "option_symbol": sim_symbol, "ltp": ltp, "order_id": sim_order_id}

        self.log(f"⏳ [V3] Placing {action_label} order...")

        payload = {
            "symbol":               self.params.get('symbol'),
            "side":                 side,
            "qty":                  effective_qty,
            "order_type":           self.params.get('orderType', 'MARKET'),
            "product_type":         self.params.get('productType', 'INTRADAY'),
            "expiry_ts":            self.params.get('expiry'),
            "side_action":          side_action,
            "target_option_symbol": target_symbol,
            "strike_offset":        self.params.get('strike_offset', 100),
        }

        if hasattr(self.app_context, 'place_order_internal'):
            res = self.app_context.place_order_internal(payload)
            if res.get('success'):
                self.log(f"✅ [V3] Order OK: {res.get('order_id')} — {res.get('details', '')}")
                return {"success": True, "option_symbol": res.get('option_symbol') or target_symbol, "ltp": res.get('ltp', 0)}
            else:
                self.log(f"❌ [V3] Order Failed: {res.get('message')}")
                if 'response' in res:
                    self.log(f"🔍 Details: {res.get('response')}")
                return {"success": False}
        else:
            self.log("❌ [V3] Cannot place order: app_context missing.")
            return {"success": False}

    # ──────────────────────────────────────────────────────────────────────────
    # Risk management
    # ──────────────────────────────────────────────────────────────────────────

    def _get_current_trade_pnl(self) -> float:
        if not self.current_trade:
            return 0.0

        if self.simulation_mode:
            # Approximate unrealized P&L from spot price movement × delta × qty
            entry = self.current_trade.get('entry', 0)
            qty   = self.current_trade.get('quantity', self.params.get('quantity', 65))
            ltp   = self.live_spot_price
            if not entry or not ltp:
                return 0.0
            raw_pts = (ltp - entry) if self.current_trade.get('type') == 'bullish' else (entry - ltp)
            return round(raw_pts * self.delta * qty, 2)

        if not self.live_positions:
            return 0.0
        sig_type = self.current_trade.get('type', '').lower()
        opt_type = 'CE' if sig_type == 'bullish' else 'PE'
        pnl = 0.0
        for p in self.live_positions:
            if str(p.get('symbol', '')).endswith(opt_type):
                qty      = abs(p.get('netQty', p.get('qty', 0)))
                ltp      = p.get('ltp', p.get('avg_price', 0))
                avg_price = p.get('avg_price', 0)
                pnl += (ltp - avg_price) * qty
        return pnl

    def _evaluate_risk_limits(self):
        if not self.is_live:
            return

        # Per-trade max loss
        pnl_val = self._get_current_trade_pnl()
        qty = self.params.get('quantity', 65)
        max_loss_amount = qty * self.max_loss_points

        if self.simulation_mode:
            active_pos_count = 1 if self.current_trade else 0
        else:
            active_pos_count = 0
            if self.current_trade:
                opt_type = 'CE' if self.current_trade.get('type', '') == 'bullish' else 'PE'
                active_pos_count = sum(1 for p in self.live_positions if str(p.get('symbol', '')).endswith(opt_type))

        if self.enable_per_trade_max_loss and not self.max_loss_triggered and pnl_val < 0 and active_pos_count > 0:
            if abs(pnl_val) >= max_loss_amount:
                self.max_loss_triggered = True
                self.log(f"🚨 [V3] PER-TRADE MAX LOSS! ₹{abs(pnl_val):.2f} >= ₹{max_loss_amount:.2f} — closing!")
                self.status_message = "🚨 MAX LOSS TRIGGERED — Auto-closing positions!"
                self._close_all_positions('MAX_LOSS_EXIT')

        # Daily max loss
        if self.enable_daily_max_loss and not self.daily_loss_triggered and self.daily_realized_pnl < 0:
            if abs(self.daily_realized_pnl) >= self.max_daily_loss_amount:
                self.daily_loss_triggered = True
                self.log(f"🚨 [V3] DAILY LOSS LIMIT! ₹{abs(self.daily_realized_pnl):.2f} — halting!")
                self._close_all_positions('DAILY_LOSS_EXIT')
                self._halt_terminal_for_day("🚨 Daily Realized Loss Limit reached — Terminal halted.")
                if self.simulation_mode:
                    self.log(f"🧪 [SIM] Daily loss limit — alert skipped in simulation.")
                elif hasattr(self.app_context, 'send_daily_limit_alert_internal'):
                    self.app_context.send_daily_limit_alert_internal(
                        "DAILY_LOSS", self.daily_realized_pnl, self.max_daily_loss_amount)
                else:
                    email_utils.send_daily_limit_email(
                        "DAILY_LOSS", round(self.daily_realized_pnl, 2), round(self.max_daily_loss_amount, 2))

    def _halt_terminal_for_day(self, reason: str):
        if self.is_daily_halted:
            return
        self.is_daily_halted = True
        self.log(f"🚫 {reason}")
        self.stop_session(reason)

    def _check_daily_halt(self):
        """Check daily max loss after each trade closes."""
        if self.enable_daily_max_loss and self.daily_realized_pnl < 0:
            if abs(self.daily_realized_pnl) >= self.max_daily_loss_amount:
                self._halt_terminal_for_day("🚨 Daily Realized Loss Limit reached — Terminal halted.")

    def _close_all_positions(self, reason: str):
        if self.simulation_mode:
            self.log(f"🧪 [SIM] Close all positions — {reason}")
        else:
            for pos in list(self.live_positions):
                qty = abs(pos.get('netQty', pos.get('qty', 0)))
                if qty > 0:
                    side = 'bullish' if pos.get('side') == 1 else 'bearish'
                    self.log(f"📤 [V3] Closing {pos.get('symbol')} ({qty}) — {reason}")
                    self._place_order_v3(side, side_action=-1, target_symbol=pos.get('symbol'), qty=qty)

        # Record and clear current trade
        if self.current_trade:
            trade = self.current_trade
            trade['outcome']    = reason
            trade['exit_time']  = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            trade['exit_price'] = self.live_spot_price or trade.get('entry', 0)
            # Estimate points from spot (best available at forced-close time)
            entry = trade.get('entry', 0)
            exit_p = trade['exit_price']
            if trade['has_averaged']:
                pts = ((exit_p - entry) + (exit_p - trade['actual_avg_price'])) \
                      if trade['type'] == 'bullish' \
                      else ((entry - exit_p) + (trade['actual_avg_price'] - exit_p))
            else:
                pts = (exit_p - entry) if trade['type'] == 'bullish' else (entry - exit_p)
            trade['points']  = round(pts * self.delta, 2)
            trade['cash_pl'] = round(trade['points'] * trade.get('quantity', self.params.get('quantity', 65)), 2)
            self.daily_realized_pnl += trade['cash_pl']
            for i, h in enumerate(self.signal_history):
                if h.get('entry_time') == trade.get('entry_time'):
                    self.signal_history[i] = trade.copy()
                    break
            self._journal_trade(trade)
            self._send_alert(trade, "EXIT")
        self.current_trade  = None
        self.current_signal = None

    # ──────────────────────────────────────────────────────────────────────────
    # Position fetch
    # ──────────────────────────────────────────────────────────────────────────

    def _fetch_and_evaluate_positions(self):
        if self.simulation_mode:
            # No broker positions to fetch — evaluate risk purely from current_trade state
            self._evaluate_risk_limits()
            self._check_trade_duration()
            return
        try:
            fyers = fyers_config.get_fyers_session()
            if not fyers:
                return
            pos_res = fyers.positions()
            if pos_res.get('s') != 'ok':
                self.log(f"⚠️ [V3] Position API error: {pos_res.get('message', pos_res)}", level="WARNING")
                return
            if pos_res.get('s') == 'ok':
                self._all_positions = pos_res.get('netPositions', [])
                open_positions = [p for p in self._all_positions
                                  if abs(p.get('netQty', p.get('qty', 0))) > 0]

                # Transition: had positions → now 0 (manual close or external close)
                if len(self.live_positions) > 0 and len(open_positions) == 0:
                    self.log("🧹 [V3] Positions cleared externally — clearing current trade.")
                    if self.current_trade:
                        self.current_trade['outcome'] = 'CLOSED'
                        for i, h in enumerate(self.signal_history):
                            if h.get('entry_time') == self.current_trade.get('entry_time'):
                                self.signal_history[i] = self.current_trade.copy()
                                break
                    self.current_trade  = None
                    self.current_signal = None

                self.live_positions = open_positions
                self.daily_realized_pnl = sum(p.get('realized_profit', 0) for p in self._all_positions)

            self._evaluate_risk_limits()
            self._check_trade_duration()
        except Exception as e:
            self.log(f"⚠️ [V3] Position fetch error: {e}")

    def _check_trade_duration(self):
        if not self.is_live or not self.current_trade:
            return
        sig_type = self.current_trade.get('type', '').lower()
        if not self.simulation_mode:
            if not self.live_positions:
                return
            opt_type = 'CE' if sig_type == 'bullish' else 'PE'
            active = sum(1 for p in self.live_positions if str(p.get('symbol', '')).endswith(opt_type))
            if active == 0:
                return
        entry_time_str = self.current_trade.get('entry_time')
        if not entry_time_str:
            return
        try:
            entry_dt = datetime.strptime(entry_time_str, "%Y-%m-%d %H:%M:%S")
            duration_mins = (datetime.now() - entry_dt).total_seconds() / 60
            if duration_mins >= 15:
                interval_bucket = int(duration_mins // 15)
                signal_key = f"{entry_time_str}_{sig_type}_{interval_bucket}"
                if signal_key not in self.duration_alerts_sent:
                    if self.simulation_mode:
                        self.log(f"⏰ [SIM] Trade open {round(duration_mins)} min — duration alert skipped in simulation.")
                    else:
                        email_utils.send_duration_alert(self.current_trade, round(duration_mins))
                        self.log(f"⏰ [V3] Trade open {round(duration_mins)} min — alert sent.")
                    self.duration_alerts_sent.add(signal_key)
        except Exception as e:
            self.log(f"⚠️ [V3] Duration check error: {e}")

    # ──────────────────────────────────────────────────────────────────────────
    # Daily reset (09:15 market open)
    # ──────────────────────────────────────────────────────────────────────────

    def _check_daily_reset(self):
        now_dt = datetime.now()
        today_str = now_dt.strftime("%Y-%m-%d")

        # New calendar day
        if today_str != self.session_day_str and self.session_day_str:
            self.session_day_str  = today_str
            self.daily_realized_pnl = 0.0
            self.trades_today     = 0
            self.is_daily_halted  = False
            self.processed_bar_times.clear()  # allow new day's bars to be processed
            self._used_zone_times.clear()     # all zones fresh for new day
            self.duration_alerts_sent.clear()
            self.log(f"🌅 [V3] New trading day: {today_str} — counters reset.")

        # 09:15 market-open reset (clear previous day OB/bar state if engine ran overnight)
        if now_dt.hour == 9 and now_dt.minute == 15:
            if not self._market_open_reset_done:
                self._market_open_reset_done = True
                self.processed_bar_times.clear()
                self.log("🌅 [V3] 09:15 market-open reset: processed_bar_times cleared.")
        elif not (now_dt.hour == 9 and now_dt.minute == 15):
            self._market_open_reset_done = False

    # ──────────────────────────────────────────────────────────────────────────
    # EOD
    # ──────────────────────────────────────────────────────────────────────────

    def _is_eod(self) -> bool:
        try:
            end_time_str = self.params.get('end_time', '14:30')
            m_close = datetime.strptime(end_time_str, "%H:%M").time()
            return datetime.now().time() >= m_close
        except Exception:
            return False

    def _handle_eod(self):
        self.log(f"🕒 [V3] Market end time reached — stopping session.")
        if self.current_trade:
            self.log(f"🕒 [V3] EOD: open trade detected — auto-closing position.")
            self._close_all_positions('EOD_EXIT')
        self._send_eod_summary()
        self.stop_session(f"Trading day over ({self.params.get('end_time', '14:30')}). Scanning stopped automatically.")
        self.is_day_done = True

    def _send_eod_summary(self):
        try:
            closed = [t for t in self.signal_history if t.get('outcome') not in ('ACTIVE', 'ACTIVE_AVG')]
            wins   = sum(1 for t in closed if 'WIN'  in t.get('outcome', ''))
            losses = sum(1 for t in closed if 'LOSS' in t.get('outcome', ''))
            total_pts = sum(t.get('points', 0) or 0 for t in closed)
            total_trades = len(closed)
            win_rate = round(wins / total_trades * 100, 1) if total_trades else 0.0
            summary = {
                "cash_pl":      round(self.daily_realized_pnl, 2),
                "total_trades": total_trades,
                "wins":         wins,
                "losses":       losses,
                "win_rate":     win_rate,
                "total_points": round(total_pts, 2),
                "trades":       list(reversed(closed)),   # chronological order
            }
            sim_tag = "[SIM] " if self.simulation_mode else ""
            self.log(f"📧 {sim_tag}Sending EOD summary email — {total_trades} trades, ₹{summary['cash_pl']}")
            email_utils.send_eod_email(summary)
        except Exception as e:
            self.log(f"⚠️ [V3] EOD email error: {e}")

    # ──────────────────────────────────────────────────────────────────────────
    # Force exit (manual close from UI)
    # ──────────────────────────────────────────────────────────────────────────

    def force_exit_position(self, symbol: str, qty: int, is_buy: bool, avg_price: float, ltp: float):
        """Manual close from UI — place SELL and clear current_trade."""
        side = 'bullish' if is_buy else 'bearish'
        self.log(f"⏳ [V3] Manual Force Exit: {symbol} ({qty})")
        self._place_order_v3(side, side_action=-1, target_symbol=symbol, qty=qty)

        if self.current_trade and self.current_trade.get('option_symbol') == symbol:
            self.current_trade['outcome']    = 'MANUAL'
            self.current_trade['exit_time']  = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.current_trade['option_exit'] = ltp
            self._journal_trade(self.current_trade)
            for i, h in enumerate(self.signal_history):
                if h.get('entry_time') == self.current_trade.get('entry_time'):
                    self.signal_history[i] = self.current_trade.copy()
                    break

        self.current_trade  = None
        self.current_signal = None
        self.log("🧹 [V3] Trade cleared after manual force exit.")

    # ──────────────────────────────────────────────────────────────────────────
    # Journal
    # ──────────────────────────────────────────────────────────────────────────

    def _journal_trade(self, trade: dict):
        payload = {
            "entry_time":    trade.get('entry_time'),
            "exit_time":     trade.get('exit_time') or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "strategy":      "SMC Live V3",
            "setup":         f"{str(trade.get('type', '')).upper()} OB",
            "type":          trade.get('type', ''),
            "trade_symbol":  self.params.get('symbol'),
            "spot_entry":    trade.get('entry'),
            "spot_target":   trade.get('target', 0),
            "spot_sl":       trade.get('sl', 0),
            "spot_exit":     trade.get('exit_price', 0),
            "option_symbol": trade.get('option_symbol', ''),
            "option_entry":  trade.get('option_entry', 0),
            "option_exit":   trade.get('option_exit', 0),
            "quantity":      trade.get('quantity', self.params.get('quantity', 65)),
            "outcome":       trade.get('outcome', ''),
            "option_points": trade.get('points', 0),
            "notes":         "Force closed" if trade.get('outcome') == 'MANUAL' else "Auto-resolved",
        }
        if hasattr(self.app_context, 'journal_trade_internal'):
            self.app_context.journal_trade_internal(payload)
            self.log("📓 [V3] Trade journalled.")

    # ──────────────────────────────────────────────────────────────────────────
    # Alerts
    # ──────────────────────────────────────────────────────────────────────────

    def _send_alert(self, trade: dict, alert_type: str):
        """Send ENTRY / AVERAGE / EXIT alert via app_context or email+WhatsApp fallback.
        In simulation_mode the alert is tagged [SIM] in the subject so it is clearly
        distinguishable from real trade alerts — but it IS still sent so the full
        email pipeline can be verified during simulation runs.
        """
        try:
            # In simulation mode, tag the alert type so email subjects are prefixed [SIM]
            effective_type = f"SIM_{alert_type}" if self.simulation_mode else alert_type
            effective_trade = trade
            if self.simulation_mode:
                # Shallow copy so we can safely mutate without affecting the trade dict
                effective_trade = dict(trade)
                effective_trade['_sim'] = True  # marker for downstream handlers

            if hasattr(self.app_context, 'send_signal_alert_internal'):
                self.app_context.send_signal_alert_internal(effective_trade, effective_type)
            else:
                email_utils.send_signal_email(effective_trade, alert_type)
                whatsapp_utils.send_whatsapp_alert(effective_trade, alert_type)

            if self.simulation_mode:
                self.log(f"🧪 [SIM] Alert dispatched: {alert_type}")
        except Exception as e:
            self.log(f"⚠️ [V3] Alert error: {e}")

    # ──────────────────────────────────────────────────────────────────────────
    # Status
    # ──────────────────────────────────────────────────────────────────────────

    def get_status(self, include_logs: bool = True) -> dict:
        status = {
            "is_live":            self.is_live,
            "is_simulation":      self.simulation_mode,
            "status_message":     self.status_message,
            "monitor_start_time": self.monitor_start_time,
            "last_update":        self.last_update_time,
            "live_positions":     self.live_positions,
            "order_history":      self.order_history,
            "current_signal":     self.current_signal,
            "daily_realized_pnl": self.daily_realized_pnl,
            "live_spot_price":    self.live_spot_price,
            "signal_history":     self.signal_history,
            "is_scanning":        self.is_scanning,
            "is_daily_halted":    self.is_daily_halted,
            "is_day_done":        self.is_day_done,
        }
        if include_logs:
            status["process_logs"] = self.process_logs
        return status

    # ──────────────────────────────────────────────────────────────────────────
    # Direct LTP exit — fires on every pulse refresh
    # ──────────────────────────────────────────────────────────────────────────

    def _check_ltp_management(self) -> bool:
        """
        Full trade lifecycle driven by live LTP — called every second via pulse.
        Handles averaging trigger, target exit, and SL exit all against the current
        spot price so no event waits for a candle close.

        Logic mirrors the bar-by-bar management in _process_bars but uses LTP as
        the single price point (high = low = ltp).  Ordering rule (same as bar fix):
          original target/SL checked BEFORE averaging trigger, so a bar that hits
          both levels exits at the original level, not the post-averaging one.

        Returns True if a trade exit was triggered.
        """
        trade = self.current_trade
        if not trade:
            return False
        ltp = self.live_spot_price
        if ltp <= 0:
            return False

        exit_price, outcome = None, None
        bar = {"time": int(time.time()), "open": ltp, "high": ltp, "low": ltp,
               "close": ltp, "is_synthetic": True}

        if trade['type'] == 'bullish':
            if not trade['has_averaged']:
                # Original target/SL first
                if ltp >= trade['target']:
                    exit_price, outcome = trade['target'], "WIN"
                elif ltp <= trade['sl']:
                    exit_price, outcome = trade['sl'], "LOSS"
                elif self.enable_averaging and ltp <= (trade['entry'] - self.avg_trigger):
                    # Averaging trigger hit — update levels then check exit at same LTP
                    ap = trade['entry'] - self.avg_trigger
                    avg_entry = (trade['entry'] + ap) / 2
                    trade['has_averaged']     = True
                    trade['actual_avg_price'] = ap
                    trade['sl']               = ap - self.avg_sl
                    trade['target']           = avg_entry + self.target
                    self._on_average_signal(bar, trade)
                    if trade['has_averaged']:           # averaging order succeeded
                        if ltp >= trade['target']:
                            exit_price, outcome = trade['target'], "WIN_AVG"
                        elif ltp <= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS_AVG"
            else:
                if ltp >= trade['target']:
                    exit_price, outcome = trade['target'], "WIN_AVG"
                elif ltp <= trade['sl']:
                    exit_price, outcome = trade['sl'], "LOSS_AVG"

        else:  # bearish
            if not trade['has_averaged']:
                # Original target/SL first
                if ltp <= trade['target']:
                    exit_price, outcome = trade['target'], "WIN"
                elif ltp >= trade['sl']:
                    exit_price, outcome = trade['sl'], "LOSS"
                elif self.enable_averaging and ltp >= (trade['entry'] + self.avg_trigger):
                    # Averaging trigger hit
                    ap = trade['entry'] + self.avg_trigger
                    avg_entry = (trade['entry'] + ap) / 2
                    trade['has_averaged']     = True
                    trade['actual_avg_price'] = ap
                    trade['sl']               = ap + self.avg_sl
                    trade['target']           = avg_entry - self.target
                    self._on_average_signal(bar, trade)
                    if trade['has_averaged']:           # averaging order succeeded
                        if ltp <= trade['target']:
                            exit_price, outcome = trade['target'], "WIN_AVG"
                        elif ltp >= trade['sl']:
                            exit_price, outcome = trade['sl'], "LOSS_AVG"
            else:
                if ltp <= trade['target']:
                    exit_price, outcome = trade['target'], "WIN_AVG"
                elif ltp >= trade['sl']:
                    exit_price, outcome = trade['sl'], "LOSS_AVG"

        if not outcome:
            return False

        self.log(f"💹 [V3] LTP mgmt: {outcome} | LTP={ltp} | exit={exit_price} | "
                 f"target={trade['target']} | sl={trade['sl']}")
        self._on_exit_signal(bar, trade, exit_price, outcome)
        # Only clear if _on_exit_signal didn't revert (e.g. live SELL failed)
        if trade.get('outcome') not in ("ACTIVE", "ACTIVE_AVG"):
            self.current_trade  = None
            self.current_signal = None
            self._check_daily_halt()
            return True
        return False

    # ──────────────────────────────────────────────────────────────────────────
    # Pulse — called by UI every 5 seconds
    # ──────────────────────────────────────────────────────────────────────────

    def pulse(self) -> dict:
        if not self.is_live or self.is_daily_halted or self.is_day_done:
            return {"success": False, "message": "Engine not active"}

        # Non-blocking lock — if a pulse is already running (e.g. slow SMTP)
        # skip this one rather than letting two threads race on current_trade.
        if not self._pulse_lock.acquire(blocking=False):
            return {"success": True, "skipped": True, "message": "Pulse already in progress"}

        target_symbol = self.params.get('symbol', 'NSE:NIFTY50-INDEX')

        try:
            # 1. Update LTP + intra-candle extremes
            self._poll_market_data(target_symbol)

            # 1.5 LTP-driven trade management — averaging + target/SL on every pulse
            if self.current_trade and self.live_spot_price > 0:
                self._check_ltp_management()

            # 2. Daily reset check
            self._check_daily_reset()

            # 3. EOD check
            if self._is_eod():
                self._handle_eod()
                status = self.get_status()
                return {"success": True, "timestamp": time.time(), "status": status}

            # 4. Fetch positions + risk evaluation
            self._fetch_and_evaluate_positions()

            # 5. Bar-by-bar loop
            current_ts = time.time()
            res_secs   = int(self.params.get('resolution', 5)) * 60
            last_boundary = (int(current_ts) // res_secs) * res_secs
            is_new_boundary = last_boundary > self._last_scanned_candle_time
            is_settled      = (current_ts % res_secs) >= 10  # 10s settle time for Fyers API

            if is_new_boundary and is_settled:
                # Boundary: fetch fresh candles, recompute OBs, scan for new entries.
                # Position management (averaging/target/SL) is handled every second by
                # _check_ltp_management — closed bars here act only as a safety net.
                self.log(f"📶 [V3] Candle boundary: {datetime.fromtimestamp(last_boundary).strftime('%H:%M')} — fetching history...")
                self.is_scanning = True
                try:
                    closed_candles = self._update_candles_and_obs()
                    self._last_scanned_candle_time = last_boundary
                    self._process_bars(closed_candles)
                finally:
                    self.is_scanning = False
                    self.last_update_time = datetime.now().strftime("%I:%M:%S %p")

            status = self.get_status()
            return {"success": True, "timestamp": time.time(), "status": status}

        except Exception as e:
            self.log(f"⚠️ [V3] Pulse error: {e}")
            return {"success": False, "error": str(e)}

        finally:
            self._pulse_lock.release()


# ──────────────────────────────────────────────────────────────────────────────
# Singleton accessor
# ──────────────────────────────────────────────────────────────────────────────

def get_engine_v3(app_context=None) -> LiveTradingEngineV3:
    global _engine_instance_v3
    with _engine_lock_v3:
        if _engine_instance_v3 is None:
            _engine_instance_v3 = LiveTradingEngineV3(app_context)
    return _engine_instance_v3
