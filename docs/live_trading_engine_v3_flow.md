# LiveTradingEngineV3 — Flow Diagram

## 1. Pulse Flow (called by UI every 5 seconds)

```mermaid
flowchart TD
    UI([UI polls /pulse every 5s]) --> PULSE[pulse]

    PULSE --> POLL[_poll_market_data\nFetch LTP → update live_spot_price\nUpdate intra-candle high/low]
    POLL --> RESET[_check_daily_reset\nNew calendar day?\nReset trades_today, pnl,\nprocessed_bar_times]
    RESET --> EOD{_is_eod?\ntime >= end_time}

    EOD -- Yes --> HANDLE_EOD[_handle_eod\nstop_session\nis_day_done = True]
    HANDLE_EOD --> RETURN_STATUS([Return status])

    EOD -- No --> FETCH_POS[_fetch_and_evaluate_positions\nFetch broker positions\nUpdate live_positions\nUpdate daily_realized_pnl]
    FETCH_POS --> RISK[_evaluate_risk_limits\nPer-trade P&L check\nDaily loss check]
    RISK --> BOUNDARY{New candle\nboundary?\nAND settled 10s?}

    BOUNDARY -- Yes --> CANDLES[_update_candles_and_obs\nFetch 7-day history\nRecompute order_blocks]
    CANDLES --> BUILD_SYNTH[_build_synthetic_bar\nForm current candle from\nLTP + intra-candle H/L]
    BUILD_SYNTH --> PROCESS_ALL[_process_bars\nclosed bars + synthetic]
    PROCESS_ALL --> UPDATE_TS[last_scanned_candle_time = boundary]

    BOUNDARY -- No,\ncurrent_trade open --> BUILD_SYNTH2[_build_synthetic_bar]
    BUILD_SYNTH2 --> PROCESS_SYNTH[_process_bars\nsynthetic only]
    BOUNDARY -- No,\nno open trade --> IDLE[Idle — no action]

    UPDATE_TS --> RETURN_STATUS
    PROCESS_SYNTH --> RETURN_STATUS
    IDLE --> RETURN_STATUS
```

---

## 2. Bar-by-Bar Loop (_process_bars)

```mermaid
flowchart TD
    START([_process_bars\nreceives list of bars]) --> LOOP{Next bar}

    LOOP -- done --> SUMMARY[Log: N new live bars processed]
    SUMMARY --> END([Return])

    LOOP --> SKIP1{Already in\nprocessed_bar_times?}
    SKIP1 -- Yes --> LOOP
    SKIP1 -- No --> SKIP2{Pre-session\nhistorical bar?\nbar_time+bar_secs <= session_start}
    SKIP2 -- Yes --> MARK1[Mark processed\nno order] --> LOOP
    SKIP2 -- No --> SKIP3{Outside\ntrading hours?}
    SKIP3 -- Yes --> MARK2[Mark processed] --> LOOP
    SKIP3 -- No --> SKIP4{is_daily_halted?}
    SKIP4 -- Yes --> MARK3[Mark processed] --> LOOP
    SKIP4 -- No --> COUNT[new_live_bars++]

    COUNT --> TRADE{current_trade\nexists?}

    TRADE -- No,\nentry scan --> SYNTH1{Is synthetic\nbar?}
    SYNTH1 -- Yes --> LOOP
    SYNTH1 -- No --> OB_SCAN[Scan order_blocks\nfor OB touch]
    OB_SCAN --> TRIGGERED{OB triggered?}
    TRIGGERED -- No --> NO_SIG[Mark processed\nLog: scanned, no OB touch] --> LOOP
    TRIGGERED -- Yes --> ENTRY[_on_entry_signal\nentry_price = bar.close] --> MARK4[Mark processed\nbreak] --> LOOP

    TRADE -- Yes,\nposition mgmt --> AVG{Check averaging\nif not averaged yet\nand enable_averaging}
    AVG -- Bullish:\nlow <= entry - avg_trigger\nBearish:\nhigh >= entry + avg_trigger --> ON_AVG[_on_average_signal\nUpdate SL & target\nPlace avg BUY]
    AVG -- No trigger --> EXIT_CHECK

    ON_AVG --> EXIT_CHECK{Check exit\non same bar}
    EXIT_CHECK -- Bullish: high >= target\nBearish: low <= target --> WIN[outcome = WIN / WIN_AVG]
    EXIT_CHECK -- Bullish: low <= sl\nBearish: high >= sl --> LOSS[outcome = LOSS / LOSS_AVG]
    EXIT_CHECK -- Neither --> NO_EXIT[Mark processed] --> LOOP

    WIN --> ON_EXIT[_on_exit_signal]
    LOSS --> ON_EXIT
    ON_EXIT --> CLEAR[current_trade = None\ncurrent_signal = None]
    CLEAR --> HALT_CHECK[_check_daily_halt]
    HALT_CHECK --> MARK5[Mark processed] --> LOOP
```

---

## 3. Entry Signal (_on_entry_signal)

```mermaid
flowchart TD
    START([_on_entry_signal\nbar, sig_type, entry_price]) --> BUILD[Build trade dict\nentry, target, sl,\nhas_averaged=False]
    BUILD --> LOG1[Log: ENTRY Signal]
    LOG1 --> AUTO{auto_trade\n_enabled?}

    AUTO -- No --> DISPLAY[Set current_trade\nAdd to signal_history\nLog: AUTO-TRADE OFF\nSignals today: N]
    DISPLAY --> ALERT1[_send_alert ENTRY] --> END([Return])

    AUTO -- Yes --> LOSS_CHECK{daily_loss\n_triggered?}
    LOSS_CHECK -- Yes --> BLOCKED[Log: ENTRY BLOCKED] --> END

    LOSS_CHECK -- No --> PLACE[_place_order_v3\nside_action=1, target_symbol=None\nBroker resolves strike]

    PLACE --> OK{Order\nsuccess?}
    OK -- No --> FAIL[Log: BUY failed\ncurrent_trade NOT set\nbar marked processed — no retry] --> END
    OK -- Yes --> SET[trade.option_symbol = res.option_symbol\ntrade.option_entry = res.ltp\ncurrent_trade = trade\ntrades_today++\nAdd to signal_history\nLog: BUY placed | Signals today: N]
    SET --> ALERT2[_send_alert ENTRY] --> END
```

---

## 4. Averaging (_on_average_signal)

```mermaid
flowchart TD
    START([_on_average_signal\nbar, trade]) --> LOG1[Log: AVERAGING triggered\nNew SL, New TGT]

    LOG1 --> AUTO{auto_trade\n_enabled?}

    AUTO -- No --> DISPLAY[trade.outcome = ACTIVE_AVG\n_send_alert AVERAGE] --> SYNC[current_signal = trade] --> END([Return])

    AUTO -- Yes --> PLACE[_place_order_v3\nside_action=1\ntarget_symbol = trade.option_symbol\nSame strike — add to existing position]

    PLACE --> OK{Order\nsuccess?}

    OK -- Yes --> UPDATE[trade.quantity += qty\n★ doubles qty for SELL\ntrade.outcome = ACTIVE_AVG\nLog: AVG BUY placed | Total qty: N]
    UPDATE --> ALERT[_send_alert AVERAGE] --> SYNC

    OK -- No --> REVERT[trade.has_averaged = False\ntrade.actual_avg_price = None\nRestore original SL & target\nLog: AVG BUY failed — reverted]
    REVERT --> SYNC
```

---

## 5. Exit Signal (_on_exit_signal)

```mermaid
flowchart TD
    START([_on_exit_signal\nbar, trade, exit_price, outcome]) --> STAMP[trade.outcome = outcome\ntrade.exit_time = bar.time]

    STAMP --> PTS{trade.has_averaged?}
    PTS -- Yes --> PTS_AVG[pts = leg1_pts + leg2_pts\nmultiplied by delta]
    PTS -- No --> PTS_SIMPLE[pts = exit - entry\nmultiplied by delta]

    PTS_AVG --> LOG1[Log: EXIT outcome | pts | price]
    PTS_SIMPLE --> LOG1

    LOG1 --> AUTO{auto_trade AND\noption_symbol set?}

    AUTO -- Yes --> SELL[_place_order_v3\nside_action=-1\nqty = trade.quantity\n★ correct qty after avg fix]
    SELL --> SELL_OK{SELL\nsuccess?}
    SELL_OK -- No --> WARN[Log: 🚨 SELL FAILED\nmanual close required!]
    SELL_OK -- Yes --> PNL
    WARN --> PNL

    AUTO -- No --> PNL[Update P&L\ncash = pts × qty\ndaily_realized_pnl += cash]

    PNL --> HIST[Update signal_history]
    HIST --> JOURNAL[_journal_trade]
    JOURNAL --> ALERT[_send_alert EXIT]
    ALERT --> GUARD[max_loss_triggered = False\nreset for next trade]
    GUARD --> END([Return\ncaller sets current_trade = None])
```

---

## 6. Risk Management (_evaluate_risk_limits)

```mermaid
flowchart TD
    START([_evaluate_risk_limits]) --> LIVE{is_live?}
    LIVE -- No --> END([Return])

    LIVE -- Yes --> PNL[_get_current_trade_pnl\nSum unrealized P&L\nfrom live_positions]

    PNL --> PER{enable_per_trade\n_max_loss AND\nnot max_loss_triggered AND\nactive positions > 0}

    PER -- Yes --> PER_CHECK{abs pnl >=\nqty × max_loss_points?}
    PER_CHECK -- Yes --> CLOSE1[max_loss_triggered = True\n_close_all_positions MAX_LOSS_EXIT\nLog: 🚨 PER-TRADE MAX LOSS]
    PER_CHECK -- No --> DAILY
    PER -- No --> DAILY

    CLOSE1 --> DAILY{enable_daily\n_max_loss AND\nnot daily_loss_triggered}

    DAILY -- Yes --> DAILY_CHECK{abs daily_pnl >=\nmax_daily_loss_amount?}
    DAILY_CHECK -- Yes --> CLOSE2[daily_loss_triggered = True\n_close_all_positions DAILY_LOSS_EXIT\n_halt_terminal_for_day\nSend daily limit alert]
    DAILY_CHECK -- No --> END
    DAILY -- No --> END
    CLOSE2 --> END
```

---

## 7. Session Lifecycle

```mermaid
flowchart LR
    INIT([Engine created]) --> READY[status: Ready V3]

    READY --> START[start_session\nLoad params\nFetch LTP\nBootstrap candles + OBs\nBootstrap open positions]
    START --> LIVE[is_live = True\nUI polls /pulse every 5s]

    LIVE --> PULSE_LOOP((Pulse loop\nsee diagrams 1-6))

    PULSE_LOOP --> EOD_STOP[EOD reached\nis_day_done = True\nauto-stop]
    PULSE_LOOP --> MANUAL_STOP[User clicks Stop\nstop_session]
    PULSE_LOOP --> HALT[Daily loss limit hit\nis_daily_halted = True\nauto-stop]

    EOD_STOP --> STOPPED[is_live = False]
    MANUAL_STOP --> STOPPED
    HALT --> STOPPED

    STOPPED --> RESET_BTN[User clicks Reset Guard\nreset_daily_guard\nClears halted + day_done flags]
    RESET_BTN --> READY
```
