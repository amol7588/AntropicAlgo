import { Component, inject, ChangeDetectorRef } from '@angular/core';
import { CommonModule, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TradingApiService } from '../../services/trading-api.service';

@Component({
  selector: 'app-sector-momentum-backtest',
  standalone: true,
  imports: [CommonModule, FormsModule, DecimalPipe],
  templateUrl: './sector-momentum-backtest.html',
  styleUrls: ['./sector-momentum-backtest.scss']
})
export class SectorMomentumBacktest {
  private api = inject(TradingApiService);
  private cdr = inject(ChangeDetectorRef);
  
  loading = false;
  results: any = null;
  error: string | null = null;
  showSettings = true;

  params = {
    lookback_days: 30,
    risk_per_trade: 1000,
    rr_ratio: 2.0,
    resolution: "15",
    rsi_period: 14,
    trailing_sl: true
  };

  runBacktest() {
    this.loading = true;
    this.error = null;
    this.results = null;
    this.showSettings = false;
    this.cdr.detectChanges();

    this.api.runSectorMomentumBacktest(this.params).subscribe({
      next: (res) => {
        if (res && res.success) {
          this.results = res;
          this.loading = false;
          this.showSettings = false;
        } else {
          this.error = res?.message || "Backtest ran but produced no trades. Try a longer lookback.";
          this.results = null;
          this.loading = false;
          this.showSettings = true;
        }
        this.cdr.detectChanges();
      },
      error: (err) => {
        this.error = err.error?.detail || "Backtest failed. Please try a shorter lookback.";
        this.loading = false;
        this.showSettings = true;
        this.cdr.detectChanges();
      }
    });
  }

  getOutcomeClass(outcome: string): string {
    if (outcome === 'WIN') return 'outcome-win';
    if (outcome === 'LOSS') return 'outcome-loss';
    return 'outcome-neutral';
  }

  formatPnl(pnl: number): string {
    return (pnl >= 0 ? '+' : '') + pnl.toFixed(2);
  }
}
