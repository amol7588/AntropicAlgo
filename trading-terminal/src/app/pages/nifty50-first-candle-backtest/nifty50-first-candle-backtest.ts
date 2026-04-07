import { Component, inject, ChangeDetectorRef } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, NiftySmcBacktestPayload, NiftySmcBacktestResults } from '../../services/trading-api.service';
import { Router } from '@angular/router';

@Component({
    selector: 'app-nifty50-first-candle-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe],
    templateUrl: './nifty50-first-candle-backtest.html',
    styleUrls: ['../nifty50-smc-backtest/nifty50-smc-backtest.scss'] // Reusing styles
})
export class Nifty50FirstCandleBacktest {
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
        trend_filter: false,
        volume_filter: false,
        gap_filter: false,
        body_size_filter: false,
        second_candle_confirm: false,
        rsi_filter: false,
        day_of_week_filter: false,
        adr_filter: false,
        adr_threshold: 30,
        vwap_filter: false,
        strong_body_filter: false,
        pdh_pdl_filter: false,
        // NEW
        orb_vwap_filter: false,
        stock_adr_filter: false,
        stock_adr_min_pct: 0.8
    };

    // Aggregated filter stats from the last completed run
    filterStats: any = null;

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

    resolutions = [
        { label: '5 Min', value: '5' },
        { label: '15 Min', value: '15' },
        { label: '30 Min', value: '30' },
        { label: '1 Hour', value: '60' },
    ];

    async runBacktest() {
        this.isLoading = true;
        this.showSettings = false;
        this.error = null;
        this.results = { success: true, summary: [], trades: [] };
        this.currentProgress = 0;
        this.filterStats = null;

        // Aggregated filter stats across all symbols
        const aggStats: any = {};

        const symbolsToScan = this.params.symbol === 'ALL' ? this.allAvailableSymbols : [this.params.symbol!];
        const total = symbolsToScan.length;

        for (let i = 0; i < total; i++) {
            const sym = symbolsToScan[i];
            this.scanningSymbol = sym;
            this.currentProgress = Math.round(((i) / total) * 100);
            this.cdr.detectChanges();

            try {
                const res = await this.api.runNiftyFirstCandleBacktest({
                    ...this.params,
                    symbol: sym
                }).toPromise();

                if (res && res.success) {
                    if (res.summary && res.summary.length > 0) {
                        this.results.summary.push(...res.summary);

                        // Aggregate filter_stats from each symbol's summary
                        res.summary.forEach((s: any) => {
                            if (s.filter_stats) {
                                Object.keys(s.filter_stats).forEach(k => {
                                    aggStats[k] = (aggStats[k] || 0) + (s.filter_stats[k] || 0);
                                });
                            }
                        });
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

        this.filterStats = Object.keys(aggStats).length > 0 ? aggStats : null;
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
        return this.results.summary.reduce((acc, curr) => acc + (curr.max_investment || 0), 0);
    }

    getWinRate(): number {
        if (!this.results?.trades || this.results.trades.length === 0) return 0;
        const wins = this.results.trades.filter(t => t.outcome && t.outcome.includes('WIN')).length;
        return (wins / this.results.trades.length) * 100;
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
        if (this.symbolFilter) {
            const f = this.symbolFilter.toUpperCase();
            summary = summary.filter(s => s.symbol.toUpperCase().includes(f));
        }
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
        trades.sort((a, b) => {
            const tA = new Date(a.entry_time).getTime();
            const tB = new Date(b.entry_time).getTime();
            return tB - tA;
        });
        return trades.slice(0, 50);
    }
}
