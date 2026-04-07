import { Component, inject, ChangeDetectorRef, OnInit, OnDestroy } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, AdvancedBacktestPayload, BacktestResults } from '../../services/trading-api.service';
import { Router } from '@angular/router';

@Component({
    selector: 'app-mql-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe],
    templateUrl: './mql-backtest.component.html',
    styleUrls: ['./mql-backtest.component.scss']
})
export class MqlBacktestComponent implements OnInit, OnDestroy {
    public api = inject(TradingApiService);
    public cdr = inject(ChangeDetectorRef);
    public router = inject(Router);

    // ── State ──────────────────────────────────────────────────────────
    isLoading    = false;
    results: BacktestResults | null = null;
    showSettings = true;
    error: string | null = null;
    activeTab: 'overview' | 'trades' | 'howto' | 'mt5' = 'overview';
    
    // ── MetaTrader 5 State ──────────────────────────────────────────
    mt5Connected = false;
    mt5Account: any = null;
    mt5Positions: any[] = [];
    mt5PollingTimer: any = null;
    isMt5Loading = false;

    params: AdvancedBacktestPayload = {
        symbol:                   'NSE:NIFTY50-INDEX',
        resolution:               '5',
        date_from:                this.getYesterdayDate(),
        date_to:                  this.getTodayDate(),
        quantity:                 1,           // lot size (display only; MQL script uses InpLotSize)
        delta:                    1.0,
        target:                   2.0,         // USD points for XAUUSD
        stop_loss:                4.0,
        avg_trigger:              2.0,
        strike_offset:            0,
        enable_averaging:         true,
        start_time:               '09:00',
        end_time:                 '21:00',
        signal_buffer_mins:       0,
        max_loss_points:          200,
        max_trade_limit:          4,
        enable_per_trade_max_loss:true,
        enable_daily_max_loss:    true,
        halt_scanning_when_open:  true
    };

    xauSymbols = [
        { label: 'XAUUSD (Gold vs USD)',  value: 'XAUUSD'  },
        { label: 'XAUEUR (Gold vs EUR)',  value: 'XAUEUR'  },
        { label: 'XAUGBP (Gold vs GBP)',  value: 'XAUGBP'  },
    ];

    resolutions = [
        { label: '1 Min',  value: '1'  },
        { label: '3 Min',  value: '3'  },
        { label: '5 Min',  value: '5'  },
        { label: '15 Min', value: '15' },
        { label: '30 Min', value: '30' },
        { label: '1 Hour', value: '60' },
    ];

    // Display-only symbol picker (MQL EA param is set in MT5 directly)
    selectedDisplaySymbol = 'XAUUSD';

    ngOnInit() {
        this.checkMt5Connection();
    }

    ngOnDestroy() {
        this.stopMt5Polling();
    }

    // ── Backtest ───────────────────────────────────────────────────────
    runBacktest() {
        this.isLoading = true;
        this.error     = null;
        this.results   = null;

        this.api.runAdvancedBacktest(this.params).subscribe({
            next: (res) => {
                this.isLoading   = false;
                this.results     = res;
                this.showSettings = false;
                this.activeTab   = 'overview';
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.isLoading = false;
                this.error = err.error?.detail || 'Backtest failed. Check console.';
                this.cdr.detectChanges();
            }
        });
    }

    // ── Download EA ────────────────────────────────────────────────────
    downloadEa() {
        const baseUrl = (this.api as any).baseUrl;
        window.open(`${baseUrl}/api/mql/download-ea`, '_blank');
    }

    // ── Utilities ──────────────────────────────────────────────────────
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
        if (o.includes('WIN'))  return 'outcome-win';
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

    // ── MQL parameter string for the How-To tab ───────────────────────
    getMqlParams(): string {
        return `InpTarget       = ${this.params.target}
InpStopLoss     = ${this.params.stop_loss}
InpAvgTrigger   = ${this.params.avg_trigger}
InpAvgSL        = ${this.params.avg_trigger}
InpEnableAveraging = ${this.params.enable_averaging}
InpStartTime    = "${this.params.start_time}"
InpEndTime      = "${this.params.end_time}"
InpLotSize      = ${this.params.quantity}
InpMaxDailyLoss = ${this.params.max_loss_points}
InpMaxTradesPerDay = ${this.params.max_trade_limit}
InpHaltWhenOpen = ${this.params.halt_scanning_when_open}`;
    }

    // ── MetaTrader 5 Bridge Operations ──────────────────────────────
    switchTab(tab: 'overview' | 'trades' | 'howto' | 'mt5') {
        this.activeTab = tab;
        if (tab === 'mt5') {
            this.startMt5Polling();
        } else {
            this.stopMt5Polling();
        }
    }

    checkMt5Connection() {
        this.api.getMt5Status().subscribe({
            next: (res) => {
                this.mt5Connected = res.connected;
                if (this.mt5Connected && this.activeTab === 'mt5') {
                    this.fetchMt5Data();
                }
            }
        });
    }

    fetchMt5Data() {
        if (!this.mt5Connected && this.activeTab !== 'mt5') return;
        
        this.isMt5Loading = true;
        // Parallel fetch for account and positions
        this.api.getMt5Account().subscribe({
            next: (res) => {
                if (res.success) {
                    this.mt5Account = res.account;
                    this.mt5Connected = true;
                } else {
                    this.mt5Connected = false;
                }
                this.isMt5Loading = false;
                this.cdr.detectChanges();
            },
            error: () => {
                this.mt5Connected = false;
                this.isMt5Loading = false;
                this.cdr.detectChanges();
            }
        });

        this.api.getMt5Positions().subscribe({
            next: (res) => {
                if (res.success) {
                    this.mt5Positions = res.positions;
                }
                this.cdr.detectChanges();
            }
        });
    }

    startMt5Polling() {
        this.stopMt5Polling();
        this.fetchMt5Data(); // Immediate fetch
        this.mt5PollingTimer = setInterval(() => {
            this.fetchMt5Data();
        }, 5000);
    }

    stopMt5Polling() {
        if (this.mt5PollingTimer) {
            clearInterval(this.mt5PollingTimer);
            this.mt5PollingTimer = null;
        }
    }

    reconnectMt5() {
        this.isMt5Loading = true;
        this.api.reconnectMt5().subscribe({
            next: (res) => {
                this.mt5Connected = res.connected;
                if (res.connected) {
                    this.fetchMt5Data();
                }
                this.isMt5Loading = false;
            },
            error: () => {
                this.isMt5Loading = false;
                this.cdr.detectChanges();
            }
        });
    }
}
