import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import uuid
import sys
import os
import requests
from pydantic import BaseModel
from typing import Dict, Any, List

# Imports from existing backend logic
import fyers_config
import email_utils
import whatsapp_utils
import trade_journal
# websocket_engine import removed
import logger_utils

# A global reference for the V2 engine — independent of V1
engine_instance_v2 = None
_engine_lock_v2 = threading.Lock()  # Thread-safe singleton for V2


class LiveTradingEngineV2:
    def __init__(self, app_context=None):
        self.app_context = app_context
        self._thread = None
        self._stop_event = threading.Event()
        self._state_lock = threading.RLock()  # BUG-04: protects shared state across threads
        self._last_signal_check_ts = 0.0     # BUG-09: throttle signal checks
        self._last_heartbeat_ts = 0.0        # For periodic "Scanning..." logs
        self._has_received_tick = False       # Tracks first tick of session
        self.is_scanning = False
        self.executor = ThreadPoolExecutor(max_workers=1)

        # Engine state
        self.is_live = False
        self.is_daily_halted = False
        self.is_day_done = False
        
        self.max_loss_triggered = False
        self.daily_loss_triggered = False
        
        self.monitor_start_time = "-"
        self.last_update_time = "-"
        self.status_message = "Ready for Live SMC Trading..."
        
        self.process_logs = []
        self.live_positions = []
        self.order_history = []
        self._all_positions = []
        
        self.signal_history = []
        self.daily_realized_pnl = 0.0
        self.live_spot_price = 0.0
        self.current_signal = None
        
        self.handled_signals: Dict[str, str] = {}
        self.session_start_timestamp = 0.0
        self.last_trade_closed_time = 0.0
        self.last_trade_exit_card_time = 0.0 # Time when the last trade hit WIN/LOSS
        self.ignored_signals = set()
        self.handled_alerts = set() # Track alerts sent this session
        self.auto_exit_miss_counts: Dict[str, int] = {} # Track retries for missing positions
        self.params = {} # Initialized in start_session
        
        # Risk guard state
        self.auto_trade_enabled = True
        
        # Max Loss Settings (mirrored from frontend defaults)
        self.max_loss_points = 30
        self.max_daily_loss_amount = 9999999  # BUG-14: safe sentinel — recalculated on start_session
        self.max_trade_limit = 2
        self.enable_per_trade_max_loss = True
        self.enable_daily_max_loss = True
        self.halt_scanning_when_open = False  # Default False — matches frontend default
        self.duration_alerts_sent = set()
        # self.ws_engine = None  # Removed for History Polling mode
        self.preloaded_candles = []
        self._last_scanned_candle_time = 0.0  # Track last candle time boundary scanned
        self._last_history_candles: list = []  # Cached raw candles from last boundary fetch (for intra-candle reuse)
        self._pending_is_boundary: bool = True  # Whether the next scan should do a fresh API fetch
        self._last_entry_placed_time: float = 0.0  # Timestamp of last BUY order placed (for min hold guard)
        
        # Initialize logger with UI bridge
        self.logger = logger_utils.setup_logger("LiveEngineV2", engine=self)
        
        # LINK to global AlgoTrade logger so logs from main.py, etc. also show up
        logger_utils.set_ui_engine(self)
    
    def log(self, msg: str, level="INFO"):
        """
        Main logging bridge. 
        Calls the unified logger which handles console, file, and UI buffer.
        """
        if level == "INFO":
            self.logger.info(msg)
        elif level == "ERROR":
            self.logger.error(msg)
        elif level == "WARNING":
            self.logger.warning(msg)
        elif level == "CRITICAL":
            self.logger.critical(msg)

    def start_session(self, params: dict):
        if self.is_daily_halted:
            self.status_message = '🚫 Daily limit reached. Reset guard to trade again.'
            return False
            
        if self.is_day_done:
            self.status_message = '🚫 Trading day is already over. Reset the Daily Guard to trade again.'
            return False

        self.params = params
        self.is_live = True
        self.session_start_timestamp = time.time()
        self.monitor_start_time = datetime.now().strftime("%I:%M:%S %p")
        self.status_message = 'Live Terminal Active — Monitoring SMC signals...'
        
        # Sync risk settings from frontend params
        self.max_loss_points = int(self.params.get('max_loss_points', 30))
        self.max_trade_limit = int(self.params.get('max_trade_limit', 2))
        self.enable_per_trade_max_loss = bool(self.params.get('enable_per_trade_max_loss', True))
        self.enable_daily_max_loss = bool(self.params.get('enable_daily_max_loss', True))
        self.halt_scanning_when_open = bool(self.params.get('halt_scanning_when_open', True))  # BUG-02: default True
        
        # Sync max loss amount
        qty = self.params.get('quantity', 65)
        self.max_daily_loss_amount = (qty * self.max_loss_points) * self.max_trade_limit
        
        self.log('🟢 Terminal Started (Backend Engine)')
        self.log(f"⚙️ Config — MaxLoss:{self.max_loss_points}pts | MaxTrades:{self.max_trade_limit} | HaltOnOpen:{self.halt_scanning_when_open}")
        
        # Reset triggers
        self.max_loss_triggered = False
        self._stop_event.clear()

        # Background thread disabled - using frontend-driven pulse API instead
        # if self._thread is None or not self._thread.is_alive():
        #     self._thread = threading.Thread(target=self._run_loop, daemon=True)
        #     self._thread.start()
            
        # --- Initialise Fyers session (used by both candle bootstrap and initial LTP) ---
        target_symbol = self.params.get('symbol', 'NSE:NIFTY50-INDEX')
        try:
            fyers_session = fyers_config.get_fyers_session()
        except Exception as e:
            self.log(f"❌ Could not create Fyers session: {str(e)}")
            fyers_session = None

        # --- Bootstrapping Preloaded Candles ---
        self.preloaded_candles = []
        if fyers_session:
            try:
                now = datetime.now()
                date_from = (now - timedelta(days=7)).strftime("%Y-%m-%d")
                date_to = now.strftime("%Y-%m-%d")
                history_data = {
                    "symbol": target_symbol,
                    "resolution": str(self.params.get('resolution', '5')),
                    "date_format": 1,
                    "range_from": date_from,
                    "range_to": date_to,
                    "cont_flag": 1
                }
                res = fyers_session.history(data=history_data)
                if res.get('s') == 'ok':
                    for c in res.get('candles', []):
                        self.preloaded_candles.append({
                            "time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]
                        })
                    # Seed intra-candle cache immediately so first pulse can scan without API call
                    self._last_history_candles = list(self.preloaded_candles)
                    self.log(f"📊 Bootstrapped {len(self.preloaded_candles)} historical candles.")
                else:
                    self.log(f"⚠️ Bootstrapping historical candles failed: {res.get('message')}")
            except Exception as e:
                self.log(f"⚠️ Exception during candle bootstrap: {str(e)}")
        else:
            self.log("⚠️ Skipping candle bootstrap — Fyers session unavailable.")

        # --- Fetch initial LTP for immediate display ---
        if fyers_session:
            try:
                quote_res = fyers_session.quotes({"symbols": target_symbol})
                if quote_res.get('s') == 'ok' and quote_res.get('d') and len(quote_res['d']) > 0:
                    ltp = float(quote_res['d'][0]['v'].get('lp', 0))
                    if ltp > 0:
                        self.live_spot_price = ltp
                        self.log(f"💰 Initial {target_symbol} price fetched: {ltp}")
            except Exception as e:
                self.log(f"⚠️ Could not fetch initial LTP: {str(e)}")

        try:
            # WebSocket removed in favor of polling for better stability
            self.log("📡 Mode: UI-Driven Pulse Polling (History API)")
        except Exception as e:
            error_msg = f"Engine initialization failed: {str(e)}"
            self.log(f"❌ {error_msg}")
            email_utils.send_error_email(error_msg, "ENGINE_ERROR")
            return False
            
        return True

    def stop_session(self, reason: str = None):
        if not self.is_live: return
        self.is_live = False
        self._stop_event.set()
        
        # if self.ws_engine:
        #     self.ws_engine.disconnect()
        #     self.ws_engine = None
        
        if reason and 'trading day over' in reason.lower():
            self.is_day_done = True
            
        self.status_message = reason if reason else 'Live Terminal Stopped.'
        self.log(f"🔴 Terminal Stopped{(' — ' + reason) if reason else ''}")

    def reset_daily_guard(self):
        self.daily_loss_triggered = False
        self.is_daily_halted = False
        self.is_day_done = False
        self.daily_realized_pnl = 0.0
        self._all_positions = []
        self.ignored_signals = set()
        self.log('🔄 Daily Loss guard, realized P&L & Terminal halt reset — Ready to trade.')
        self.status_message = 'Daily guard reset. Ready for Live SMC Trading...'

    def get_status(self, include_logs=True):
        status = {
            "is_live": self.is_live,
            "status_message": self.status_message,
            "monitor_start_time": self.monitor_start_time,
            "last_update": self.last_update_time,
            "live_positions": self.live_positions,
            "order_history": self.order_history,
            "current_signal": self.current_signal,
            "daily_realized_pnl": self.daily_realized_pnl,
            "live_spot_price": self.live_spot_price,
            "signal_history": self.signal_history,
            "is_scanning": self.is_scanning,  # Added to track scanning state
            "is_daily_halted": self.is_daily_halted,
            "is_day_done": self.is_day_done,
        }
        if include_logs:
            status["process_logs"] = self.process_logs
        return status

    def pulse(self):
        """
        Single Pulse Execution.
        Called by UI every 5 seconds to replace background thread.
        Evaluates risk and triggers signal scan.
        """
        if not self.is_live or self.is_daily_halted or self.is_day_done:
            return {"success": False, "message": "Engine not active"}

        # Safety-net: clear any residual WIN/LOSS card.
        # _handle_signal now clears immediately on exit, but the auto-exit path
        # sets current_signal=None directly. This covers rare edge cases.
        if self.current_signal and self.current_signal.get('outcome') in ['WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG']:
            if len(self.live_positions) == 0:
                self.log("🧹 Pulse safety-net: clearing residual exit card.")
                self.current_signal = None

        target_symbol = self.params.get('symbol', 'NSE:NIFTY50-INDEX')
        
        try:
            # 1. Update Market Data & Internal Buffer
            self._poll_market_data(target_symbol)

            # 2. Fetch Positions & Check Risk
            self._fetch_and_evaluate_positions()
            
            # 3. Trigger Scanning
            self._check_and_trigger_scan(target_symbol)
            
            status = self.get_status(include_logs=True)
            return {"success": True, "timestamp": time.time(), "status": status}
        except Exception as e:
            self.log(f"⚠️ Pulse Error: {str(e)}")
            return {"success": False, "error": str(e)}

    def _run_loop(self):
        """
        Main Engine Loop.
        Polls for Prices (LTP), Positions, and Signals.
        """
        loops = 0
        target_symbol = self.params.get('symbol', 'NSE:NIFTY50-INDEX')
        
        while not self._stop_event.is_set():
            try:
                # ── 1. Poll Market Data (Every loop ~1s for responsive risk checks) ──
                self._poll_market_data(target_symbol)

                # ── 2. Fetch Positions & Check Risk (every 2s) ──
                if loops % 2 == 0:
                    self._fetch_and_evaluate_positions()
                
                # ── 3. Signal Scanning (Throttled to every 10s) ──
                if loops % 10 == 0:
                    self._check_and_trigger_scan(target_symbol)
                    
            except Exception as e:
                self.log(f"⚠️ Error in engine polling loop: {str(e)}")
            
            time.sleep(1)
            loops += 1

    def _poll_market_data(self, symbol: str):
        """Fetches current LTP via Quotes API and updates internal candle buffer."""
        try:
            fyers = fyers_config.get_fyers_session()
            if not fyers: return

            res = fyers.quotes({"symbols": symbol})
            if res.get('s') == 'ok' and res.get('d') and len(res['d']) > 0:
                ltp = float(res['d'][0]['v'].get('lp', 0))
                if ltp <= 0: return

                # Update live price for risk management and UI
                self.live_spot_price = ltp
                timestamp = int(time.time())

                # Track first price received
                if not self._has_received_tick:
                    self.log(f"🟢 Initial price polling active for {symbol}: {ltp}")
                    self._has_received_tick = True

                # Update Preloaded Candles (Sync with time-bar boundaries)
                with self._state_lock:
                    if self.preloaded_candles:
                        resolution_mins = int(self.params.get('resolution', 5))
                        resolution_secs = resolution_mins * 60
                        last_c = self.preloaded_candles[-1]

                        # Align to correct bar boundary using floor-division
                        candle_start = (timestamp // resolution_secs) * resolution_secs

                        if candle_start > last_c['time']:
                            # New candle formed
                            self.log(f"📊 New {resolution_mins}m bar formed via polling: {ltp}")
                            self.preloaded_candles.append({
                                "time": candle_start,
                                "open": last_c['close'],
                                "high": ltp,
                                "low": ltp,
                                "close": ltp
                            })
                            # Maintain buffer size
                            if len(self.preloaded_candles) > 1000:
                                self.preloaded_candles.pop(0)
                        else:
                            # Update current candle
                            self.preloaded_candles[-1]['high'] = max(last_c['high'], ltp)
                            self.preloaded_candles[-1]['low'] = min(last_c['low'], ltp)
                            self.preloaded_candles[-1]['close'] = ltp

                        # ── Real-time target/SL breach detection ──────────────────────
                        # Polling happens every 5 seconds. A price that briefly touches
                        # target and rebounds within one poll interval is never captured
                        # in the candle's low/high, so the strategy scan misses the exit.
                        # Fix: check LTP against the active signal's target/SL on every tick.
                        if self.current_signal and self.live_positions:
                            sig = self.current_signal
                            sig_type = str(sig.get('type', '')).lower()
                            tgt = sig.get('target')
                            sl  = sig.get('sl')
                            try:
                                if tgt and sl:
                                    tgt_f, sl_f = float(tgt), float(sl)
                                    breached = False
                                    if sig_type == 'bullish':
                                        if ltp >= tgt_f or ltp <= sl_f:
                                            breached = True
                                    else:  # bearish
                                        if ltp <= tgt_f or ltp >= sl_f:
                                            breached = True
                                    if breached and not getattr(self, '_ltp_breach_detected', False):
                                        self._ltp_breach_detected = True
                                        self.log(f"⚡ LTP breach detected! Price={ltp}, Target={tgt_f}, SL={sl_f} — forcing immediate scan.")
                                        # Submit an immediate scan without waiting for the normal 5-sec pulse
                                        if not self.is_scanning:
                                            self.executor.submit(self._run_signal_check)
                                    elif not breached:
                                        self._ltp_breach_detected = False  # Reset once price moves away
                            except Exception:
                                pass
        except Exception:
            pass # Keep it quiet on polling errors to avoid log spam

    def _build_intracandle_candles(self) -> list:
        """
        Build a preloaded candle list for an intra-candle scan.
        Uses the last cached history candles + a synthetic bar from live LTP.
        This allows the strategy to see the current forming bar without a fresh API call.
        Returns empty list if cache is not ready or LTP is not available.
        """
        ltp = self.live_spot_price
        if not self._last_history_candles or ltp <= 0:
            return []

        last_c = self._last_history_candles[-1]
        res_mins = int(self.params.get('resolution', 5))
        slot_start = (int(time.time()) // (res_mins * 60)) * (res_mins * 60)

        if slot_start > last_c['time']:
            # Current bar not yet in history — inject synthetic
            synthetic = {
                "time":  slot_start,
                "open":  last_c["close"],
                "high":  max(last_c["close"], ltp),
                "low":   min(last_c["close"], ltp),
                "close": ltp
            }
            return self._last_history_candles + [synthetic]

        # Current slot is already the last bar in history (boundary race) — use as-is
        return list(self._last_history_candles)

    def _check_and_trigger_scan(self, symbol: str):
        """Logic to trigger a signal check, throttled by the main loop."""
        if not self.is_live or self.is_daily_halted or self.is_day_done:
            return

        ltp = self.live_spot_price

        # Even if halt_scanning_when_open is True, we must NOT stop the scanner if a position is open,
        # because the scanner is responsible for detecting AVERAGING and AUTO-EXIT signals.
        # The 'halt' logic for NEW entries is handled inside _handle_signal.
        if self.live_positions:
            self.status_message = "Managing Trade... (Scanning active)"

        if self.preloaded_candles and not self.is_scanning:
            current_ts = time.time()
            res_mins = int(self.params.get('resolution', 5))
            res_secs = res_mins * 60
            last_boundary = (int(current_ts) // res_secs) * res_secs
            is_new_candle = (last_boundary > getattr(self, '_last_scanned_candle_time', 0))
            is_buffer_passed = (current_ts % res_secs) >= 10

            if is_new_candle and is_buffer_passed:
                # ── BOUNDARY SCAN ── Fresh History API fetch
                self.log(f"📶 New candle close detected ({datetime.fromtimestamp(last_boundary).strftime('%H:%M')}). Fetching history for {symbol}...")
                self._last_scanned_candle_time = last_boundary
                self._pending_is_boundary = True
                self.executor.submit(self._run_signal_check)
            elif self._last_history_candles:
                # ── INTRA-CANDLE SCAN ── Use cached history + synthetic LTP bar
                # Scans every pulse for position management AND new OB touches on the
                # currently forming candle — no API call needed.
                self._pending_is_boundary = False
                self.executor.submit(self._run_signal_check)

    def _fetch_and_evaluate_positions(self):
        try:
            fyers = fyers_config.get_fyers_session()
            if not fyers: return
            
            # 1. Fetch positions
            pos_res = fyers.positions()
            if pos_res.get('s') == 'ok':
                self._all_positions = pos_res.get('netPositions', [])
                
                # Filter open positions
                open_positions = [p for p in self._all_positions if abs(p.get('netQty', p.get('qty', 0))) > 0]
                
                # If we transitioned from having positions to none, mark the closed time
                if len(self.live_positions) > 0 and len(open_positions) == 0:
                    self.last_trade_closed_time = time.time()
                    
                self.live_positions = open_positions
                
                # Calculate daily realized P&L directly from Fyers
                self.daily_realized_pnl = sum(p.get('realized_profit', 0) for p in self._all_positions)

            # 3. Fetch Spot Price Tracker (No longer necessary via REST, WS handles it)
            # Spot handled via _on_tick

            # 4. Check Risk Evaluators!
            self._evaluate_risk_limits()
            
            # 5. Check Trade Duration Open Time
            self._check_trade_duration()
            
        except Exception as e:
            print(f"Fetch positions error: {e}")

    def _get_current_trade_pnl(self):
        if not self.current_signal or not self.live_positions: return 0.0
        sig_type = self.current_signal.get('type', '').lower()
        opt_type = 'CE' if sig_type == 'bullish' else 'PE'
        
        pnl = 0.0
        for p in self.live_positions:
            if str(p.get('symbol', '')).endswith(opt_type):
                qty = abs(p.get('netQty', p.get('qty', 0)))
                ltp = p.get('ltp', p.get('avg_price', 0))
                avg_price = p.get('avg_price', 0)
                mtm = (ltp - avg_price) * qty
                pnl += mtm
        return pnl
        
    def _check_trade_duration(self):
        if not self.is_live or not self.current_signal or not self.live_positions: return

        # Check if Fyers says we have an active position matching the current signal setup
        sig_type = self.current_signal.get('type', '').lower()
        opt_type = 'CE' if sig_type == 'bullish' else 'PE'
        active_trade_pos_count = sum(1 for p in self.live_positions if str(p.get('symbol')).endswith(opt_type))

        if active_trade_pos_count == 0:
            return
            
        entry_time_str = self.current_signal.get('entry_time')
        if not entry_time_str: return
        
        # Check if an alert was already sent for this specific trade
        signal_key = f"{entry_time_str}_{sig_type}"
        if signal_key in getattr(self, 'duration_alerts_sent', set()):
            return

        try:
            # Parse Fyers entry time ("%Y-%m-%d %H:%M:%S" or similar format)
            try:
                entry_time = datetime.strptime(str(entry_time_str).replace('-', '/'), "%Y/%m/%d %H:%M:%S")
            except Exception:
                # If parsing fails, skip duration check to prevent crashes
                return
                
            duration_mins = (datetime.now() - entry_time).total_seconds() / 60
            
            if duration_mins >= 15:
                # Dispatch Email!
                if hasattr(self.app_context, 'send_duration_alert_internal'):
                    self.app_context.send_duration_alert_internal(self.current_signal, round(duration_mins))
                else:
                    email_utils.send_duration_alert(self.current_signal, round(duration_mins))
                    
                # Mark as handled
                if not hasattr(self, 'duration_alerts_sent'):
                    self.duration_alerts_sent = set()
                self.duration_alerts_sent.add(signal_key)
                
                self.log(f"⏰ Trade Open > 15 mins! Duration alert email sent for {opt_type}.")
        except Exception as e:
            self.log(f"⚠️ Error checking trade duration: {str(e)}")

    def _evaluate_risk_limits(self):
        if not self.is_live: return
        
        # 1. Per-Trade Max Loss Check
        pnl_val = self._get_current_trade_pnl()
        qty = self.params.get('quantity', 65)
        max_loss_amount = qty * self.max_loss_points
        
        # Only check against active option positions matching current setup
        active_trade_pos_count = 0
        if self.current_signal:
            sig_type = self.current_signal.get('type', '').lower()
            opt_type = 'CE' if sig_type == 'bullish' else 'PE'
            active_trade_pos_count = sum(1 for p in self.live_positions if str(p.get('symbol')).endswith(opt_type))
            
        if self.enable_per_trade_max_loss and not self.max_loss_triggered and pnl_val < 0 and active_trade_pos_count > 0:
            if abs(pnl_val) >= max_loss_amount:
                self.max_loss_triggered = True
                self.log(f"🚨 PER-TRADE MAX LOSS! Trade P&L ₹{abs(pnl_val):.2f} hit limit ₹{max_loss_amount:.2f} — closing positions!")
                self.status_message = "🚨 MAX LOSS TRIGGERED — Auto-closing positions!"
                self._close_all_positions('MAX_LOSS_EXIT')
                
        # 2. Daily Max Loss Check
        if self.enable_daily_max_loss and not self.daily_loss_triggered and self.daily_realized_pnl < 0:
            if abs(self.daily_realized_pnl) >= self.max_daily_loss_amount:
                self.daily_loss_triggered = True
                self.log(f"🚨 DAILY LOSS LIMIT! Realized P&L ₹{abs(self.daily_realized_pnl):.2f} hit daily limit ₹{self.max_daily_loss_amount:.2f} — halting trading!")
                self._close_all_positions('DAILY_LOSS_EXIT')
                self._halt_terminal_for_day("🚨 Daily Realized Loss Limit reached — Terminal halted.")
                
                # Trigger email via main.py function if exists
                if hasattr(self.app_context, 'send_daily_limit_alert_internal'):
                    self.app_context.send_daily_limit_alert_internal("DAILY_LOSS", self.daily_realized_pnl, self.max_daily_loss_amount)
                else:
                    email_utils.send_daily_limit_email("DAILY_LOSS", round(self.daily_realized_pnl, 2), round(self.max_daily_loss_amount, 2))

    def _halt_terminal_for_day(self, reason: str):
        if self.is_daily_halted: return
        self.is_daily_halted = True
        self.log(f"🚫 {reason}")
        self.stop_session(reason)

    def _close_all_positions(self, reason: str):
        # BUG-01: iterate a snapshot — live_positions can be reassigned by the
        # background fetch thread while we are placing orders here.
        for pos in list(self.live_positions):
            qty = abs(pos.get('netQty', pos.get('qty', 0)))
            if qty > 0:
                mock_signal = {
                    "entry_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "type": 'bullish' if pos.get('side') == 1 else 'bearish',
                    "entry": pos.get('avg_price', 0),
                    "target": 0, "sl": 0,
                    "outcome": reason
                }
                self.log(f"📤 Closing: {pos.get('symbol')} ({qty} qty) — {reason}")
                self._place_order(mock_signal, -1, pos.get('symbol'), qty)

    def force_exit_position(self, symbol: str, qty: int, is_buy: bool, avg_price: float, ltp: float):
        mock_signal = {
            "entry_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": 'bullish' if is_buy else 'bearish',
            "entry": avg_price,
            "target": 0, "sl": 0,
            "outcome": "MANUAL",
            "option_symbol": symbol,
            "option_entry": avg_price,
            "option_exit": ltp,
            "points": (ltp - avg_price) if is_buy else (avg_price - ltp),
            "quantity": qty
        }
        self.log(f"⏳ Manual Force Exit: {symbol} ({qty} qty)")
        self._place_order(mock_signal, -1, symbol, qty)
        self._journal_trade(mock_signal)

    def _run_signal_check(self):
        self.is_scanning = True
        try:
            now = datetime.now()
            days_to_check = 7  # 7-day lookback: ensures OBs are detected after weekends/holidays
            yesterday = now - timedelta(days=days_to_check)
            
            metadata = {}
            if self.current_signal and str(self.current_signal.get('outcome', '')).startswith('ACTIVE'):
                entry_time = self.current_signal.get('entry_time')
                # Use real average price from live positions if available for more accurate P&L
                real_avg_price = None
                matched_pos = None
                
                sig_type = self.current_signal.get('type', '').lower()
                opt_type = 'CE' if sig_type == 'bullish' else 'PE'
                
                for p in self.live_positions:
                    if abs(p.get('netQty', 0)) > 0:
                        if self.current_signal.get('option_symbol') and p.get('symbol') == self.current_signal.get('option_symbol'):
                            matched_pos = p; break
                        elif str(p.get('symbol')).endswith(opt_type):
                            matched_pos = p; break
                
                if matched_pos:
                    real_avg_price = matched_pos.get('avg_price')
                
                metadata[entry_time] = {
                    "symbol": self.current_signal.get('option_symbol') or (matched_pos.get('symbol') if matched_pos else None),
                    "entry": real_avg_price or self.current_signal.get('option_entry'),
                    "spot_entry": self.current_signal.get('entry'),
                    "target": self.current_signal.get('target'),
                    "sl": self.current_signal.get('sl')
                }
                
            # Instead of calling API via HTTP, we directly construct the request data
            # and invoke the internal logic. This avoids HTTP loopback overhead.
            
            # Construct request dict directly - avoiding SmcBacktestRequest model import from main
            req_data = {
                "symbol": self.params.get('symbol', 'NSE:NIFTY50-INDEX'),
                "resolution": str(self.params.get('resolution', '5')),
                "date_from": yesterday.strftime("%Y-%m-%d"),
                "date_to": now.strftime("%Y-%m-%d"),
                "quantity": self.params.get('quantity', 65),
                "delta": self.params.get('delta', 0.60),
                "target": self.params.get('target', 20),
                "stop_loss": self.params.get('stop_loss', 40),
                "avg_trigger": self.params.get('avg_trigger', 20),
                "avg_sl": self.params.get('avg_sl', 20),
                "option_price": self.params.get('option_price', 0),
                "metadata": metadata,
                "enable_averaging": self.params.get('enable_averaging', True),
                "start_time": self.params.get('start_time', '09:15'),
                "end_time": self.params.get('end_time', '14:30'),
                "strike_offset": self.params.get('strike_offset', 100),
                "session_start_ts": self.session_start_timestamp,
                "signal_buffer_mins": self.params.get('signal_buffer_mins', 10),
                "halt_scanning_when_open": self.halt_scanning_when_open
            }
            
            # We can invoke the endpoint proxy directly if we want
            try:
                # Heartbeat log handled in _on_tick now to ensure "every scan" is shown

                is_boundary = getattr(self, '_pending_is_boundary', True)
                preloaded = None

                if not is_boundary:
                    # Intra-candle scan: use cached history + synthetic LTP bar
                    preloaded = self._build_intracandle_candles()
                    if not preloaded:
                        # Cache not ready yet — fall back to fresh API fetch
                        is_boundary = True
                        preloaded = None

                if hasattr(self.app_context, 'check_live_signal_internal'):
                    res = self.app_context.check_live_signal_internal(req_data, preloaded_candles=preloaded)
                else:
                    return  # fallback safety

                # Cache raw candles from boundary (fresh API) responses for intra-candle reuse
                if is_boundary and isinstance(res, dict) and res.get('raw_candles'):
                    self._last_history_candles = res['raw_candles']
                    self.log(f"📦 Candle cache updated: {len(self._last_history_candles)} bars stored for intra-candle reuse.")
                    
                self.last_update_time = datetime.now().strftime("%I:%M:%S %p")
                
                if res.get('should_stop'):
                    self.log(f"🏁 {res.get('message', 'Auto-stop triggered.')}")
                    self.stop_session(res.get('message'))
                    return
                    
                if res.get('success') and res.get('has_signal') and res.get('signal'):
                    sig = res.get('signal')
                    is_auto_exit_flag = res.get('is_auto_exit', False)
                    is_fast_trade_flag = res.get('is_fast_trade', False)

                    # ── CRITICAL FIX: Fast-trade detected but position already open ──
                    # check_live_signal PATH-2 masks WIN/LOSS as 'ACTIVE' (fast trade)
                    # when no metadata is present (e.g. engine restart with open trade).
                    # With halt_scanning_when_open the masked 'ACTIVE' entry would be
                    # blocked, and the real SELL is NEVER placed.  Detect this case and
                    # restore the real outcome so the auto-exit path fires correctly.
                    if is_fast_trade_flag and len(self.live_positions) > 0:
                        real_outcome = sig.get('fast_trade_outcome', '')
                        if real_outcome in ('WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG'):
                            self.log(
                                f"⚡ Fast-trade intercepted with open position — routing as AUTO-EXIT "
                                f"({real_outcome}) instead of new entry."
                            )
                            sig['outcome'] = real_outcome
                            is_auto_exit_flag = True
                            is_fast_trade_flag = False

                    self._handle_signal(sig, is_auto_exit_flag, is_fast_trade=is_fast_trade_flag)
                elif res.get('success') and not res.get('has_signal'):
                    if len(self.live_positions) == 0:
                        self.current_signal = None
                    reason = res.get('debug') or "No trades today"
                    # To prevent spamming logic, log only on state change if needed, but keeping frontend behavior:
                    self.status_message = f"Monitoring SMC signals... (Last check OK)"
            except Exception as e:
                self.log(f"⚠️ Internal Signal check error: {str(e)}")
                
        except Exception as e:
            self.log(f"⚠️ Signal check error: {str(e)}")
        finally:
            self.is_scanning = False

    def _handle_signal(self, signal: dict, is_auto_exit: bool = False, is_fast_trade: bool = False):
        entry_time = signal.get('entry_time')
        
        # Block signals that were expired during an open trade or startup from causing auto-exits later
        if entry_time in getattr(self, 'ignored_signals', set()):
            signal['outcome'] = 'EXPIRED'
            if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                self.current_signal = signal
                
            # Update history entry if it exists
            for i, hist in enumerate(self.signal_history):
                if hist.get('entry_time') == entry_time:
                    self.signal_history[i] = signal
            return
            
        signal_key = f"{entry_time}_{signal.get('type')}_{signal.get('outcome')}"
        is_entry = signal.get('outcome') in ['ACTIVE', 'ACTIVE_AVG']
        is_exit = signal.get('outcome') in ['WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG']
        
        # ── AUTO-EXIT ──
        if is_auto_exit and is_exit:
            exit_key = f"auto_exit_{signal_key}"
            if self.handled_signals.get(exit_key): 
                # If we have a live position, the exit MUST fire. Only skip if already handled AND no pos.
                if len(self.live_positions) == 0: return

            # ── Minimum Hold Time Guard ───────────────────────────────────────────
            if not is_fast_trade:
                min_hold_secs = int(self.params.get('min_hold_secs', 30))
                secs_since_entry = time.time() - self._last_entry_placed_time
                if self._last_entry_placed_time > 0 and secs_since_entry < min_hold_secs:
                    self.log(
                        f"⏳ Auto-exit deferred — trade only {int(secs_since_entry)}s old "
                        f"(min hold: {min_hold_secs}s). Waiting for next scan..."
                    )
                    return  # retry on next pulse

            self.log(f"🏁 AUTO-EXIT triggered: {signal.get('outcome')} | {signal.get('points', 0):.2f} pts | Exit @ {signal.get('exit_time')}")
            
            order_dispatched = False  # Track if SELL actually reached Fyers
            matched_pos = None
            opt_type = None
            
            if self.auto_trade_enabled:
                side = str(signal.get('type', '')).lower()
                opt_type = 'CE' if side == 'bullish' else 'PE'
                
                for p in self.live_positions:
                    if abs(p.get('netQty', p.get('qty', 0))) > 0:
                        if signal.get('option_symbol') and p.get('symbol') == signal.get('option_symbol'):
                            matched_pos = p; break
                        elif str(p.get('symbol')).endswith(opt_type):
                            matched_pos = p; break
                            
                if matched_pos:
                    exit_qty = abs(matched_pos.get('netQty', matched_pos.get('qty', 0)))
                    self.log(f"📤 Placing auto-exit SELL: {matched_pos.get('symbol')} ({exit_qty})")
                    order_ok = self._place_order(signal, -1, matched_pos.get('symbol'), exit_qty)
                    if order_ok:
                        order_dispatched = True
                    else:
                        # Fyers rejected the order — don't retry (risk of over-sell)
                        self.log(f"🚨 EXIT ORDER REJECTED by Fyers for {opt_type}! PLEASE MANUALLY CLOSE THE POSITION in broker terminal.")
                        order_dispatched = True
                else:
                    # No position found. Was BUY ever placed?
                    entry_key_active = f"{entry_time}_{signal.get('type')}_ACTIVE"
                    entry_key_avg    = f"{entry_time}_{signal.get('type')}_ACTIVE_AVG"
                    we_entered = (
                        self.handled_signals.get(entry_key_active) == 'ENTERED' or
                        self.handled_signals.get(entry_key_avg)    == 'ENTERED'
                    )
                    if we_entered:
                        # Retry logic to prevent infinite loops (e.g. if position was manually closed)
                        retries = self.auto_exit_miss_counts.get(exit_key, 0) + 1
                        self.auto_exit_miss_counts[exit_key] = retries
                        
                        if retries >= 5:
                            self.log(f"🚨 AUTO-EXIT FAILED: {opt_type} position still not visible after {retries} scans. "
                                     f"Assuming position is already closed or defunct. Skipping further retries.")
                            self.handled_signals[exit_key] = 'AUTO_EXITED' # Stop the retry loop
                            return
                            
                        self.log(f"⚠️ Auto-exit: {opt_type} position not visible yet (BUY was placed). Retrying next scan ({retries}/5)...")
                        return
                    else:
                        self.log(f"🚨 MISSED ENTRY: {signal.get('outcome')} resolved before engine could enter. "
                                 f"Entry={signal.get('entry_time')} | Exit={signal.get('exit_time')}. "
                                 f"No broker order placed.")
                        # FIX-B: Don't journal missed entries — no real order was placed.
                        self.handled_signals[exit_key] = 'AUTO_EXITED'
                        for i, hist in enumerate(self.signal_history):
                            if hist.get('entry_time') == entry_time:
                                self.signal_history[i] = signal
                        if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                            self.current_signal = None
                        return
            else:
                self.log("⚠️ Auto-exit detected but Auto Trade OFF")
                order_dispatched = True
                
            if order_dispatched:
                self.handled_signals[exit_key] = 'AUTO_EXITED'
                # Clear retry count
                if exit_key in self.auto_exit_miss_counts:
                    del self.auto_exit_miss_counts[exit_key]
                self._journal_trade(signal)
            
            # Update history with final outcome
            for i, hist in enumerate(self.signal_history):
                if hist.get('entry_time') == entry_time:
                    self.signal_history[i] = signal
                    
            # Clear active card on exit
            if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                self.current_signal = None
                self.log("ℹ️ Active signal removed from dashboard after exit.")

            # ── Dispatch EXIT Alert ──
            alert_id = f"ALERT_{signal_key}"
            if alert_id not in self.handled_alerts:
                if hasattr(self.app_context, 'send_signal_alert_internal'):
                    self.app_context.send_signal_alert_internal(signal, "EXIT")
                else:
                    email_utils.send_signal_email(signal, "EXIT")
                    whatsapp_utils.send_whatsapp_alert(signal, "EXIT")
                self.handled_alerts.add(alert_id)
                
            self.max_loss_triggered = False # Reset guard for next setup
            return

        # ── ENTRY ──
        already_handled = signal_key in self.handled_signals
        
        if already_handled and self.handled_signals[signal_key] not in ['ENTERED', 'DISPLAYED']:
            signal['outcome'] = self.handled_signals[signal_key]
            
        # ── Update State and History ──
        if is_exit:
            # Update last exit card time for persistence
            self.last_trade_exit_card_time = time.time()
            if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                # Update current signal with exit info
                self.current_signal.update({
                    'outcome': signal.get('outcome'),
                    'exit_price': signal.get('exit_price'),
                    'exit_time': signal.get('exit_time') or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    'points': signal.get('points', 0)
                })
            # BUGFIX: Immediately clear the card so halt_scanning_when_open doesn't
            # block the NEXT entry signal during the brief window before Fyers positions update.
            # The pulse() method will also clear it on the next tick as a safety net.
            self.current_signal = None
            self.log("🧹 Signal card cleared after exit.")
        elif signal.get('outcome') not in ['EXPIRED', 'BLOCKED (DAILY LOSS)']:
            # If this is a continuation of an already entered signal, pin the entry details 
            # to prevent LTP-flickering and ensure correct entry price display
            if already_handled:
                for hist in self.signal_history:
                    if hist.get('entry_time') == entry_time:
                        signal['entry'] = hist.get('entry')
                        signal['target'] = hist.get('target')
                        signal['sl'] = hist.get('sl')
                        signal['option_entry'] = hist.get('option_entry')
                        signal['option_symbol'] = hist.get('option_symbol')
                        break
            
            # sync with real order execution price if possible
            if is_entry and self.live_positions:
                side = str(signal.get('type', '')).lower()
                opt_type = 'CE' if side == 'bullish' else 'PE'
                for p in self.live_positions:
                    if abs(p.get('netQty', 0)) > 0:
                        if (signal.get('option_symbol') and p.get('symbol') == signal.get('option_symbol')) or \
                           (str(p.get('symbol')).endswith(opt_type)):
                            signal['option_entry'] = p.get('avg_price')
                            signal['option_symbol'] = p.get('symbol')
                            signal['quantity'] = abs(p.get('netQty'))
                            break

            self.current_signal = signal
        
        # Add to history if not already there
        if not any(h.get('entry_time') == entry_time for h in self.signal_history):
            self.signal_history.append(signal)
            # BUG-15: sort by parsed datetime, not string — avoids lexicographic ordering bugs
            def _parse_ts(x):
                try:
                    return datetime.strptime(str(x.get('entry_time')).replace('-', '/'), "%Y/%m/%d %H:%M:%S")
                except Exception:
                    return datetime.min
            self.signal_history.sort(key=_parse_ts, reverse=True)
        else:
            # Update existing
            for i, hist in enumerate(self.signal_history):
                if hist.get('entry_time') == entry_time:
                    # ── State Protection Guard ─────────────────────────────────────────
                    # Once a trade is resolved (WIN/LOSS), we must NOT allow a stale pulse
                    # from the History-API-based main scanner to flip it back to ACTIVE.
                    # This happens because History API candles lag behind live orders.
                    existing_outcome = str(hist.get('outcome', ''))
                    new_outcome      = str(signal.get('outcome', ''))
                    is_terminal_old  = any(x in existing_outcome for x in ('WIN', 'LOSS', 'EXITED'))
                    is_active_new    = (new_outcome == 'ACTIVE') # ACTIVE_AVG is allowed to proceed
                    
                    if is_terminal_old and is_active_new:
                        continue

                    self.signal_history[i] = signal

        if already_handled:
            if is_entry:
                is_avg = signal.get('outcome') == 'ACTIVE_AVG'
                self.status_message = f"{'Average' if is_avg else 'Entry'} Signal: {str(signal.get('type')).upper()} @ {signal.get('entry')}"
            return
            
        if is_entry:
            # Check Age (Time Buffer & Stale signals)
            current_time = time.time()
            is_avg = signal.get('outcome') == 'ACTIVE_AVG'
            
            ts_to_check = entry_time
            if is_avg:
                # For averaging, entry_time is the start of the whole trade (old).
                # We want to check against when the averaging was triggered.
                ts_to_check = signal.get('average_time') or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            try:
                sig_ts = datetime.strptime(str(ts_to_check).replace('-', '/'), "%Y/%m/%d %H:%M:%S").timestamp()
            except:
                sig_ts = current_time
                
            buffer_mins = self.params.get('signal_buffer_mins', 10)
            buffer_ms = (buffer_mins * 60)
            has_open_position = len(self.live_positions) > 0
            
            resolution_secs = int(self.params.get('resolution', 5)) * 60

            # Detect if this signal was found on the live synthetic candle.
            # The synthetic bar's slot_start = (now // resolution) * resolution.
            # If entry_time == slot_start, the OB touch was detected live — it is
            # ALWAYS fresh regardless of buffer.  We only apply the age check for
            # signals whose OB candle has fully closed in the past.
            live_slot_start = (int(current_time) // resolution_secs) * resolution_secs
            is_live_candle_signal = (abs(sig_ts - live_slot_start) < 10)  # within 10s of slot boundary

            # BUGFIX-1: Don't apply the age check when a position is already open.
            # BUGFIX-3a: For ACTIVE_AVG, NEVER apply age or session-start checks.
            if is_avg or is_live_candle_signal:
                # Live synthetic candle signal — always considered fresh.
                # Averaging signals — always valid (position already open).
                is_too_old      = False
                is_before_start = False
            else:
                # Closed-candle OB signal — apply the staleness window.
                # Valid until: candle_open + resolution + buffer
                is_too_old      = (not has_open_position) and (current_time > (sig_ts + resolution_secs + buffer_ms))
                is_before_start = (sig_ts + resolution_secs) < (self.session_start_timestamp - buffer_ms)
            
            # For averaging, we EXPECT a position to be open — skip the last-close check
            # FIX-C: Give 1-candle tolerance so a signal whose candle opened at the
            # exact same timestamp as the previous trade closed isn't incorrectly expired.
            tolerance_secs = resolution_secs
            is_before_last_close = (not is_avg) and (sig_ts < (self.last_trade_closed_time - tolerance_secs))
            
            if is_too_old or is_before_start or is_before_last_close:
                age_mins = round((current_time - (sig_ts + resolution_secs)) / 60, 1)
                reason_str = "stale"
                if is_too_old: 
                    reason_str = f"Signal 5m old (max 5m)" if (resolution_secs == 300 and buffer_ms == 0) else f"Signal {age_mins}m old (max {buffer_mins}m)"
                    # Keep original log string for user familiarity but add internal detail
                    self.log(f"⚠️ Signal SKIPPED (Invalid): Signal {reason_str}. "
                             f"(sig_ts: {datetime.fromtimestamp(sig_ts).strftime('%H:%M:%S')}, "
                             f"current: {datetime.fromtimestamp(current_time).strftime('%H:%M:%S')}, "
                             f"buffer: {buffer_mins}m)")
                elif is_before_start: 
                    reason_str = "occurred before start"
                    self.log(f"⚠️ Signal SKIPPED (Invalid): Signal {reason_str}.")
                elif is_before_last_close: 
                    reason_str = "occurred while previous trade was open"
                    self.log(f"⚠️ Signal SKIPPED (Invalid): Signal {reason_str}.")
                
                self.ignored_signals.add(entry_time)
                self.handled_signals[signal_key] = 'EXPIRED'
                # BUG-08: prune handled_signals to avoid unbounded growth
                if len(self.handled_signals) > 500:
                    oldest_keys = list(self.handled_signals.keys())[:100]
                    for k in oldest_keys:
                        del self.handled_signals[k]
                signal['outcome'] = 'EXPIRED'
                if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                    self.current_signal = None
                return
                
            is_avg = signal.get('outcome') == 'ACTIVE_AVG'
            label = '📊 AVG ENTRY' if is_avg else '📶 ENTRY'
            self.log(f"{label} Signal: {str(signal.get('type')).upper()} @ {signal.get('entry')} | TGT: {signal.get('target')} | SL: {signal.get('sl')}")
            self.status_message = f"{'Average' if is_avg else 'Entry'} Signal: {str(signal.get('type')).upper()} @ {signal.get('entry')}"
            
            if self.auto_trade_enabled:
                if self.daily_loss_triggered:
                    self.log(f"🚫 ENTRY BLOCKED: Daily Loss Limit Hit")
                    self.ignored_signals.add(entry_time)
                    self.handled_signals[signal_key] = 'BLOCKED (DAILY LOSS)'
                    signal['outcome'] = 'BLOCKED (DAILY LOSS)'
                    if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                        self.current_signal = None
                elif self.halt_scanning_when_open and len(self.live_positions) > 0 and not is_avg:
                    self.log("🚫 ENTRY SKIPPED: Position already open. Signal Expired.")
                    self.ignored_signals.add(entry_time)
                    self.handled_signals[signal_key] = 'EXPIRED'
                    signal['outcome'] = 'EXPIRED'
                    if self.current_signal and self.current_signal.get('entry_time') == entry_time:
                        self.current_signal = None
                else:
                    target_symbol = None
                    qty_override = None
                    if is_avg:
                        side = str(signal.get('type', '')).lower()
                        opt_type = 'CE' if side == 'bullish' else 'PE'
                        matched = next((p for p in self.live_positions if str(p.get('symbol')).endswith(opt_type) and abs(p.get('netQty', 0)) > 0), None)
                        
                        if matched:
                            target_symbol = matched.get('symbol')
                            self.log(f"📊 Adding averaging leg to existing {target_symbol} position.")
                        else:
                            # MISSING INITIAL LEG!
                            base_qty = self.params.get('quantity', 65)
                            qty_override = base_qty * 2
                            target_symbol = signal.get('option_symbol') or signal.get('trade_symbol')
                            self.log(f"⚠️ Missing initial leg for averaging signal. Placing DOUBLE quantity ({qty_override}) to align with strategy.")
                    else:
                        # Initial entry — use signal's symbol if provided, otherwise engine will pick optimal strike
                        target_symbol = signal.get('option_symbol') or signal.get('trade_symbol')
                        
                    self.log(f"📊 Placing {'Average' if is_avg else 'Initial'} trade...")
                    entry_ok = self._place_order(signal, side_action=1, target_symbol=target_symbol, qty_override=qty_override)

                    if entry_ok:
                        # FIX-A: Only mark ENTERED when BUY was actually accepted by broker.
                        self.handled_signals[signal_key] = 'ENTERED'
                        self._last_entry_placed_time = time.time()  # Start the min-hold timer
                        # Clear stale auto-exit keys so a re-entry on the same OB can exit cleanly.
                        for _ov in ('WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG'):
                            _stale = f"auto_exit_{entry_time}_{signal.get('type')}_{_ov}"
                            if self.handled_signals.pop(_stale, None):
                                self.log(f"🔄 Cleared stale exit key ({_ov}) for re-entry on {entry_time}")
                    else:
                        # BUY rejected — expire the signal so no phantom SELL is attempted.
                        self.handled_signals[signal_key] = 'ORDER_FAILED'
                        self.ignored_signals.add(entry_time)
                        signal['outcome'] = 'ORDER_FAILED'
                        self.current_signal = None
                        self.log(f"❌ BUY order failed — signal marked ORDER_FAILED. No SELL will be attempted.")

                    # ── FAST TRADE: Atomic two-phase BUY + SELL ──────────────────────
                    # If the strategy already resolved this signal (WIN/LOSS/WIN_AVG/LOSS_AVG)
                    # before the engine could act, we know the exit has already happened on
                    # the index. Place the EXIT SELL immediately after the BUY in this same
                    # pulse — no waiting for the next 5-second scan. This prevents:
                    #   a) The original same-candle 5-second entry+exit bug
                    #   b) Missing fast trades when the terminal restarts mid-session
                    if is_fast_trade and entry_ok:
                        fast_outcome = signal.get('fast_trade_outcome', '')
                        self.log(
                            f"⚡ FAST TRADE atomic exit: Placing immediate SELL for "
                            f"{fast_outcome} — no scan delay needed."
                        )
                        import time as _time
                        _time.sleep(1.5)  # brief pause for BUY to register at broker
                        # Rebuild signal with real outcome for the exit branch
                        exit_signal = signal.copy()
                        exit_signal['outcome'] = fast_outcome
                        # Find the position just placed
                        side = str(signal.get('type', '')).lower()
                        opt_type = 'CE' if side == 'bullish' else 'PE'
                        # Re-fetch positions to get the just-placed BUY
                        try:
                            pos_res = self.app_context.get_live_positions_internal() if hasattr(self.app_context, 'get_live_positions_internal') else {}
                            fresh_positions = pos_res.get('positions', [])
                        except Exception:
                            fresh_positions = self.live_positions
                        matched_ft = next(
                            (p for p in fresh_positions
                             if abs(p.get('netQty', p.get('qty', 0))) > 0
                             and str(p.get('symbol', '')).endswith(opt_type)), None
                        )
                        if matched_ft:
                            exit_qty = abs(matched_ft.get('netQty', matched_ft.get('qty', 0)))
                            self.log(f"📤 Fast trade EXIT SELL: {matched_ft.get('symbol')} ({exit_qty})")
                            self._place_order(exit_signal, -1, matched_ft.get('symbol'), exit_qty)
                        else:
                            self.log(
                                f"⚠️ Fast trade: BUY position not yet visible — exit will be handled next pulse via auto-exit path."
                            )
                        self._journal_trade(exit_signal)
                        exit_key = f"auto_exit_{entry_time}_{signal.get('type')}_{fast_outcome}"
                        self.handled_signals[exit_key] = 'AUTO_EXITED'
                        self.current_signal = None
            else:
                self.handled_signals[signal_key] = 'ENTERED'

            # ── Dispatch ENTRY/AVERAGE Alert ──
            # Only if not already handled and passed all age/halt filters above
            alert_id = f"ALERT_{signal_key}"
            if alert_id not in self.handled_alerts:
                alert_type = "AVERAGE" if is_avg else "ENTRY"
                if hasattr(self.app_context, 'send_signal_alert_internal'):
                    self.app_context.send_signal_alert_internal(signal, alert_type)
                else:
                    email_utils.send_signal_email(signal, alert_type)
                    whatsapp_utils.send_whatsapp_alert(signal, alert_type)
                self.handled_alerts.add(alert_id)
        else:
            self.handled_signals[signal_key] = 'DISPLAYED'

    def _place_order(self, signal: dict, side_action: int, target_symbol: str = None, qty_override: int = None) -> bool:
        """Place a BUY or SELL order. Returns True if the order was accepted by the broker, False otherwise."""
        action_label = 'ENTRY BUY' if side_action == 1 else 'EXIT SELL'
        self.log(f"⏳ Placing {action_label} order...")
        
        payload = {
            "symbol": self.params.get('symbol'),
            "side": signal.get('type'),
            "qty": qty_override if qty_override else self.params.get('quantity'),
            "order_type": self.params.get('orderType', 'MARKET'),
            "product_type": self.params.get('productType', 'INTRADAY'),
            "expiry_ts": self.params.get('expiry'),
            "side_action": side_action,
            "target_option_symbol": target_symbol,
            "strike_offset": self.params.get('strike_offset', 100)
        }
        
        if hasattr(self.app_context, 'place_order_internal'):
            res = self.app_context.place_order_internal(payload)
            if res.get('success'):
                self.log(f"✅ Order Executed! ID: {res.get('order_id')} — {res.get('details')}")
                return True
            else:
                self.log(f"❌ Order Failed: {res.get('message')}")
                if 'response' in res:
                    self.log(f"🔍 Rejection Details: {res.get('response')}")
                return False
        else:
            self.log("❌ Cannot place order: Internal context missing.")
            return False

    def _journal_trade(self, signal: dict):
        payload = {
            "entry_time": signal.get('entry_time'),
            "exit_time": signal.get('exit_time') or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "strategy": "SMC Live",
            "setup": f"{str(signal.get('type')).upper()} OB" if signal.get('type') else "Manual Exit",
            "type": signal.get('type', ''),
            "trade_symbol": self.params.get('symbol'),
            "spot_entry": signal.get('entry'),
            "spot_target": signal.get('target', 0),
            "spot_sl": signal.get('sl', 0),
            "spot_exit": signal.get('exit_price', 0),
            "option_symbol": signal.get('option_symbol', ''),
            "option_entry": signal.get('option_entry', 0),
            "option_exit": signal.get('option_exit', 0),
            "quantity": signal.get('quantity', self.params.get('quantity', 65)),
            "outcome": signal.get('outcome', ''),
            "option_points": signal.get('points', 0),
            "notes": "Force closed" if signal.get('outcome') == 'MANUAL' else "Auto-resolved"
        }
        
        if hasattr(self.app_context, 'journal_trade_internal'):
            self.app_context.journal_trade_internal(payload)
            self.log("📓 Trade journalled.")

def get_engine_v2(app_context=None) -> LiveTradingEngineV2:
    """Return the singleton V2 engine instance. Thread-safe."""
    global engine_instance_v2
    with _engine_lock_v2:
        if engine_instance_v2 is None:
            engine_instance_v2 = LiveTradingEngineV2(app_context)
    return engine_instance_v2
