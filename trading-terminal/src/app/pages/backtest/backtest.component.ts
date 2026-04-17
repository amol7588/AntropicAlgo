import { Component, inject, ChangeDetectorRef } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, AdvancedBacktestPayload, BacktestResults } from '../../services/trading-api.service';
import { Router } from '@angular/router';
import { PriceChartComponent, ChartSignal } from '../price-chart/price-chart.component';

@Component({
    selector: 'app-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe, PriceChartComponent],
    templateUrl: './backtest.component.html',
    styleUrls: ['./backtest.component.scss']
})
export class BacktestComponent {
    public api = inject(TradingApiService);
    public cdr = inject(ChangeDetectorRef);
    public router = inject(Router);

    // ── State ──────────────────────────────────────────────────────────────────
    isLoading = false;
    results: BacktestResults | null = null;
    showSettings = true;
    error: string | null = null;

    params: AdvancedBacktestPayload = {
        symbol: 'NSE:NIFTY50-INDEX',
        resolution: '5',
        date_from: this.getYesterdayDate(),
        date_to: this.getTodayDate(),
        quantity: 65,
        delta: 0.60,
        target: 30,
        stop_loss: 40,
        avg_trigger: 20,
        avg_sl: 20,
        strike_offset: 100,
        enable_averaging: true,
        start_time: '09:15',
        end_time: '14:30',
        signal_buffer_mins: 10,
        max_loss_points: 30,
        max_trade_limit: 2,
        enable_per_trade_max_loss: true,
        enable_daily_max_loss: true,
        halt_scanning_when_open: true
    };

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

    // ── Chart ─────────────────────────────────────────────────────────────────
    showChart = false;
    chartCandles: any[] = [];
    chartSignals: ChartSignal[] = [];
    chartLoading = false;
    chartError = '';
    /** Chart date range — mirrors backtest params after a run */
    chartDateFrom: string = this.getYesterdayDate();
    chartDateTo: string = this.getTodayDate();

    runBacktest() {
        this.isLoading = true;
        this.error = null;
        this.results = null;

        this.api.runAdvancedBacktest(this.params).subscribe({
            next: (res) => {
                this.isLoading = false;
                this.results = res;
                this.showSettings = false;
                // Sync chart date range to backtest params
                this.chartDateFrom = this.params.date_from;
                this.chartDateTo = this.params.date_to;
                // Auto-show chart and load candles
                this.showChart = true;
                this.loadChartData();
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.isLoading = false;
                this.error = err.error?.detail || 'Backtest failed. Check console.';
                this.cdr.detectChanges();
            }
        });
    }

    /** Load candle data for the chart via Fyers history API */
    loadChartData() {
        if (!this.chartDateFrom || !this.chartDateTo) return;

        this.chartLoading = true;
        this.chartError = '';
        this.chartCandles = []; // reset while loading
        this.cdr.detectChanges();

        this.api.getChartData(this.params.symbol, this.params.resolution, this.chartDateFrom, this.chartDateTo).subscribe({
            next: (res) => {
                this.chartLoading = false;
                if (res.success && res.candles?.length) {
                    this.chartCandles = res.candles;  // reactive binding renders chart
                    this.buildChartSignals();
                } else {
                    this.chartError = 'No candle data returned.';
                }
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.chartLoading = false;
                this.chartError = err?.error?.detail || 'Failed to load chart.';
                this.cdr.detectChanges();
            }
        });
    }

    /** Convert backtest trade_log entries into ChartSignal[] for chart overlay */
    buildChartSignals() {
        const trades = this.results?.results?.trade_log ?? [];
        const sigs: ChartSignal[] = [];

        for (const trade of trades) {
            const entryTs = this.parseTime(trade.entry_time);
            if (entryTs) {
                sigs.push({
                    time: entryTs,
                    price: trade.entry,
                    type: trade.type,
                    label: 'ENTRY ' + (trade.type ?? '').toUpperCase(),
                    color: trade.type === 'bullish' ? '#22c55e' : '#ef4444'
                });
            }
            if (trade.exit_time) {
                const exitTs = this.parseTime(trade.exit_time);
                if (exitTs) {
                    sigs.push({
                        time: exitTs,
                        price: trade.exit,
                        type: trade.type,
                        label: 'EXIT (' + (trade.outcome ?? '') + ')',
                        color: '#f59e0b'
                    });
                }
            }
        }

        this.chartSignals = sigs;
        this.cdr.detectChanges();
    }

    private parseTime(timeStr: string): number | null {
        if (!timeStr) return null;
        try {
            const d = new Date(timeStr);
            if (!isNaN(d.getTime())) return Math.floor(d.getTime() / 1000);
            // Try "YYYY-MM-DD HH:MM" format
            const d2 = new Date(timeStr.replace(' ', 'T') + ':00');
            if (!isNaN(d2.getTime())) return Math.floor(d2.getTime() / 1000);
        } catch { }
        return null;
    }

    getTodayDate(): string {
        return new Date().toISOString().split('T')[0];
    }

    getYesterdayDate(): string {
        const d = new Date();
        d.setDate(d.getDate() - 1);
        return d.toISOString().split('T')[0];
    }

    getOutcomeClass(outcome: string): string {
        if (!outcome) return '';
        const o = outcome.toUpperCase();
        if (o.includes('WIN')) return 'outcome-win';
        if (o.includes('LOSS')) return 'outcome-loss';
        return '';
    }

    getSignalClass(type: string): string {
        if (!type) return '';
        return type.toLowerCase() === 'bullish' ? 'signal-bullish' : 'signal-bearish';
    }

    formatPnl(val: number): string {
        return (val >= 0 ? '+' : '') + val.toFixed(2);
    }

    logout() {
        this.api.logoutFyers().subscribe({
            next: () => this.router.navigate(['/login'])
        });
    }
}
