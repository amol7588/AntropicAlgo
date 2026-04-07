import { Component } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { environment } from '../../../environments/environment';

@Component({
  selector: 'app-volume-spike-backtest',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './volume-spike-backtest.html',
  styleUrls: ['./volume-spike-backtest.scss']
})
export class VolumeSpikeBacktest {
  params = {
    symbol: 'ALL',
    risk_per_trade: 1000,
    rr_ratio: 2.0,
    resolution: '1',
    lookback_days: 10,
    lookback_candles: 100,
    vwap_filter: true,
    rsi_filter: false,
    rsi_buy_above: 50,
    rsi_sell_below: 50
  };

  symbols = [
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

  results: any = null;
  loading = false;
  activeTab: 'summary' | 'trades' = 'summary';

  constructor(private http: HttpClient) {}

  runBacktest() {
    this.loading = true;
    this.results = null;
    this.http.post<any>(`${environment.apiUrl}/api/backtest/volume-spike`, this.params)
      .subscribe({
        next: (res) => {
          this.results = res;
          this.loading = false;
        },
        error: (err) => {
          console.error('Backtest failed', err);
          this.loading = false;
        }
      });
  }

  getTotalPnL() {
    if (!this.results || !this.results.summary) return 0;
    return this.results.summary.reduce((acc: number, curr: any) => acc + curr.pnl, 0);
  }

  getTotalTrades() {
    if (!this.results || !this.results.summary) return 0;
    return this.results.summary.reduce((acc: number, curr: any) => acc + curr.trades, 0);
  }

  getAvgWinRate() {
    if (!this.results || !this.results.summary || this.results.summary.length === 0) return 0;
    const totalWins = this.results.summary.reduce((acc: number, curr: any) => acc + (curr.win_rate * curr.trades / 100), 0);
    const totalTrades = this.getTotalTrades();
    return totalTrades > 0 ? (totalWins / totalTrades) * 100 : 0;
  }
}
