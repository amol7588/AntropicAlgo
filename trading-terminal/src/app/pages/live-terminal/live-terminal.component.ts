import {
    Component,
    OnInit,
    OnDestroy,
    ChangeDetectorRef,
    inject
} from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, LiveStatus, StartSessionPayload } from '../../services/trading-api.service';
import { interval, Subject, Subscription } from 'rxjs';
import { debounceTime, switchMap, takeUntil } from 'rxjs/operators';
import { Router } from '@angular/router';
import { PriceChartComponent, ChartSignal } from '../price-chart/price-chart.component';

@Component({
    selector: 'app-live-terminal',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe, PriceChartComponent],
    templateUrl: './live-terminal.component.html',
    styleUrls: ['./live-terminal.component.scss']
})
export class LiveTerminalComponent implements OnInit, OnDestroy {
    public api = inject(TradingApiService);
    public cdr = inject(ChangeDetectorRef);
    public router = inject(Router);

    // ── State ──────────────────────────────────────────────────────────────────
    status: LiveStatus | null = null;
    marketStatus: { open: boolean; message: string; time: string } | null = null;
    isLoading = false;
    currentTime = '';

    get symbolLabel(): string {
        const parts = this.params.symbol.split(':');
        const right = parts[1] ?? 'NIFTY';
        return right.split('-')[0] ?? right;
    }
    isStarting = false;
    isStopping = false;
    isSessionActive = false; // Local flag to ensure pulse starts even if WS is down
    statusError = '';
    orders: any[] = [];
    expiries: { label: string; value: number }[] = [];
    selectedTab: 'terminal' | 'positions' | 'signals' | 'orders' | 'chart' = 'terminal';

    // ── Chart ─────────────────────────────────────────────────────────────────
    chartCandles: any[] = [];
    chartSignals: ChartSignal[] = [];
    chartLoading = false;
    chartError = '';
    /** Date range for chart — defaults to last 2 days */
    chartDateFrom: string = this.getTwoDaysAgoDate();
    chartDateTo: string = this.getTodayDate();

    // Settings panel
    showSettings = false;
    /** 'saved' | 'saving' | '' — shown in settings header while live */
    configSaveStatus: 'saved' | 'saving' | '' = '';
    private configChange$ = new Subject<void>();

    // Parameters (mirroring backend SmcBacktestRequest + LiveTradingEngine config)
    params: StartSessionPayload = {
        // ── Strategy ──────────────────────────────────────
        symbol: 'NSE:NIFTY50-INDEX',
        resolution: '5',
        quantity: 65,
        delta: 0.60,
        target: 30,
        stop_loss: 40,
        avg_trigger: 20,
        strike_offset: 100,
        start_time: '09:00',
        end_time: '14:30',
        enable_averaging: true,
        signal_buffer_mins: 10,
        post_trade_cooldown_mins: 10,
        // ── Order Execution ───────────────────────────────
        expiry: undefined,
        orderType: 'MARKET',
        productType: 'INTRADAY',
        // ── Risk Controls ─────────────────────────────────
        max_loss_points: 30,
        max_trade_limit: 2,
        enable_per_trade_max_loss: true,
        enable_daily_max_loss: true,
        // ── Scanning Behaviour ────────────────────────────
        halt_scanning_when_open: true,
        min_hold_secs: 0,
        // ── Mode ──────────────────────────────────────────
        simulation_mode: false,
    };

    // ── Polling ────────────────────────────────────────────────────────────────
    /** destroy$ is completed in ngOnDestroy to cancel the WS reconnect timer */
    private destroy$ = new Subject<void>();
    private marketSub?: Subscription;
    private fastSpotSub?: Subscription;
    private pulseSub?: Subscription;  // New Pulse Polling subscription
    private pulseWorker: Worker | null = null;


    // ── Symbols ────────────────────────────────────────────────────────────────
    symbols = [
        { label: 'Nifty 50', value: 'NSE:NIFTY50-INDEX' },
        { label: 'Bank Nifty', value: 'NSE:NIFTYBANK-INDEX' },
        { label: 'Fin Nifty', value: 'NSE:NIFTYFIN-INDEX' },
        { label: 'Sensex', value: 'BSE:SENSEX-INDEX' },
    ];

    resolutions = [
        { label: '1 Min', value: '1' },
        { label: '3 Min', value: '3' },
        { label: '5 Min', value: '5' },
        { label: '10 Min', value: '10' },
        { label: '15 Min', value: '15' },
        { label: '30 Min', value: '30' },
    ];

    get isLive(): boolean {
        return this.status?.is_live ?? false;
    }

    get spotPrice(): number {
        return this.status?.live_spot_price ?? 0;
    }

    get dailyPnl(): number {
        return this.status?.daily_realized_pnl ?? 0;
    }

    get livePositions(): any[] {
        return this.status?.live_positions ?? [];
    }

    get signalHistory(): any[] {
        return this.status?.signal_history ?? [];
    }

    get processLogs(): string[] {
        return this.status?.process_logs ?? [];
    }

    get currentSignal(): any | null {
        return this.status?.current_signal ?? null;
    }

    get signalType(): string {
        return this.currentSignal?.type ?? '';
    }

    get signalOutcome(): string {
        return this.currentSignal?.outcome ?? '';
    }

    get isSimulation(): boolean {
        return this.status?.is_simulation ?? false;
    }

    /** Estimated unrealized P&L for the simulated active trade (spot-based). */
    get simUnrealizedPnl(): number {
        const sig = this.currentSignal;
        if (!sig || !sig.entry || !this.spotPrice) return 0;
        const delta = this.params.delta ?? 0.60;
        const qty = sig.quantity ?? this.params.quantity ?? 65;
        const raw = sig.type === 'bullish'
            ? (this.spotPrice - sig.entry)
            : (sig.entry - this.spotPrice);
        return Math.round(raw * delta * qty * 100) / 100;
    }

    ngOnInit() {
        this.startPolling();
        this.pollMarketStatus();
        this.loadExpiries();
        this.loadInitialSpotPrice();
        this.startPulsePolling();
        this.startClock();

        // Debounced live config push — fires 600ms after last change while session is active
        this.configChange$.pipe(
            debounceTime(600),
            takeUntil(this.destroy$)
        ).subscribe(() => {
            if (!this.isLive) return;
            this.configSaveStatus = 'saving';
            this.api.updateConfig(this.params).subscribe({
                next: () => {
                    this.configSaveStatus = 'saved';
                    setTimeout(() => { this.configSaveStatus = ''; this.cdr.detectChanges(); }, 2000);
                    this.cdr.detectChanges();
                },
                error: () => {
                    this.configSaveStatus = '';
                    this.cdr.detectChanges();
                }
            });
        });
    }

    private loadInitialSpotPrice() {
        // BUG-11: only write spot if fastSpotPolling hasn't already set it
        if (this.status?.live_spot_price) return;
        const symbol = this.params?.symbol || 'NSE:NIFTY50-INDEX';
        this.api.getSpotPrice(symbol).subscribe({
            next: (res) => {
                if (res.success && res.lp && !this.status?.live_spot_price) {
                    if (!this.status) {
                        this.status = { live_spot_price: res.lp } as any;
                    } else {
                        this.status.live_spot_price = res.lp;
                    }
                    this.cdr.detectChanges();
                }
            }
        });
    }



    ngOnDestroy() {
        this.destroy$.next();
        this.destroy$.complete();
        this.marketSub?.unsubscribe();
        this.fastSpotSub?.unsubscribe();
        this.pulseSub?.unsubscribe();
        if (this.pulseWorker) {
            this.pulseWorker.terminate();
        }
    }

    private startClock() {
        // Initial tick
        this.updateClock();

        // Tick every second
        interval(1000).pipe(
            takeUntil(this.destroy$)
        ).subscribe(() => {
            this.updateClock();
        });
    }

    private updateClock() {
        const now = new Date();
        this.currentTime = now.toLocaleTimeString('en-US', {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hour12: true
        });
        this.cdr.detectChanges();
    }


    private startPulsePolling() {
        if (this.pulseWorker) return;

        // Web Worker implementation to bypass browser throttling in background tabs.
        // Chrome/Edge throttle setInterval/interval to 1 min when tab is inactive.
        // Web Workers stay active at their defined interval.
        const workerCode = `
            let timer = null;
            self.onmessage = function(e) {
                if (e.data === 'start') {
                    if (timer) clearInterval(timer);
                    timer = setInterval(() => self.postMessage('pulse'), 1000);
                } else if (e.data === 'stop') {
                    if (timer) clearInterval(timer);
                    timer = null;
                }
            };
        `;
        const blob = new Blob([workerCode], { type: 'application/javascript' });
        this.pulseWorker = new Worker(URL.createObjectURL(blob));

        this.pulseWorker.onmessage = (e) => {
            // Pulse if either the backend says we're live OR we locally think a session is active
            if (e.data === 'pulse' && (this.isLive || this.isSessionActive)) {
                this.triggerPulse();
            }
        };

        this.pulseWorker.postMessage('start');
    }

    private triggerPulse() {
        // Allow calling pulse if status is not yet loaded but local session is active
        if (this.status) {
            if (!this.status.is_live || this.status.is_daily_halted || this.status.is_day_done) {
                return;
            }
        }

        this.api.pulseLiveTrading().subscribe({
            next: (res) => {
                if (res.success && res.status) {
                    // Update main status with logs from pulse
                    this.status = res.status;
                    this.cdr.detectChanges();
                }
            },
            error: (err) => {
                console.error('Pulse scanning failed:', err);
            }
        });
    }


    private startPolling() {
        // WebSocket call removed as requested.
        // Fallback to HTTP polling directly.
        this.startHttpFallback();
    }

    private handleStatusUpdate(newStatus: LiveStatus) {
        if (!newStatus) return;

        // Preservation logic for logs and spot price
        const oldLogs = this.status?.process_logs ?? [];
        if (!newStatus.live_spot_price && this.status?.live_spot_price) {
            newStatus.live_spot_price = this.status.live_spot_price;
        }

        this.status = newStatus;
        if (!this.status.process_logs || this.status.process_logs.length === 0) {
            this.status.process_logs = oldLogs.slice(-200);
        } else if (this.status.process_logs.length > 200) {
            this.status.process_logs = this.status.process_logs.slice(-200);
        }

        // Sync local active flag
        this.isSessionActive = this.status.is_live;

        this.statusError = '';
        this.cdr.detectChanges();
    }

    private startHttpFallback() {
        if (this.pulseSub) return;

        // Poll status every 3 seconds as the primary mechanism (WS removed)
        this.pulseSub = interval(1000).pipe(
            switchMap(() => this.api.getStatus()),
            takeUntil(this.destroy$)
        ).subscribe({
            next: (res) => {
                if (res.success) {
                    this.handleStatusUpdate(res.status);
                }
            },
            error: () => {
                this.statusError = 'Critical: Backend unreachable.';
            }
        });
    }

    private pollMarketStatus() {
        this.api.getMarketStatus().subscribe(r => {
            this.marketStatus = r;
            this.cdr.detectChanges();
        });
        // Poll market status and time every 30 seconds instead of 1 second
        this.marketSub = interval(30000).pipe(
            switchMap(() => this.api.getMarketStatus())
        ).subscribe(r => {
            this.marketStatus = r;
            this.cdr.detectChanges();
        });
    }

    loadExpiries() {
        this.api.getExpiries(this.params.symbol).subscribe({
            next: (r) => {
                this.expiries = r.expiries.map((ts) => {
                    const d = new Date(ts * 1000);
                    const label = d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
                    return { label, value: ts };
                });
                if (this.expiries.length > 0 && !this.params.expiry) {
                    this.params.expiry = this.expiries[0].value;
                }
            },
            error: () => { }
        });
    }

    onSymbolChange() {
        this.expiries = [];
        this.params.expiry = undefined;
        this.loadExpiries();
    }

    startSession() {
        // 1. Check if the Fyers market API says the market is open
        // if (this.marketStatus && !this.marketStatus.open) {
        //     alert('Cannot start session: The market is currently closed according to the exchange.');
        //     return;
        // }

        // 2. Client-side Time Guard against strategy start/end time in IST
        const nowInIST = new Date().toLocaleString('en-US', { timeZone: 'Asia/Kolkata', hour12: false, hour: '2-digit', minute: '2-digit' });
        const [currentHour, currentMinute] = nowInIST.split(':').map(Number);
        const currentMins = currentHour * 60 + currentMinute;

        const [startHour, startMinute] = this.params.start_time.split(':').map(Number);
        const startMins = startHour * 60 + startMinute;

        const [endHour, endMinute] = this.params.end_time.split(':').map(Number);
        const endMins = endHour * 60 + endMinute;

        if (currentMins < startMins || currentMins > endMins) {
            alert(`Cannot start session: Current time (${nowInIST}) is outside the configured trade window (${this.params.start_time} - ${this.params.end_time}).`);
            return;
        }

        this.isStarting = true;
        this.api.startSession(this.params).subscribe({
            next: (res) => {
                this.isStarting = false;
                if (res.success) {
                    this.isSessionActive = true; 
                    this.selectedTab = 'terminal';
                    this.triggerPulse();
                } else {
                    alert('Failed to start session: ' + (res.message || 'Unknown error'));
                    this.isSessionActive = false;
                }
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.isStarting = false;
                this.isSessionActive = false;
                alert('Connection error: Could not reach the trading server.');
                console.error('Start session error:', err);
                this.cdr.detectChanges();
            }
        });
    }

    stopSession() {
        this.isStopping = true;
        this.api.stopSession().subscribe({
            next: () => {
                this.isStopping = false;
                this.isSessionActive = false;
                this.cdr.detectChanges();
            },
            error: () => { this.isStopping = false; }
        });
    }

    resetDailyGuard() {
        this.api.resetDailyGuard().subscribe();
    }

    forceExit(pos: any) {
        const qty = Math.abs(pos.netQty ?? pos.qty ?? 0);
        const avgPrice = pos.avg_price ?? 0;
        const ltp = pos.ltp ?? avgPrice;
        const isBuy = (pos.side ?? 1) === 1;
        this.api.forceExit(pos.symbol, qty, isBuy, avgPrice, ltp).subscribe();
    }

    loadOrders() {
        this.api.getOrders().subscribe(r => {
            this.orders = r.orders ?? [];
            this.cdr.detectChanges();
        });
    }

    selectTab(tab: 'terminal' | 'positions' | 'signals' | 'orders' | 'chart') {
        this.selectedTab = tab;
        if (tab === 'orders') this.loadOrders();
        if (tab === 'chart') this.loadChartData();
    }

    // ── Chart Methods ─────────────────────────────────────────────────────────
    getTodayDate(): string {
        return new Date().toISOString().split('T')[0];
    }

    getTwoDaysAgoDate(): string {
        const d = new Date();
        d.setDate(d.getDate() - 2);
        return d.toISOString().split('T')[0];
    }

    loadChartData() {
        if (!this.chartDateFrom || !this.chartDateTo) return;

        this.chartLoading = true;
        this.chartError = '';
        this.chartCandles = []; // clear old candles while loading
        this.cdr.detectChanges();

        this.api.getChartData(this.params.symbol, this.params.resolution, this.chartDateFrom, this.chartDateTo).subscribe({
            next: (res) => {
                this.chartLoading = false;
                if (res.success && res.candles?.length) {
                    this.chartCandles = res.candles; // reactive binding updates chart
                    this.buildChartSignals();
                } else {
                    this.chartError = 'No candle data returned from API.';
                }
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.chartLoading = false;
                this.chartError = err?.error?.detail || 'Failed to load chart data.';
                this.cdr.detectChanges();
            }
        });
    }

    /** Build ChartSignal[] from today's signalHistory for overlay */
    buildChartSignals() {
        const todayStr = this.getTodayDate();
        const sigs: ChartSignal[] = [];

        for (const sig of this.signalHistory) {
            // Only signals from today
            const entryDate = sig.entry_time?.substring(0, 10);
            if (entryDate && entryDate !== todayStr) continue;

            // Parse entry time to Unix ts
            const entryTs = this.parseSignalTime(sig.entry_time);
            if (entryTs) {
                sigs.push({
                    time: entryTs,
                    price: sig.entry,
                    type: sig.type,
                    label: `ENTRY ${sig.type?.toUpperCase() ?? ''}`,
                    color: sig.type === 'bullish' ? '#22c55e' : '#ef4444'
                });
            }
            // Exit marker
            if (sig.exit_time) {
                const exitTs = this.parseSignalTime(sig.exit_time);
                if (exitTs) {
                    sigs.push({
                        time: exitTs,
                        price: sig.option_exit ?? sig.entry,
                        type: sig.type,
                        label: `EXIT (${sig.outcome ?? ''})`,
                        color: '#f59e0b'
                    });
                }
            }
        }

        // Also include current signal if active
        if (this.currentSignal && !this.currentSignal.exit_time) {
            const entryTs = this.parseSignalTime(this.currentSignal.entry_time);
            const alreadyAdded = sigs.some(s => s.time === entryTs && s.label.includes('ENTRY'));
            if (entryTs && !alreadyAdded) {
                sigs.push({
                    time: entryTs,
                    price: this.currentSignal.entry,
                    type: this.currentSignal.type,
                    label: `ENTRY ${this.currentSignal.type?.toUpperCase() ?? ''} (LIVE)`,
                    color: this.currentSignal.type === 'bullish' ? '#22c55e' : '#ef4444'
                });
            }
        }

        this.chartSignals = sigs;
        this.cdr.detectChanges();
    }

    private parseSignalTime(timeStr: string): number | null {
        if (!timeStr) return null;
        // Handle formats like "2024-01-15 09:20" or ISO string
        try {
            // Try direct parse (ISO)
            const d = new Date(timeStr);
            if (!isNaN(d.getTime())) return Math.floor(d.getTime() / 1000);
            // Try "YYYY-MM-DD HH:MM" format
            const withT = timeStr.replace(' ', 'T') + ':00';
            const d2 = new Date(withT);
            if (!isNaN(d2.getTime())) return Math.floor(d2.getTime() / 1000);
        } catch { }
        return null;
    }

    private dateToTs(dateStr: string, endOfDay: boolean): number | null {
        if (!dateStr) return null;
        const d = new Date(dateStr);
        if (isNaN(d.getTime())) return null;
        if (endOfDay) d.setHours(23, 59, 59, 0);
        else d.setHours(0, 0, 0, 0);
        return Math.floor(d.getTime() / 1000);
    }

    getOutcomeClass(outcome: string): string {
        if (!outcome) return '';
        const o = outcome.toUpperCase();
        if (o.includes('WIN')) return 'outcome-win';
        if (o.includes('LOSS')) return 'outcome-loss';
        if (o.includes('ACTIVE')) return 'outcome-active';
        if (o.includes('EXPIRED') || o.includes('BLOCKED')) return 'outcome-expired';
        return 'outcome-neutral';
    }

    getSignalClass(type: string): string {
        if (!type) return '';
        return type.toLowerCase() === 'bullish' ? 'signal-bullish' : 'signal-bearish';
    }

    getPositionPnl(pos: any): number {
        const qty = Math.abs(pos.netQty ?? pos.qty ?? 0);
        const ltp = pos.ltp ?? 0;
        const avg = pos.avg_price ?? 0;
        return (ltp - avg) * qty;
    }

    // ── Risk Calculations ──────────────────────────────────────────────────────
    get perTradeLossAmount(): number {
        return (this.params.max_loss_points ?? 30) * (this.params.quantity ?? 65);
    }

    get dailyLossLimit(): number {
        return this.perTradeLossAmount * (this.params.max_trade_limit ?? 2);
    }

    onRiskParamChange() {
        // Trigger cdr to refresh calculated display values, then queue a live config push
        this.cdr.detectChanges();
        this.onConfigChange();
    }

    /** Called by every settings input via (ngModelChange). No-ops when not live. */
    onConfigChange() {
        if (this.isLive) {
            this.configChange$.next();
        }
    }

    formatPnl(val: number): string {
        return (val >= 0 ? '+' : '') + val.toFixed(2);
    }

    trackByLog(index: number, _log: string): string {
        // Use index as key so duplicate log messages each get their own DOM node
        return String(index);
    }

    trackBySignal(index: number, sig: any): string {
        return sig.entry_time + sig.type;
    }

    logout() {
        if (this.isLive) {
            if (!confirm('Live terminal is active. Log out anyway? (This will stop the terminal)')) {
                return;
            }
            this.stopSession();
        }

        this.api.logoutFyers().subscribe({
            next: () => {
                this.marketSub?.unsubscribe();
                this.router.navigate(['/login']);
            }
        });
    }
}
