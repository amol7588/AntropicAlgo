import { Component, inject, ChangeDetectorRef, OnDestroy, OnInit } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import {
    TradingApiService, LiveStatus, StartSessionPayload
} from '../../services/trading-api.service';
import { Router } from '@angular/router';

@Component({
    selector: 'app-live-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe],
    templateUrl: './live-backtest.component.html',
    styleUrls: ['./live-backtest.component.scss']
})
export class LiveBacktestComponent implements OnInit, OnDestroy {
    public api    = inject(TradingApiService);
    public cdr    = inject(ChangeDetectorRef);
    public router = inject(Router);

    // ── Engine State ────────────────────────────────────────────────────────
    status: LiveStatus | null = null;
    isStarting  = false;
    isStopping  = false;
    showSettings = false;
    error: string | null = null;
    lastPulseAt = '';

    // ── Countdown / auto-pulse ───────────────────────────────────────────────
    private _pulseTimer: any = null;
    private _countdownTimer: any = null;
    countdown = 0;
    readonly PULSE_INTERVAL = 30; // seconds

    // ── Strategy Params ──────────────────────────────────────────────────────
    params: StartSessionPayload = {
        symbol: 'NSE:NIFTY50-INDEX',
        resolution: '5',
        quantity: 65,
        delta: 0.60,
        target: 20,
        stop_loss: 40,
        avg_trigger: 20,
        strike_offset: 100,
        enable_averaging: true,
        start_time: '09:15',
        end_time: '14:30',
        signal_buffer_mins: 5,
        max_loss_points: 30,
        max_trade_limit: 2,
        enable_per_trade_max_loss: true,
        enable_daily_max_loss: true,
        halt_scanning_when_open: true
    };

    symbols = [
        { label: 'Nifty 50',   value: 'NSE:NIFTY50-INDEX'  },
        { label: 'Bank Nifty', value: 'NSE:NIFTYBANK-INDEX' },
        { label: 'Fin Nifty',  value: 'NSE:NIFTYFIN-INDEX'  },
        { label: 'Sensex',     value: 'BSE:SENSEX-INDEX'    },
    ];

    resolutions = [
        { label: '1 Min',  value: '1'  }, { label: '3 Min',  value: '3'  },
        { label: '5 Min',  value: '5'  }, { label: '10 Min', value: '10' },
        { label: '15 Min', value: '15' }, { label: '30 Min', value: '30' },
    ];

    // ── Lifecycle ────────────────────────────────────────────────────────────
    ngOnInit() {
        this.fetchStatus();
        this.startCountdown();
    }

    ngOnDestroy() {
        this.clearTimers();
    }

    // ── Engine Controls ──────────────────────────────────────────────────────
    startEngine() {
        this.isStarting = true;
        this.error = null;
        this.api.startSessionV2(this.params).subscribe({
            next: (res) => {
                this.isStarting = false;
                this.showSettings = false;
                if (!res.success) this.error = res.message;
                this.pulse();
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.isStarting = false;
                this.error = err.error?.detail || 'Failed to start engine.';
                this.cdr.detectChanges();
            }
        });
    }

    stopEngine() {
        this.isStopping = true;
        this.api.stopSessionV2().subscribe({
            next: () => {
                this.isStopping = false;
                this.fetchStatus();
                this.cdr.detectChanges();
            },
            error: () => { this.isStopping = false; this.cdr.detectChanges(); }
        });
    }

    pulse() {
        this.api.pulseLiveTradingV2().subscribe({
            next: (res) => {
                if (res.status) {
                    this.status = res.status;
                    this.lastPulseAt = new Date().toLocaleTimeString();
                }
                this.cdr.detectChanges();
            },
            error: () => this.cdr.detectChanges()
        });
    }

    fetchStatus() {
        this.api.getStatusV2().subscribe({
            next: (res) => {
                if (res.success) this.status = res.status;
                this.cdr.detectChanges();
            },
            error: () => this.cdr.detectChanges()
        });
    }

    resetDailyGuard() {
        this.api.resetDailyGuardV2().subscribe({ next: () => this.pulse() });
    }

    forceExit(pos: any) {
        const ltp = pos.ltp ?? pos.avg_price;
        this.api.forceExitV2(pos.symbol, pos.qty, pos.is_buy, pos.avg_price, ltp).subscribe({
            next: () => { setTimeout(() => this.pulse(), 1500); }
        });
    }

    // ── 30-second auto-pulse countdown ──────────────────────────────────────
    private startCountdown() {
        this.countdown = this.PULSE_INTERVAL;
        this._countdownTimer = setInterval(() => {
            this.countdown--;
            if (this.countdown <= 0) {
                this.countdown = this.PULSE_INTERVAL;
                this.pulse();
            }
            this.cdr.detectChanges();
        }, 1000);
    }

    private clearTimers() {
        if (this._pulseTimer)    clearInterval(this._pulseTimer);
        if (this._countdownTimer) clearInterval(this._countdownTimer);
    }

    // ── Helpers ──────────────────────────────────────────────────────────────
    get isLive() { return this.status?.is_live ?? false; }

    getPnlClass(val: number) {
        return val > 0 ? 'pos' : val < 0 ? 'neg' : '';
    }

    formatPnl(val: number): string {
        return (val >= 0 ? '+' : '') + val.toFixed(2);
    }

    truncateLog(msg: string): string {
        return msg.length > 120 ? msg.slice(0, 120) + '…' : msg;
    }

    logout() {
        this.api.logoutFyers().subscribe({ next: () => this.router.navigate(['/login']) });
    }
}
