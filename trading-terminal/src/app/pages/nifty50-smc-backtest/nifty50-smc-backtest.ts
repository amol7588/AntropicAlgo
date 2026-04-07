import { Component, inject, ChangeDetectorRef } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, NiftySmcBacktestPayload, NiftySmcBacktestResults } from '../../services/trading-api.service';
import { Router } from '@angular/router';

@Component({
    selector: 'app-nifty50-smc-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe],
    templateUrl: './nifty50-smc-backtest.html',
    styleUrls: ['./nifty50-smc-backtest.scss']
})
export class Nifty50SmcBacktest {
    public api = inject(TradingApiService);
    public cdr = inject(ChangeDetectorRef);
    public router = inject(Router);

    isLoading = false;
    scanningSymbol = '';
    currentProgress = 0;
    
    results: NiftySmcBacktestResults = {
        success: true,
        summary: [],
        trades: []
    };
    
    showSettings = true;
    error: string | null = null;
    symbolFilter: string = '';
    summarySortOrder: 'asc' | 'desc' = 'desc';

    params: NiftySmcBacktestPayload = {
        symbol: 'ALL',
        risk_per_trade: 1000,
        rr_ratio: 2.0,
        resolution: '15',
        lookback_days: 30,
        trailing_sl: true,
        fvg_filter: false,
        liquidity_sweep_filter: false,
        session_filter: false,
        premium_discount_filter: false,
        atr_sl: false,
        max_daily_loss: 0
    };

    allAvailableSymbols = [
        "NSE:ADANIENT-EQ", "NSE:ADANIPORTS-EQ", "NSE:APOLLOHOSP-EQ", "NSE:ASIANPAINT-EQ", 
        "NSE:AXISBANK-EQ", "NSE:BAJAJ-AUTO-EQ", "NSE:BAJFINANCE-EQ", "NSE:BAJAJFINSV-EQ", 
        "NSE:BPCL-EQ", "NSE:BHARTIARTL-EQ", "NSE:BRITANNIA-EQ", "NSE:CIPLA-EQ", 
        "NSE:COALINDIA-EQ", "NSE:DIVISLAB-EQ", "NSE:DRREDDY-EQ", "NSE:EICHERMOT-EQ", 
        "NSE:GRASIM-EQ", "NSE:HCLTECH-EQ", "NSE:HDFCBANK-EQ", "NSE:HDFCLIFE-EQ", 
        "NSE:HEROMOTOCO-EQ", "NSE:HINDALCO-EQ", "NSE:HINDUNILVR-EQ", "NSE:ICICIBANK-EQ", 
        "NSE:ITC-EQ", "NSE:INDUSINDBK-EQ", "NSE:INFY-EQ", "NSE:JSWSTEEL-EQ", 
        "NSE:KOTAKBANK-EQ", "NSE:LTIM-EQ", "NSE:LT-EQ", "NSE:M&M-EQ", "NSE:MARUTI-EQ", 
        "NSE:NTPC-EQ", "NSE:NESTLEIND-EQ", "NSE:ONGC-EQ", "NSE:POWERGRID-EQ", 
        "NSE:RELIANCE-EQ", "NSE:SBILIFE-EQ", "NSE:SBIN-EQ", "NSE:SUNPHARMA-EQ", 
        "NSE:TCS-EQ", "NSE:TATACONSUM-EQ", "NSE:TATAMOTORS-EQ", "NSE:TATASTEEL-EQ", 
        "NSE:TECHM-EQ", "NSE:TITAN-EQ", "NSE:ULTRACEMCO-EQ", "NSE:WIPRO-EQ", "NSE:SHRIRAMFIN-EQ"
    ];

    selectedSymbols: string[] = [...this.allAvailableSymbols];

    resolutions = [
        { label: '5 Min', value: '5' },
        { label: '15 Min', value: '15' },
        { label: '30 Min', value: '30' },
        { label: '1 Hour', value: '60' },
        { label: 'Day', value: 'D' },
    ];

    async runBacktest() {
        this.isLoading = true;
        this.showSettings = false;
        this.error = null;
        this.results = { success: true, summary: [], trades: [] };
        this.currentProgress = 0;

        const symbolsToScan = this.params.symbol === 'ALL' ? this.allAvailableSymbols : [this.params.symbol!];
        const total = symbolsToScan.length;

        for (let i = 0; i < total; i++) {
            const sym = symbolsToScan[i];
            this.scanningSymbol = sym;
            this.currentProgress = Math.round(((i) / total) * 100);
            this.cdr.detectChanges();

            try {
                const res = await this.api.runNiftySmcBacktest({
                    ...this.params,
                    symbol: sym
                }).toPromise();

                if (res && res.success) {
                    if (res.summary && res.summary.length > 0) {
                        this.results.summary.push(...res.summary);
                    }
                    if (res.trades && res.trades.length > 0) {
                        this.results.trades.unshift(...res.trades);
                    }
                }
            } catch (err: any) {
                console.error(`Failed to scan ${sym}:`, err);
            }
            
            this.currentProgress = Math.round(((i + 1) / total) * 100);
            this.cdr.detectChanges();
        }

        this.isLoading = false;
        this.scanningSymbol = '';
        this.cdr.detectChanges();
    }

    getOutcomeClass(outcome: string): string {
        if (!outcome) return '';
        const o = outcome.toUpperCase();
        if (o.includes('WIN')) return 'outcome-win';
        if (o.includes('LOSS')) return 'outcome-loss';
        if (o.includes('EOD') || o.includes('EXIT') || o.includes('TSL')) return 'outcome-exit';
        return '';
    }

    getSignalClass(type: string): string {
        if (!type) return '';
        return type.toLowerCase() === 'bullish' ? 'signal-bullish' : 'signal-bearish';
    }

    formatPnl(val: number): string {
        if (val === undefined || val === null) return '0.00';
        return (val >= 0 ? '+' : '') + val.toFixed(2);
    }
    
    getTotalPnl(): number {
        if (!this.results?.summary) return 0;
        return this.results.summary.reduce((acc, curr) => acc + (curr.pnl || 0), 0);
    }

    getTotalCharges(): number {
        if (!this.results?.summary) return 0;
        return this.results.summary.reduce((acc, curr) => acc + (curr.charges || 0), 0);
    }

    getTotalInvestment(): number {
        if (!this.results?.summary) return 0;
        // Total capital used at peak (assuming non-simultaneous for this simple view)
        // or sum of all investments. Let's show turnover/total deployment.
        return this.results.summary.reduce((acc, curr) => acc + (curr.max_investment || 0), 0);
    }

    getWinRate(): number {
        if (!this.results?.trades || this.results.trades.length === 0) return 0;
        const wins = this.results.trades.filter(t => t.outcome && t.outcome.includes('WIN')).length;
        return (wins / this.results.trades.length) * 100;
    }

    toggleAllSymbols() {
        if (this.params.symbol === 'ALL') {
            this.params.symbol = this.allAvailableSymbols[0];
        } else {
            this.params.symbol = 'ALL';
        }
    }

    getTopPerformers() {
        if (!this.results?.summary || this.results.summary.length === 0) return [];
        return [...this.results.summary]
            .sort((a, b) => b.win_rate - a.win_rate)
            .slice(0, 4);
    }

    getFilteredSummary() {
        if (!this.results?.summary) return [];
        let summary = [...this.results.summary];
        
        // Filter
        if (this.symbolFilter) {
            const f = this.symbolFilter.toUpperCase();
            summary = summary.filter(s => s.symbol.toUpperCase().includes(f));
        }

        // Sort by Win Rate
        summary.sort((a, b) => {
            if (this.summarySortOrder === 'desc') {
                return b.win_rate - a.win_rate;
            } else {
                return a.win_rate - b.win_rate;
            }
        });

        return summary;
    }

    toggleSummarySort() {
        this.summarySortOrder = this.summarySortOrder === 'desc' ? 'asc' : 'desc';
        this.cdr.detectChanges();
    }

    getFilteredTrades() {
        if (!this.results?.trades) return [];
        let trades = [...this.results.trades];
        
        if (this.symbolFilter) {
            const f = this.symbolFilter.toUpperCase();
            trades = trades.filter(t => t.symbol.toUpperCase().includes(f));
        }

        // Sorting by entry_time descending (latest first)
        trades.sort((a, b) => {
            const tA = new Date(a.entry_time).getTime();
            const tB = new Date(b.entry_time).getTime();
            return tB - tA;
        });

        return trades.slice(0, 50);
    }
}
