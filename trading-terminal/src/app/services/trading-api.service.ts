import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, Subject, timer } from 'rxjs';
import { switchMap, takeUntil } from 'rxjs/operators';
import { environment } from '../../environments/environment';

export interface LiveStatus {
    is_live: boolean;
    is_simulation: boolean;
    status_message: string;
    monitor_start_time: string;
    last_update: string;
    process_logs: string[];
    live_positions: any[];
    order_history: any[];
    current_signal: any | null;
    daily_realized_pnl: number;
    live_spot_price: number;
    signal_history: any[];
    is_daily_halted: boolean;
    is_day_done: boolean;
}

export interface StartSessionPayload {
    // ── Strategy ──────────────────────────────────────
    symbol: string;
    resolution: string;
    quantity: number;
    delta: number;
    target: number;
    stop_loss: number;
    avg_trigger: number;
    strike_offset: number;
    start_time: string;
    end_time: string;
    enable_averaging: boolean;
    signal_buffer_mins: number;
    // ── Order Execution ───────────────────────────────
    expiry?: number;
    orderType?: string;
    productType?: string;
    // ── Risk Controls ─────────────────────────────────
    max_loss_points: number;
    max_trade_limit: number;
    enable_per_trade_max_loss: boolean;
    enable_daily_max_loss: boolean;
    // ── Scanning Behaviour ────────────────────────────
    halt_scanning_when_open: boolean;
    min_hold_secs?: number;
    post_trade_cooldown_mins?: number;
    // ── Mode ──────────────────────────────────────────
    simulation_mode?: boolean;
}

export interface AdvancedBacktestPayload {
    symbol: string;
    resolution: string;
    date_from: string;
    date_to: string;
    quantity: number;
    delta: number;
    target: number;
    stop_loss: number;
    avg_trigger: number;
    avg_sl?: number;
    strike_offset: number;
    enable_averaging: boolean;
    start_time: string;
    end_time: string;
    signal_buffer_mins: number;
    max_loss_points: number;
    max_trade_limit: number;
    enable_per_trade_max_loss: boolean;
    enable_daily_max_loss: boolean;
    halt_scanning_when_open: boolean;
}

export interface BacktestResults {
    success: boolean;
    message?: string;
    trace?: string;
    results?: {
        performance?: {
            total_trades: number;
            wins: number;
            losses: number;
            win_rate: number;
            total_points: number;
            cash_pl: number;
            invested: number;
            roi: number;
            avg_per_trade: number;
            symbol?: string; // For scanner
        };
        trade_log?: any[];
    }
}

export interface RsiBacktestPayload {
    symbol: string;
    resolution: string;
    date_from: string;
    date_to: string;
    max_loss: number;
    max_price: number;
    rsi_period: number;
    oversold: number;
    overbought: number;
    stop_loss: number;
    rr_ratio: number;
    trailing_sl: boolean;
}

export interface RsiScanResults {
    success: boolean;
    message?: string;
    scan_results?: any[];
    total_scanned?: number;
    profitable_count?: number;
}

export interface NiftySmcBacktestPayload {
    symbol?: string;
    risk_per_trade: number;
    rr_ratio: number;
    resolution: string;
    lookback_days: number;
    trailing_sl?: boolean;
    trend_filter?: boolean;
    volume_filter?: boolean;
    gap_filter?: boolean;
    body_size_filter?: boolean;
    second_candle_confirm?: boolean;
    rsi_filter?: boolean;
    day_of_week_filter?: boolean;
    // ADR & VWAP Filters
    adr_filter?: boolean;
    adr_threshold?: number;
    vwap_filter?: boolean;
    strong_body_filter?: boolean;
    pdh_pdl_filter?: boolean;
    // ── ORB + VWAP (new) ──────────────────────────────────────────────────────
    orb_vwap_filter?: boolean;
    // ── Stock ADR% gate (new) ─────────────────────────────────────────────────
    stock_adr_filter?: boolean;
    stock_adr_min_pct?: number;
    // SMC-specific
    fvg_filter?: boolean;
    liquidity_sweep_filter?: boolean;
    session_filter?: boolean;
    premium_discount_filter?: boolean;
    atr_sl?: boolean;
    max_daily_loss?: number;
}

export interface SectorMomentumBacktestPayload {
    lookback_days: number;
    risk_per_trade: number;
    rr_ratio: number;
    resolution: string;
    rsi_period: number;
    trailing_sl: boolean;
}

export interface NiftySmcBacktestResults {
    success: boolean;
    summary: any[];
    trades: any[];
    message?: string;
}


@Injectable({
    providedIn: 'root'
})
export class TradingApiService {
    private baseUrl = environment.apiUrl;

    constructor(private http: HttpClient) { }

    getStatus(): Observable<{ success: boolean; status: LiveStatus }> {
        return this.http.get<{ success: boolean; status: LiveStatus }>(
            `${this.baseUrl}/api/live-trading-v3/status`
        );
    }

    /**
     * Opens a persistent WebSocket to /ws/live-trading.
     * The server pushes the full status payload every ~1 second.
     * Auto-reconnects after 3 s if the connection drops.
     * Call destroy$.next() / destroy$.complete() to close permanently.
     */
    getStatusWS(destroy$: Subject<void>): Observable<{ success: boolean; status: LiveStatus }> {
        console.warn('WebSocket connection (getStatusWS) has been disabled in favor of HTTP polling.');
        return new Observable(obs => obs.complete());
    }

    startSession(params: StartSessionPayload): Observable<{ success: boolean; message: string }> {
        return this.http.post<{ success: boolean; message: string }>(
            `${this.baseUrl}/api/live-trading-v3/start`,
            { params }
        );
    }

    updateConfig(params: Partial<StartSessionPayload>): Observable<{ success: boolean; applied: string[] }> {
        return this.http.patch<{ success: boolean; applied: string[] }>(
            `${this.baseUrl}/api/live-trading-v3/update-config`,
            { params }
        );
    }

    stopSession(): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v3/stop`,
            {}
        );
    }

    forceExit(symbol: string, qty: number, is_buy: boolean, avg_price: number, ltp: number): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v3/force-exit`,
            { symbol, qty, is_buy, avg_price, ltp }
        );
    }

    resetDailyGuard(): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v3/reset-daily-guard`,
            {}
        );
    }

    pulseLiveTrading(): Observable<{ success: boolean; timestamp: number; status?: LiveStatus }> {
        return this.http.post<{ success: boolean; timestamp: number; status?: LiveStatus }>(
            `${this.baseUrl}/api/live-trading-v3/pulse`,
            {}
        );
    }

    getOrders(): Observable<{ success: boolean; orders: any[] }> {
        return this.http.get<{ success: boolean; orders: any[] }>(
            `${this.baseUrl}/api/live-trading/orders`
        );
    }

    getExpiries(symbol: string): Observable<{ success: boolean; expiries: number[] }> {
        return this.http.get<{ success: boolean; expiries: number[] }>(
            `${this.baseUrl}/api/fyers/expiries?symbol=${symbol}`
        );
    }

    getSpotPrice(symbol: string): Observable<{ success: boolean; lp: number; message?: string }> {
        return this.http.get<{ success: boolean; lp: number; message?: string }>(
            `${this.baseUrl}/api/live-trading/spot/${symbol}`
        );
    }

    getMarketStatus(): Observable<{ open: boolean; message: string; time: string }> {
        return this.http.get<{ open: boolean; message: string; time: string }>(
            `${this.baseUrl}/api/fyers/market-status`
        );
    }

    getFyersLoginUrl(): Observable<{ success: boolean; login_url: string }> {
        return this.http.get<{ success: boolean; login_url: string }>(
            `${this.baseUrl}/api/fyers/login-url`
        );
    }

    getFyersStatus(): Observable<{ authenticated: boolean; client_id: string }> {
        return this.http.get<{ authenticated: boolean; client_id: string }>(
            `${this.baseUrl}/api/fyers/status`
        );
    }

    logoutFyers(): Observable<{ success: boolean; message: string }> {
        return this.http.post<{ success: boolean; message: string }>(
            `${this.baseUrl}/api/fyers/logout`,
            {}
        );
    }

    runAdvancedBacktest(payload: AdvancedBacktestPayload): Observable<BacktestResults> {
        return this.http.post<BacktestResults>(
            `${this.baseUrl}/api/fyers/smc-backtest`,
            payload
        );
    }

    runSMCLiveBacktest(payload: AdvancedBacktestPayload): Observable<BacktestResults> {
        return this.http.post<BacktestResults>(
            `${this.baseUrl}/api/fyers/smc-live-backtest`,
            payload
        );
    }

    // ── Live Engine V2 (independent instance) ───────────────────────────────
    startSessionV2(params: StartSessionPayload): Observable<{ success: boolean; message: string }> {
        return this.http.post<{ success: boolean; message: string }>(
            `${this.baseUrl}/api/live-trading-v2/start`, { params }
        );
    }

    stopSessionV2(): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v2/stop`, {}
        );
    }

    getStatusV2(): Observable<{ success: boolean; status: LiveStatus }> {
        return this.http.get<{ success: boolean; status: LiveStatus }>(
            `${this.baseUrl}/api/live-trading-v2/status`
        );
    }

    pulseLiveTradingV2(): Observable<{ success: boolean; timestamp: number; status?: LiveStatus }> {
        return this.http.post<{ success: boolean; timestamp: number; status?: LiveStatus }>(
            `${this.baseUrl}/api/live-trading-v2/pulse`, {}
        );
    }

    updateConfigV2(params: Partial<StartSessionPayload>): Observable<{ success: boolean; applied: string[] }> {
        return this.http.patch<{ success: boolean; applied: string[] }>(
            `${this.baseUrl}/api/live-trading-v2/update-config`, { params }
        );
    }

    forceExitV2(symbol: string, qty: number, is_buy: boolean, avg_price: number, ltp: number): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v2/force-exit`,
            { symbol, qty, is_buy, avg_price, ltp }
        );
    }

    resetDailyGuardV2(): Observable<{ success: boolean }> {
        return this.http.post<{ success: boolean }>(
            `${this.baseUrl}/api/live-trading-v2/reset-daily-guard`, {}
        );
    }

    downloadMqlEa(): Observable<Blob> {
        return this.http.get(`${this.baseUrl}/api/mql/download-ea`, { responseType: 'blob' });
    }

    runEmaBacktest(payload: AdvancedBacktestPayload): Observable<BacktestResults> {
        return this.http.post<BacktestResults>(
            `${this.baseUrl}/api/backtest/ema-retracement`,
            payload
        );
    }

    /**
     * Fetches OHLCV candles from Fyers history API.
     * Fyers API with date_format=1 expects YYYY-MM-DD strings for range_from/range_to.
     * @param symbol      e.g. "NSE:NIFTY50-INDEX"
     * @param resolution  e.g. "5" (minutes)
     * @param dateFrom    YYYY-MM-DD string — start date
     * @param dateTo      YYYY-MM-DD string — end date
     */
    getChartData(symbol: string, resolution: string, dateFrom: string, dateTo: string)
        : Observable<{ success: boolean; candles: any[]; count: number }> {
        return this.http.post<{ success: boolean; candles: any[]; count: number }>(
            `${this.baseUrl}/api/fyers/history`,
            {
                symbol,
                resolution,
                date_format: '1',
                range_from: dateFrom,
                range_to: dateTo,
                cont_flag: '1'
            }
        );
    }

    // ── MetaTrader 5 Bridge ──────────────────────────────────────────────────
    getMt5Status(): Observable<{ connected: boolean }> {
        return this.http.get<{ connected: boolean }>(`${this.baseUrl}/api/mt5/status`);
    }

    getMt5Account(): Observable<{ success: boolean; account?: any; message?: string }> {
        return this.http.get<{ success: boolean; account?: any; message?: string }>(`${this.baseUrl}/api/mt5/account`);
    }

    getMt5Positions(symbol?: string): Observable<{ success: boolean; positions: any[] }> {
        const url = symbol ? `${this.baseUrl}/api/mt5/positions?symbol=${symbol}` : `${this.baseUrl}/api/mt5/positions`;
        return this.http.get<{ success: boolean; positions: any[] }>(url);
    }

    reconnectMt5(): Observable<{ success: boolean; connected: boolean }> {
        return this.http.get<{ success: boolean; connected: boolean }>(`${this.baseUrl}/api/mt5/reconnect`);
    }

    runRsiBacktest(payload: RsiBacktestPayload): Observable<BacktestResults> {
        return this.http.post<BacktestResults>(
            `${this.baseUrl}/api/backtest/rsi`,
            payload
        );
    }

    runRsiNifty50Scanner(payload: RsiBacktestPayload): Observable<RsiScanResults> {
        return this.http.post<RsiScanResults>(
            `${this.baseUrl}/api/backtest/rsi-nifty50`,
            payload
        );
    }

    runNiftySmcBacktest(payload: NiftySmcBacktestPayload): Observable<NiftySmcBacktestResults> {
        return this.http.post<NiftySmcBacktestResults>(
            `${this.baseUrl}/api/backtest/nifty-smc`,
            payload
        );
    }

    runNiftyFirstCandleBacktest(payload: NiftySmcBacktestPayload): Observable<NiftySmcBacktestResults> {
        return this.http.post<NiftySmcBacktestResults>(
            `${this.baseUrl}/api/backtest/nifty-first-candle`,
            payload
        );
    }

    runSectorMomentumBacktest(payload: SectorMomentumBacktestPayload): Observable<any> {
        return this.http.post<any>(
            `${this.baseUrl}/api/scanner/sector-momentum-backtest`,
            payload
        );
    }
}


