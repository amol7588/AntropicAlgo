"""
compare_today_signals.py
──────────────────────────────────────────────────────────────────────────────
Fetches today's NIFTY candle data and runs BOTH engines side by side:

  1. BacktestTradingEngine   → "What the Backtest tab shows"
  2. process_smc_strategy    → "What the Live Terminal's scanner sees"
  3. Live-engine gate sim    → "What _handle_signal() would have allowed"
     Simulates ALL live-only filters:
       - session_start_ts boundary (signals before start are rejected)
       - halt_scanning_when_open (no new entries while position is open)
       - Cold-start TIER classification (FAST TRADE vs MISSED_ENTRY)
       - is_too_old / is_before_last_close age checks

Run from backend_ws directory:
    python compare_today_signals.py

To simulate a specific session start time (e.g., cold-start at 12:28):
    Set SESSION_STARTED_AT below, e.g.:
        SESSION_STARTED_AT = datetime(2026, 4, 7, 12, 28, 0)
"""

import sys
import os
import time
from datetime import datetime, timedelta
from typing import List, Dict, Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fyers_config
from backtest_engine import BacktestTradingEngine
from main import SmcBacktestRequest, process_smc_strategy

# ── Config ────────────────────────────────────────────────────────────────────
SYMBOL      = "NSE:NIFTY50-INDEX"
RESOLUTION  = "5"
LOOKBACK_DAYS = 7      # Must match engine's days_to_check
SIGNAL_BUFFER_MINS = 10

# Set to a specific datetime to simulate a cold-start, e.g.:
#   SESSION_STARTED_AT = datetime(2026, 4, 7, 12, 28, 0)
# Leave None to default to today's market open (9:15 AM IST).
SESSION_STARTED_AT = None

# Cold-start FAST TRADE tier thresholds — must match main.py values
FAST_TRADE_WINDOW_SECS = int(RESOLUTION) * 60 * 1   # 1 candle = 300s
RECOVERY_WINDOW_SECS   = 30 * 60                     # 30 minutes

PARAMS = {
    "symbol":          SYMBOL,
    "resolution":      RESOLUTION,
    "quantity":        65,
    "delta":           0.60,
    "target":          20.0,
    "stop_loss":       40.0,
    "avg_trigger":     20.0,
    "avg_sl":          20.0,
    "enable_averaging": True,
    "start_time":      "09:15",
    "end_time":        "15:25",
    "strike_offset":   100,
    "signal_buffer_mins": SIGNAL_BUFFER_MINS,
    "halt_scanning_when_open": True,
}

SEP = "─" * 72

def ts(dt_str):
    """Parse datetime string to timestamp."""
    try:
        return datetime.strptime(str(dt_str).replace("-", "/"), "%Y/%m/%d %H:%M:%S").timestamp()
    except Exception:
        return 0.0

def fmt(dt_str, width=19):
    return str(dt_str)[:width].ljust(width)

def outcome_icon(o):
    icons = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "WIN_AVG": "✅ WIN_AVG",
             "LOSS_AVG": "❌ LOSS_AVG", "ACTIVE": "🔵 ACTIVE", "ACTIVE_AVG": "🔵 ACTIVE_AVG",
             "MISSED_ENTRY": "⏭️  MISSED", "EXPIRED": "⏭️  EXPIRED"}
    return icons.get(o, f"? {o}")

# ── Fetch candles ─────────────────────────────────────────────────────────────
def fetch_candles() -> List[Dict[str, Any]]:
    print(f"\n📡 Fetching {LOOKBACK_DAYS}-day history for {SYMBOL} @ {RESOLUTION}m...")
    fyers = fyers_config.get_fyers_session()
    now   = datetime.now()
    res   = fyers.history({
        "symbol":      SYMBOL,
        "resolution":  RESOLUTION,
        "date_format": 1,
        "range_from":  (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d"),
        "range_to":    now.strftime("%Y-%m-%d"),
        "cont_flag":   1,
    })
    if res.get("s") != "ok":
        print(f"❌ Fyers error: {res.get('message')}")
        sys.exit(1)
    candles = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]}
               for c in res.get("candles", [])]
    today   = now.strftime("%Y-%m-%d")
    today_c = [c for c in candles if datetime.fromtimestamp(c["time"]).strftime("%Y-%m-%d") == today]
    print(f"   Total candles : {len(candles)}")
    print(f"   Today's candles: {len(today_c)} (as of {now.strftime('%H:%M:%S')})")
    return candles

# ── Engine 1: BacktestTradingEngine ──────────────────────────────────────────
def run_backtest(candles):
    print(f"\n{SEP}")
    print("📊  ENGINE 1 — BacktestTradingEngine  (Backtest Tab)")
    print(SEP)
    params = PARAMS.copy()
    params["date_from"] = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    params["date_to"]   = datetime.now().strftime("%Y-%m-%d")
    engine  = BacktestTradingEngine(params)
    results = engine.run(candles)
    log     = results["trade_log"]
    today   = datetime.now().strftime("%Y-%m-%d")
    today_log = [t for t in log if str(t.get("entry_time", "")).startswith(today)]

    print(f"  Total trades in range : {len(log)}")
    print(f"  Today's trades        : {len(today_log)}")
    print()
    if today_log:
        print(f"  {'Entry Time':<20} {'Type':<10} {'Entry':>8} {'Target':>8} {'SL':>8} {'Outcome':<14} {'Pts':>6}")
        print(f"  {'─'*20} {'─'*10} {'─'*8} {'─'*8} {'─'*8} {'─'*14} {'─'*6}")
        for t in reversed(today_log):
            print(f"  {fmt(t.get('entry_time')):<20} "
                  f"{str(t.get('type',''))[:9]:<10} "
                  f"{t.get('entry', 0):>8.2f} "
                  f"{t.get('target', 0):>8.2f} "
                  f"{t.get('sl', 0):>8.2f} "
                  f"{outcome_icon(t.get('outcome','')):<14} "
                  f"{t.get('points', 0):>+6.2f}")
    else:
        print("  (no trades today)")
    return today_log

# ── Engine 2: process_smc_strategy  ──────────────────────────────────────────
def run_live_strategy(candles, session_start: datetime = None):
    print(f"\n{SEP}")
    print("📡  ENGINE 2 — process_smc_strategy  (Live Terminal Scanner)")
    print(SEP)
    now    = datetime.now()
    today  = now.strftime("%Y-%m-%d")

    # Pass session_start_ts so process_smc_strategy applies the same boundary
    # filter the live engine uses. Without this, signals before session start
    # would appear as ACTIVE in the comparison but be filtered live.
    session_start_ts = session_start.timestamp() if session_start else None

    req    = SmcBacktestRequest(
        symbol       = SYMBOL,
        resolution   = RESOLUTION,
        date_from    = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d"),
        date_to      = today,
        session_start_ts = session_start_ts,
        **{k: v for k, v in PARAMS.items()
           if k not in ("symbol", "resolution", "date_from", "date_to")},
    )
    log        = process_smc_strategy(candles, req)
    today_log  = [t for t in log if str(t.get("entry_time", "")).startswith(today)]

    print(f"  Session start    : {session_start.strftime('%H:%M:%S') if session_start else 'not set (no boundary filter)'}")
    print(f"  Total trades in range : {len(log)}")
    print(f"  Today's trades        : {len(today_log)}")
    print()
    if today_log:
        print(f"  {'Entry Time':<20} {'Type':<10} {'Entry':>8} {'Target':>8} {'SL':>8} {'Outcome':<14} {'Pts':>6}")
        print(f"  {'─'*20} {'─'*10} {'─'*8} {'─'*8} {'─'*8} {'─'*14} {'─'*6}")
        for t in today_log:
            print(f"  {fmt(t.get('entry_time')):<20} "
                  f"{str(t.get('type',''))[:9]:<10} "
                  f"{t.get('entry', 0):>8.2f} "
                  f"{t.get('target', 0):>8.2f} "
                  f"{t.get('sl', 0):>8.2f} "
                  f"{outcome_icon(t.get('outcome','')):<14} "
                  f"{t.get('points', 0):>+6.2f}")
    else:
        print("  (no trades today)")
    return today_log

# ── Engine 3: Simulate _handle_signal() gates ─────────────────────────────────
def simulate_live_gates(live_signals, session_start: datetime = None):
    """
    Simulate what _handle_signal() would have allowed given a session start time.

    Gates applied (in priority order):
      1. is_before_start:       sig closed before (session_start - buffer)
      2. is_too_old:            sig closed > buffer_mins ago (no open position)
      3. is_before_last_close:  sig opened while previous trade was still open
      4. halt_scanning_when_open: new ACTIVE entry while simulated position is open
      5. cold-start TIER:
           TIER-1 (< execute_window_secs): FAST TRADE — would execute
           TIER-2 (execute – recovery):   MISSED_ENTRY (recovery SELL only if pos open)
           TIER-3 (> recovery_window):    Stale skip
    """
    print(f"\n{SEP}")
    print("🔬  ENGINE 3 — _handle_signal() Gate Simulation (Full Live Filter Stack)")
    print(f"    Session start: {session_start.strftime('%H:%M:%S') if session_start else 'not set (no boundary filter)'}")
    print(f"    Buffer       : {SIGNAL_BUFFER_MINS} min")
    print(f"    FAST TRADE   : ≤{FAST_TRADE_WINDOW_SECS}s old at session start")
    print(f"    Recovery     : {FAST_TRADE_WINDOW_SECS}s – {RECOVERY_WINDOW_SECS}s old")
    print(SEP)

    now_ts      = datetime.now().timestamp()
    buffer_secs = SIGNAL_BUFFER_MINS * 60
    res_secs    = int(RESOLUTION) * 60
    sess_ts     = session_start.timestamp() if session_start else 0.0
    last_close  = 0.0    # simulated last trade close timestamp
    has_open    = False  # simulated position-open flag

    results = []
    for sig in live_signals:
        entry_ts = ts(sig.get("entry_time"))
        exit_ts  = ts(sig.get("exit_time", ""))
        outcome  = sig.get("outcome", "")
        is_avg   = outcome == "ACTIVE_AVG"
        is_entry = outcome in ("ACTIVE", "ACTIVE_AVG")
        is_resolved = outcome in ("WIN", "LOSS", "WIN_AVG", "LOSS_AVG")

        # Candle-close timestamp for staleness checks
        candle_close_ts = entry_ts + res_secs
        gate = None

        if is_entry:
            age_at_start = (sess_ts - candle_close_ts) if sess_ts > 0 else 0
            age_now      = now_ts - candle_close_ts
            age_mins_now = round(age_now / 60, 1)

            is_before_start  = (not is_avg) and (sess_ts > 0) and (candle_close_ts < (sess_ts - buffer_secs))
            is_too_old       = (not is_avg) and (not has_open) and (now_ts > candle_close_ts + buffer_secs)
            is_before_lclose = (not is_avg) and (entry_ts < (last_close - res_secs))
            halt_blocked     = (not is_avg) and has_open and PARAMS.get("halt_scanning_when_open", True)

            if is_before_lclose:
                close_str = datetime.fromtimestamp(last_close).strftime('%H:%M:%S') if last_close else "?"
                gate = f"EXPIRED — occurred before last close ({close_str})"
            elif is_before_start:
                gate = f"EXPIRED — before session start (signal closed {round(age_at_start/60, 1)}m before start)"
            elif halt_blocked:
                gate = "EXPIRED — halt_scanning_when_open: position already open"
            elif is_too_old:
                gate = f"EXPIRED — {age_mins_now}m old (max {SIGNAL_BUFFER_MINS}m)"
            else:
                gate = "✅ ALLOWED — within buffer window, no active position"

        elif is_resolved:
            # Resolved signal: check if it's a FAST TRADE (< execute_window at session start),
            # recovery (execute–recovery window), or stale skip.
            age_at_start = (sess_ts - exit_ts) if (sess_ts > 0 and exit_ts > 0) else (now_ts - exit_ts if exit_ts > 0 else 0)

            # Was a BUY placed by the simulated engine for this entry?
            entry_key = str(sig.get("entry_time", ""))[:19]
            entry_was_placed = any(
                r.get("entry_key") == entry_key and r.get("allowed")
                for r in results
            )

            if entry_was_placed:
                gate = "✅ AUTO-EXIT — BUY was placed this session, SELL executed"
            elif sess_ts > 0 and exit_ts > 0:
                if age_at_start <= FAST_TRADE_WINDOW_SECS:
                    gate = f"⚡ FAST TRADE — resolved {round(age_at_start)}s before start (≤{FAST_TRADE_WINDOW_SECS}s window)"
                elif age_at_start <= RECOVERY_WINDOW_SECS:
                    if has_open:
                        gate = f"🔄 RECOVERY SELL — resolved {round(age_at_start/60, 1)}m ago, position open"
                    else:
                        gate = f"⏭️  MISSED_ENTRY — resolved {round(age_at_start/60, 1)}m ago (past {FAST_TRADE_WINDOW_SECS}s fast-trade window, no position)"
                else:
                    gate = f"⏭️  STALE SKIP — resolved {round(age_at_start/60, 1)}m ago (>{RECOVERY_WINDOW_SECS//60}m recovery window)"
            else:
                # No session_start context — fall back to current-time-based check
                age_now = now_ts - exit_ts if exit_ts > 0 else 0
                if entry_was_placed:
                    gate = "✅ AUTO-EXIT — BUY was placed, SELL executed"
                else:
                    gate = f"⏭️  MISSED ENTRY — not entered, no SELL placed (resolved {round(age_now/60,1)}m ago)"
        else:
            gate = f"  (outcome={outcome}, not simulated)"

        # Update simulated state after allowed entries
        allowed = "✅" in gate or "⚡" in gate
        if allowed and is_entry and not is_avg:
            has_open = True
        if is_resolved or (allowed and is_entry):
            if exit_ts > last_close:
                last_close = exit_ts
        if is_resolved and entry_was_placed if is_resolved else False:
            has_open = False

        results.append({**sig, "gate": gate, "allowed": allowed, "entry_key": str(sig.get("entry_time", ""))[:19]})

    # Print gate simulation table
    print(f"\n  {'Entry Time':<20} {'Outcome':<14} {'Gate Result'}")
    print(f"  {'─'*20} {'─'*14} {'─'*50}")
    for r in results:
        print(f"  {fmt(r.get('entry_time')):<20} "
              f"{outcome_icon(r.get('outcome','')):<14} "
              f"{r.get('gate','')}")

    allowed_count = sum(1 for r in results if r.get("allowed"))
    print(f"\n  Would execute: {allowed_count} / {len(results)} signals")
    return results

# ── Divergence Table ──────────────────────────────────────────────────────────
def print_divergence_table(bt_signals, live_signals, gate_results):
    """
    Print a per-signal divergence table showing:
      entry_time | backtest_outcome | live_strategy_outcome | gate_result | reason
    """
    print(f"\n{SEP}")
    print("📋  DIVERGENCE TABLE — Per-Signal Breakdown")
    print(SEP)

    # Index by entry_time (first 19 chars)
    bt_map   = {str(t.get("entry_time", ""))[:19]: t for t in bt_signals}
    live_map = {str(t.get("entry_time", ""))[:19]: t for t in live_signals}
    gate_map = {str(r.get("entry_time", ""))[:19]: r for r in gate_results}

    all_times = sorted(
        set(bt_map.keys()) | set(live_map.keys()) | set(gate_map.keys())
    )

    divergence_count = 0
    rows = []
    for et in all_times:
        bt   = bt_map.get(et)
        live = live_map.get(et)
        gate = gate_map.get(et)

        bt_out   = bt.get("outcome",   "—")   if bt   else "—"
        live_out = live.get("outcome", "—")   if live else "—"
        gate_str = gate.get("gate",    "—")   if gate else "—"

        # Diverged if backtest saw an executed trade but live/gate didn't allow it
        bt_traded   = bt_out   in ("WIN", "LOSS", "WIN_AVG", "LOSS_AVG", "ACTIVE", "ACTIVE_AVG")
        gate_missed = gate and not gate.get("allowed") and ("MISSED" in gate_str or "EXPIRED" in gate_str or "STALE" in gate_str)

        is_diverged = bt_traded and gate_missed
        if is_diverged:
            divergence_count += 1
        rows.append((et, bt_out, live_out, gate_str, is_diverged))

    print(f"\n  {'Entry Time':<20} {'BT Outcome':<14} {'Live Outcome':<14} {'Gate / Reason'}")
    print(f"  {'─'*20} {'─'*14} {'─'*14} {'─'*46}")
    for et, bt_out, live_out, gate_str, diverged in rows:
        flag = "⚠️ " if diverged else "   "
        print(f"  {flag}{et:<18} {outcome_icon(bt_out):<14} {outcome_icon(live_out):<14} {gate_str[:60]}")

    print(f"\n  Total signals   : {len(all_times)}")
    print(f"  Divergences     : {divergence_count}  (backtest traded but live skipped)")
    if divergence_count == 0:
        print("  🎯 No divergences found — live and backtest are aligned.")
    else:
        print("  ⚠️  See flagged rows above for the skip reason per signal.")

# ── Comparison ────────────────────────────────────────────────────────────────
def compare(bt_signals, live_signals):
    print(f"\n{SEP}")
    print("🔍  COMPARISON — Backtest vs Live Strategy")
    print(SEP)

    bt_times   = {str(t.get("entry_time"))[:19] for t in bt_signals}
    live_times = {str(t.get("entry_time"))[:19] for t in live_signals}

    in_both   = bt_times & live_times
    bt_only   = bt_times - live_times
    live_only = live_times - bt_times

    print(f"\n  ✅ Matching entry times ({len(in_both)}): ", sorted(in_both) or "(none)")
    print(f"  📊 Backtest-only  ({len(bt_only)}):  ", sorted(bt_only) or "(none)")
    print(f"  📡 Live-only      ({len(live_only)}): ", sorted(live_only) or "(none)")

    if not bt_only and not live_only:
        print("\n  🎯 PERFECT PARITY — Both engines produced identical entry times.")
    else:
        print("\n  ⚠️  Divergences found. Run the Gate Simulation (Engine 3) for per-signal reasons.")

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("=" * 72)
    print("  AlgoTrade — Backtest vs Live Entry Comparison")
    print(f"  Run time : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  Symbol   : {SYMBOL}  |  Resolution: {RESOLUTION}m  |  Lookback: {LOOKBACK_DAYS}d")
    print("=" * 72)

    # Determine session start time for simulation
    today = datetime.now().date()
    if SESSION_STARTED_AT is not None:
        session_start = SESSION_STARTED_AT
        print(f"\n  ⚙️  Using configured SESSION_STARTED_AT: {session_start.strftime('%Y-%m-%d %H:%M:%S')}")
    else:
        session_start = datetime(today.year, today.month, today.day, 9, 15, 0)
        print(f"\n  ⚙️  Using default session start (market open): {session_start.strftime('%H:%M:%S')}")
    print(f"  ⚙️  Buffer: {SIGNAL_BUFFER_MINS}m  |  FAST TRADE window: {FAST_TRADE_WINDOW_SECS}s  |  Recovery: {RECOVERY_WINDOW_SECS//60}m")

    candles    = fetch_candles()
    bt_today   = run_backtest(candles)
    live_today = run_live_strategy(candles, session_start=session_start)
    compare(bt_today, live_today)

    # Full gate simulation with all live filters
    gate_results = simulate_live_gates(live_today, session_start=session_start)

    # Divergence table: backtest vs live vs gate
    print_divergence_table(bt_today, live_today, gate_results)

    print(f"\n{'=' * 72}")
    print("  Done.")
    print("=" * 72)

if __name__ == "__main__":
    main()
