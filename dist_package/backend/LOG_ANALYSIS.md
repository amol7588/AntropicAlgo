# 📊 Live Trading Log Analysis — 2026-04-02

## Timeline Summary

| Time | Event |
|------|-------|
| 09:07 | Server started |
| 09:08 | LiveEngine started, bootstrapped 225 candles |
| 09:08–10:10 | 13 candle pulses — 52 signals (all historical), zero today |
| 10:15 | First signal appears today — WIN_AVG @ 10:00 (already exited @ 10:10) |
| 10:15 | MISSED ENTRY #1: WIN_AVG — Entry: 10:00, Exit: 10:10, Exit age: 310s |
| 10:35 | MISSED ENTRY #2: WIN @ 10:15 — Exit: 10:30, Exit age: 310s |
| 10:50 | MISSED ENTRY #3: WIN_AVG @ 10:35 — Exit: 10:45, Exit age: 310s |
| 11:00 | MISSED ENTRY #4: WIN @ 10:50 — Exit: 10:55, Exit age: 310s |
| 11:25 | FIRST REAL ORDER: AVG ENTRY BULLISH @ 22235.7, OrderID: 26040200193244 |
| 11:25+ | Log flooded with FAST TRADE skipped spam (every 5 seconds) |

---

## Root Cause #1 — Engine started AFTER signals already fired

The engine started at 09:08 AM. All 4 missed signals triggered AND fully resolved
before the engine's 5-minute candle pulse could detect and act on them.

The engine polls on candle closes only. A signal is visible in the Fyers History API
only AFTER its full candle closes. These trades completed within 1-2 candles, so
the engine saw the EXIT before it could place the BUY.

Code path (main.py:1160): correctly routes as AUTO-EXIT with no metadata.
Engine (live_trading_engine.py:749): correctly logs MISSED ENTRY — no position open.

THIS IS CORRECT BEHAVIOR. Trades were genuinely missed because the engine could not
act in time. The journalling to Excel is also correct.

---

## Root Cause #2 — Repeat "Resolved trade" logging (main.py:1162)

After each MISSED ENTRY is journalled, the "`⚡ Resolved trade … treating as AUTO-EXIT`"
message fires AGAIN on every subsequent candle pulse within the 30-minute recovery window
(max_allowed_exit_age_secs = 1800s).

The engine-side guard (live_trading_engine.py:704-706) correctly blocks the SELL from
being placed again. But main.py logs UNCONDITIONALLY before the engine evaluates,
causing 3x repeat messages per signal over 30 minutes.

---

## Root Cause #3 — FAST TRADE skipped spam after 11:25

After the first real order fires at 11:25, the 4 previously resolved signals (now >1800s old)
fall into stale_resolved on every LTP sub-pulse (every 5 seconds). The logger at
main.py:1143 has NO deduplication guard, printing 4 lines every 5 seconds.
~130+ identical lines in 10 minutes.

---

## Missed Trade Financial Impact

| # | Signal   | Points | Missed P&L (65 lots) |
|---|----------|--------|----------------------|
| 1 | WIN_AVG  | 24.00  | Rs.1,560             |
| 2 | WIN      | 12.00  | Rs.780               |
| 3 | WIN_AVG  | 24.00  | Rs.1,560             |
| 4 | WIN      | 12.00  | Rs.780               |
| T | TOTAL    | 72.00  | Rs.4,680             |

---

## Fix 1 — Deduplicate "Resolved trade" logging (main.py)

Add a module-level set to log each signal only once:

    # At module level (near EOD_SENT_TODAY):
    RESOLVED_NO_METADATA_LOGGED: set = set()

    # Replace unconditional logger.info at main.py:1162:
    _log_key = f"{orig_outcome}_{fast_trade.get('entry_time')}"
    if _log_key not in RESOLVED_NO_METADATA_LOGGED:
        RESOLVED_NO_METADATA_LOGGED.add(_log_key)
        logger.info(
            f"⚡ Resolved trade ({orig_outcome} @ {fast_trade.get('entry_time')}) "
            f"with no metadata — treating as AUTO-EXIT. Exit age: {exit_age_s}s."
        )

---

## Fix 2 — Deduplicate "FAST TRADE skipped" logging (main.py)

    # At module level:
    STALE_TRADE_LOGGED: set = set()

    # Replace the for stale in stale_resolved loop at main.py:1143:
    for stale in stale_resolved:
        _sk = f"{stale.get('outcome')}_{stale.get('entry_time')}"
        if _sk not in STALE_TRADE_LOGGED:
            STALE_TRADE_LOGGED.add(_sk)
            logger.info(
                f"⏭️ FAST TRADE skipped ({stale.get('outcome')} @ {stale.get('entry_time')}): "
                f"Exit was {int(time.time() - get_exit_ts(stale))}s ago. Fully resolved."
            )

Reset both sets on engine restart by adding .clear() calls in the /start endpoint.

---

## Fix 3 — Reduce 30-minute recovery window to 2x resolution (main.py:1132)

    # Current:
    max_allowed_exit_age_secs = 30 * 60

    # Improved:
    resolution_mins = int(request.resolution) if request.resolution else 5
    max_allowed_exit_age_secs = resolution_mins * 60 * 2  # 10 min for 5-min chart

Why 2x: 1 candle for History API to reflect + 1 candle buffer for latency.
WARNING: Only reduce AFTER Fix 1 and Fix 2 are deployed.

---

## Fix 4 — Log a one-time summary at session start (live_trading_engine.py)

After first scan, emit a single summary line instead of per-signal spam:

    if missed_count > 0:
        self.log(
            f"WARNING SESSION START: {missed_count} signal(s) resolved before engine "
            f"started — journalled as MISSED ENTRIES. No broker orders placed."
        )

---

## Behavioral Assessment

| Behavior                                    | Correct? |
|---------------------------------------------|----------|
| MISSED ENTRY logged for pre-existing signals| YES      |
| Journalling missed trades to Excel          | YES      |
| Successful order placed at 11:25            | YES      |
| Duration alert email at 11:25:18            | YES      |
| Resolved trade repeating every 5 min        | BUG - Fix 1 |
| FAST TRADE skipped repeating every 5 sec    | BUG - Fix 2 |
| 30-min recovery window (excessively wide)   | WARN - Fix 3 |
