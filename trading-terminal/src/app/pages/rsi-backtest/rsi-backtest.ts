import { Component, inject, ChangeDetectorRef, OnInit } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService, RsiBacktestPayload, BacktestResults, RsiScanResults } from '../../services/trading-api.service';
import { Router } from '@angular/router';

@Component({
    selector: 'app-rsi-backtest',
    standalone: true,
    imports: [CommonModule, FormsModule, DecimalPipe],
    templateUrl: './rsi-backtest.html',
    styleUrls: ['./rsi-backtest.scss']
})
export class RsiBacktest implements OnInit {
    public api = inject(TradingApiService);
    public cdr = inject(ChangeDetectorRef);
    public router = inject(Router);

    isLoading = false;
    isScanning = false;
    isAutoQualifying = false;
    results: BacktestResults | null = null;
    scanResults: RsiScanResults | null = null;
    universeTrades: any[] = [];
    showSettings = true;
    error: string | null = null;
    
    // QUALIFIED SYMBOLS (Winners from the morning scan)
    qualifiedSymbols: Set<string> = new Set();
    
    scanningSymbol = '';
    currentProgress = 0;

    params: any = {
        symbol: 'ALL',
        resolution: '5',
        date_from: this.getYesterdayDate(),
        date_to: this.getTodayDate(),
        max_loss: 1000,
        max_price: 2000,
        min_accuracy: 40.0,
        trailing_sl: false,
        rsi_period: 14,
        oversold: 30,
        overbought: 70,
        stop_loss: 0.5,
        rr_ratio: 3.0
    };

    symbols = [
        { label: 'RELIANCE', value: 'NSE:RELIANCE-EQ' }, { label: 'HDFC BANK', value: 'NSE:HDFCBANK-EQ' }, 
        { label: 'TCS', value: 'NSE:TCS-EQ' }, { label: 'ICICI BANK', value: 'NSE:ICICIBANK-EQ' }, 
        { label: 'INFY', value: 'NSE:INFY-EQ' }, { label: 'BHARTI ARTL', value: 'NSE:BHARTIARTL-EQ' }, 
        { label: 'SBI', value: 'NSE:SBIN-EQ' }, { label: 'HINDUNILVR', value: 'NSE:HINDUNILVR-EQ' }, 
        { label: 'ITC', value: 'NSE:ITC-EQ' }, { label: 'AXIS BANK', value: 'NSE:AXISBANK-EQ' }, 
        { label: 'L&T', value: 'NSE:LT-EQ' }, { label: 'KOTAK BANK', value: 'NSE:KOTAKBANK-EQ' }, 
        { label: 'HCL TECH', value: 'NSE:HCLTECH-EQ' }, { label: 'SUN PHARMA', value: 'NSE:SUNPHARMA-EQ' }, 
        { label: 'TATA MOTORS', value: 'NSE:TATAMOTORS-EQ' }, { label: 'MARUTI', value: 'NSE:MARUTI-EQ' }, 
        { label: 'TITAN', value: 'NSE:TITAN-EQ' }, { label: 'NTPC', value: 'NSE:NTPC-EQ' }, 
        { label: 'BAJ FINANCE', value: 'NSE:BAJFINANCE-EQ' }, { label: 'ULTRACEMCO', value: 'NSE:ULTRACEMCO-EQ' }, 
        { label: 'ONGC', value: 'NSE:ONGC-EQ' }, { label: 'ASIAN PAINT', value: 'NSE:ASIANPAINT-EQ' }, 
        { label: 'ADANI ENT', value: 'NSE:ADANIENT-EQ' }, { label: 'JSW STEEL', value: 'NSE:JSWSTEEL-EQ' }, 
        { label: 'COAL INDIA', value: 'NSE:COALINDIA-EQ' }, { label: 'M&M', value: 'NSE:M&M-EQ' }, 
        { label: 'TATA STEEL', value: 'NSE:TATASTEEL-EQ' }, { label: 'POWER GRID', value: 'NSE:POWERGRID-EQ' }, 
        { label: 'HDFC LIFE', value: 'NSE:HDFCLIFE-EQ' }, { label: 'SBI LIFE', value: 'NSE:SBILIFE-EQ' }, 
        { label: 'BPCL', value: 'NSE:BPCL-EQ' }, { label: 'GRASIM', value: 'NSE:GRASIM-EQ' }, 
        { label: 'EICHER MOT', value: 'NSE:EICHERMOT-EQ' }, { label: 'NESTLE IND', value: 'NSE:NESTLEIND-EQ' }, 
        { label: 'DR REDDY', value: 'NSE:DRREDDY-EQ' }, { label: 'ADANI PORTS', value: 'NSE:ADANIPORTS-EQ' }, 
        { label: 'INDUSINDBK', value: 'NSE:INDUSINDBK-EQ' }, { label: 'TECH M', value: 'NSE:TECHM-EQ' }, 
        { label: 'HINDALCO', value: 'NSE:HINDALCO-EQ' }, { label: 'BRITANNIA', value: 'NSE:BRITANNIA-EQ' },
        { label: 'CIPLA', value: 'NSE:CIPLA-EQ' }, { label: 'WIPRO', value: 'NSE:WIPRO-EQ' }, 
        { label: 'APOLLO HOSP', value: 'NSE:APOLLOHOSP-EQ' }, { label: 'DIVIS LAB', value: 'NSE:DIVISLAB-EQ' }, 
        { label: 'LTIM', value: 'NSE:LTIM-EQ' }, { label: 'BAJAJ AUTO', value: 'NSE:BAJAJ-AUTO-EQ' }, 
        { label: 'TATA CONSUM', value: 'NSE:TATACONSUM-EQ' }, { label: 'BAJAJFINSV', value: 'NSE:BAJAJFINSV-EQ' }, 
        { label: 'SHRIRAM FIN', value: 'NSE:SHRIRAMFIN-EQ' }, { label: 'VBL', value: 'NSE:VBL-EQ' },
        { label: 'ZOMATO', value: 'NSE:ZOMATO-EQ' }, { label: 'BEL', value: 'NSE:BEL-EQ' }, 
        { label: 'HAL', value: 'NSE:HAL-EQ' }, { label: 'DLF', value: 'NSE:DLF-EQ' }, 
        { label: 'TRENT', value: 'NSE:TRENT-EQ' }, { label: 'SIEMENS', value: 'NSE:SIEMENS-EQ' }, 
        { label: 'ABBOT INDIA', value: 'NSE:ABBOTINDIA-EQ' }, { label: 'AMBUJA CEM', value: 'NSE:AMBUJACEM-EQ' }, 
        { label: 'BANKBARODA', value: 'NSE:BANKBARODA-EQ' }, { label: 'BERGEPAINT', value: 'NSE:BERGEPAINT-EQ' }, 
        { label: 'CAN BANK', value: 'NSE:CANBK-EQ' }, { label: 'CHOLA FIN', value: 'NSE:CHOLAFIN-EQ' }, 
        { label: 'COLPAL', value: 'NSE:COLPAL-EQ' }, { label: 'DABUR', value: 'NSE:DABUR-EQ' }, 
        { label: 'GAIL', value: 'NSE:GAIL-EQ' }, { label: 'GODREJ CP', value: 'NSE:GODREJCP-EQ' }, 
        { label: 'HAVELLS', value: 'NSE:HAVELLS-EQ' }, { label: 'HERO MOTOCORP', value: 'NSE:HEROMOTOCO-EQ' }, 
        { label: 'ICICI GI', value: 'NSE:ICICIGI-EQ' }, { label: 'ICICI PRU', value: 'NSE:ICICIPRULI-EQ' }, 
        { label: 'IND HOTEL', value: 'NSE:INDHOTEL-EQ' }, { label: 'IOC', value: 'NSE:IOC-EQ' }, 
        { label: 'IRCTC', value: 'NSE:IRCTC-EQ' }, { label: 'JINDAL STEL', value: 'NSE:JINDALSTEL-EQ' }, 
        { label: 'JSW ENERGY', value: 'NSE:JSWENERGY-EQ' }, { label: 'L&T FH', value: 'NSE:L&TFH-EQ' }, 
        { label: 'LODHA', value: 'NSE:LODHA-EQ' }, { label: 'MAX HEALTH', value: 'NSE:MAXHEALTH-EQ' }, 
        { label: 'MOTHERSON', value: 'NSE:MOTHERSON-EQ' }, { label: 'MUTHOOT FIN', value: 'NSE:MUTHOOTFIN-EQ' }, 
        { label: 'PI IND', value: 'NSE:PIIND-EQ' }, { label: 'PNB', value: 'NSE:PNB-EQ' }, 
        { label: 'PIDILITE', value: 'NSE:PIDILITIND-EQ' }, { label: 'RVNL', value: 'NSE:RVNL-EQ' }, 
        { label: 'SRF', value: 'NSE:SRF-EQ' }, { label: 'TATA POWER', value: 'NSE:TATAPOWER-EQ' }, 
        { label: 'TVS MOTOR', value: 'NSE:TVSMOTOR-EQ' }, { label: 'UNITED SPIR', value: 'NSE:UNITDSPR-EQ' }, 
        { label: 'YES BANK', value: 'NSE:YESBANK-EQ' }, { label: 'ZYDUS LIFE', value: 'NSE:ZYDUSLIFE-EQ' },
        { label: 'POLYCAB', value: 'NSE:POLYCAB-EQ' }, { label: 'AB CAPITAL', value: 'NSE:ABCAPITAL-EQ' }, 
        { label: 'ALKEM', value: 'NSE:ALKEM-EQ' }, { label: 'AU SMALL BANK', value: 'NSE:AU SMALL BANK-EQ' }, 
        { label: 'BSOFT', value: 'NSE:BSOFT-EQ' }, { label: 'CUMMINS IND', value: 'NSE:CUMMINSIND-EQ' }, 
        { label: 'ESCORTS', value: 'NSE:ESCORTS-EQ' }, { label: 'IDFC FIRST', value: 'NSE:IDFCFIRSTB-EQ' }, 
        { label: 'MPHASIS', value: 'NSE:MPHASIS-EQ' }, { label: 'OBEROI RLTY', value: 'NSE:OBEROIRLTY-EQ' }, 
        { label: 'PAGE IND', value: 'NSE:PAGEIND-EQ' }, { label: 'PERSISTENT', value: 'NSE:PERSISTENT-EQ' }, 
        { label: 'PETRONET', value: 'NSE:PETRONET-EQ' }, { label: 'REC LTD', value: 'NSE:RECLTD-EQ' }, 
        { label: 'TATA COMM', value: 'NSE:TATACOMM-EQ' }, { label: 'TATA ELXSI', value: 'NSE:TATAELXSI-EQ' }
    ];

    resolutions = [
        { label: '1 Min', value: '1' },
        { label: '3 Min', value: '3' },
        { label: '5 Min', value: '5' },
        { label: '15 Min', value: '15' },
        { label: '30 Min', value: '30' },
        { label: '1 Hour', value: '60' },
        { label: 'Day', value: 'D' },
    ];

    ngOnInit() {
        this.runNifty100Qualifier();
    }

    onSymbolChange() {
        if (this.params.symbol === 'ALL') {
             this.runNifty100Qualifier();
        } else if (this.params.symbol === 'QUALIFIED') {
             this.runStableEdgeScanner();
        } else {
             this.runStrategy();
        }
    }

    runStrategy() {
        if (this.params.symbol === 'ALL') {
            this.runNifty100Qualifier();
        } else if (this.params.symbol === 'QUALIFIED') {
            this.runStableEdgeScanner();
        } else {
            this.runBacktest();
        }
    }

    runBacktest() {
        this.isLoading = true;
        this.isScanning = false;
        this.error = null;
        this.results = null;

        this.api.runRsiBacktest(this.params).subscribe({
            next: (res) => {
                this.isLoading = false;
                if (res.success) {
                    this.results = res;
                    this.showSettings = false;
                } else {
                    this.error = res.message || 'Backtest failed.';
                }
                this.cdr.detectChanges();
            },
            error: (err) => {
                this.isLoading = false;
                this.error = err.error?.message || err.error?.detail || 'Backtest failed.';
                this.cdr.detectChanges();
            }
        });
    }

    async runNifty100Qualifier() {
        this.isLoading = true;
        this.isAutoQualifying = true;
        this.showSettings = false;
        this.error = null;
        this.results = null;
        this.universeTrades = [];
        this.qualifiedSymbols.clear();

        const initialResults: RsiScanResults = {
            success: true,
            scan_results: [],
            total_scanned: 0,
            profitable_count: 0
        };
        this.scanResults = initialResults;
        this.isScanning = true;
        this.currentProgress = 0;

        const symbolsToScan = this.symbols.filter(s => s.value !== 'NSE:NIFTY50-INDEX').map(s => s.value);
        const total = symbolsToScan.length;

        const qualifierParams = {
            ...this.params,
            date_from: this.getYesterdayDate(),
            date_to: this.getActualYesterdayDate()
        };

        for (let i = 0; i < total; i++) {
            const sym = symbolsToScan[i];
            this.scanningSymbol = sym.replace('NSE:', '').replace('-EQ', '');
            this.currentProgress = Math.round((i / total) * 100);
            this.cdr.detectChanges();

            try {
                const res = await this.api.runRsiBacktest({
                    ...qualifierParams,
                    symbol: sym
                }).toPromise();

                if (res && res.success && res.results && res.results.performance) {
                    const perf = res.results.performance;
                    perf.symbol = sym;
                    initialResults.scan_results?.push(perf);
                    if (perf.cash_pl > 0 && initialResults.profitable_count !== undefined) {
                        initialResults.profitable_count++;
                    }
                    
                    if (perf.win_rate >= this.params.min_accuracy) {
                        this.qualifiedSymbols.add(sym);
                        
                        if (res.results.trade_log) {
                            const tradesWithSymbol = res.results.trade_log.map(t => ({ ...t, symbol: sym.replace('NSE:', '').replace('-EQ', '') }));
                            this.universeTrades = [...this.universeTrades, ...tradesWithSymbol];
                        }
                    }
                }
            } catch (err) {
                console.error(`Failed to scan ${sym}:`, err);
            }
        }

        this.universeTrades.sort((a, b) => new Date(b.entry_time).getTime() - new Date(a.entry_time).getTime());
        this.universeTrades = this.universeTrades.slice(0, 100);

        initialResults.total_scanned = total;
        initialResults.scan_results?.sort((a, b) => b.cash_pl - a.cash_pl);
        
        this.isLoading = false;
        this.isScanning = false;
        this.isAutoQualifying = false;
        this.scanningSymbol = '';
        this.currentProgress = 100;
        this.cdr.detectChanges();
    }

    async runStableEdgeScanner() {
        if (this.qualifiedSymbols.size === 0) {
            this.error = "No symbols have qualified yet. Run a full scan first.";
            return;
        }

        this.isLoading = true;
        this.showSettings = false;
        this.error = null;
        this.results = null;
        this.universeTrades = [];
        
        const initialResults: RsiScanResults = {
            success: true,
            scan_results: [],
            total_scanned: 0,
            profitable_count: 0
        };
        this.scanResults = initialResults;
        this.isScanning = true;
        this.currentProgress = 0;

        const qualifiedList = Array.from(this.qualifiedSymbols);
        const total = qualifiedList.length;

        for (let i = 0; i < total; i++) {
            const sym = qualifiedList[i];
            this.scanningSymbol = sym.replace('NSE:', '').replace('-EQ', '');
            this.currentProgress = Math.round((i / total) * 100);
            this.cdr.detectChanges();

            try {
                const res = await this.api.runRsiBacktest({
                    ...this.params,
                    symbol: sym
                }).toPromise();

                if (res && res.success && res.results && res.results.performance) {
                    const perf = res.results.performance;
                    perf.symbol = sym;
                    initialResults.scan_results?.push(perf);
                    if (perf.cash_pl > 0 && initialResults.profitable_count !== undefined) {
                        initialResults.profitable_count++;
                    }
                    
                    if (res.results.trade_log) {
                        const tradesWithSymbol = res.results.trade_log.map(t => ({ ...t, symbol: sym.replace('NSE:', '').replace('-EQ', '') }));
                        this.universeTrades = [...this.universeTrades, ...tradesWithSymbol];
                    }
                }
            } catch (err) {
                console.error(`Failed to scan ${sym}:`, err);
            }
        }

        this.universeTrades.sort((a, b) => new Date(b.entry_time).getTime() - new Date(a.entry_time).getTime());
        this.universeTrades = this.universeTrades.slice(0, 100);

        initialResults.total_scanned = total;
        initialResults.scan_results?.sort((a, b) => b.cash_pl - a.cash_pl);
        
        this.isLoading = false;
        this.isScanning = false;
        this.scanningSymbol = '';
        this.currentProgress = 100;
        this.cdr.detectChanges();
    }

    getTopPerformers() {
        if (!this.scanResults?.scan_results) return [];
        return [...this.scanResults.scan_results]
             .filter(r => r.win_rate >= this.params.min_accuracy)
            .sort((a, b) => b.cash_pl - a.cash_pl)
            .slice(0, 4);
    }

    getTodayDate(): string {
        return new Date().toISOString().split('T')[0];
    }

    getYesterdayDate(): string {
        const d = new Date();
        d.setDate(d.getDate() - 30); 
        return d.toISOString().split('T')[0];
    }

    getActualYesterdayDate(): string {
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

    formatPnl(val: number): string {
        return (val >= 0 ? '+' : '') + val.toFixed(2);
    }

    viewStockResults(symbol: string) {
        this.params.symbol = symbol;
        this.runStrategy();
    }

    getScannerTotalPl(): number {
        if (!this.scanResults?.scan_results) return 0;
        return this.scanResults.scan_results
            .filter(res => res.win_rate >= this.params.min_accuracy)
            .reduce((sum, res) => sum + res.cash_pl, 0);
    }

    getScannerSuccessRate(): number {
        if (!this.scanResults?.total_scanned || this.scanResults.total_scanned === 0) return 0;
        return (this.scanResults.profitable_count || 0) / this.scanResults.total_scanned * 100;
    }

    isSymbolQualified(symbol: string): boolean {
        if (symbol === 'ALL' || symbol === 'QUALIFIED') return true;
        if (this.qualifiedSymbols.size === 0 && !this.isScanning) return true;
        return this.qualifiedSymbols.has(symbol);
    }
}
