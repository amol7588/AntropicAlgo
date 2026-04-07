import { Component, OnInit, OnDestroy, ChangeDetectorRef, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient, HttpClientModule } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { interval, Subscription } from 'rxjs';
import { environment } from '../../../environments/environment';

@Component({
  selector: 'app-volume-spike-scanner',
  standalone: true,
  imports: [CommonModule, FormsModule, HttpClientModule],
  templateUrl: './volume-spike-scanner.component.html',
  styleUrls: ['./volume-spike-scanner.component.scss']
})
export class VolumeSpikeScannerComponent implements OnInit, OnDestroy {
  signals: any[] = [];
  loading = false;
  lastUpdated: string = '';
  lookback = 100;
  resolution = '1';
  minBeta = 0.8; // New Beta filter
  autoRefreshSub: Subscription | null = null;
  
  // For the countdown timer
  countdown = 60;
  countdownSub: Subscription | null = null;

  private http = inject(HttpClient);
  private cdr = inject(ChangeDetectorRef);

  ngOnInit() {
    this.runScanner();
    this.startAutoRefresh();
  }

  ngOnDestroy() {
    this.stopAutoRefresh();
  }

  startAutoRefresh() {
    this.stopAutoRefresh();
    this.countdown = 60;
    
    // Countdown timer every second
    this.countdownSub = interval(1000).subscribe(() => {
      this.countdown--;
      if (this.countdown <= 0) {
        this.runScanner();
        this.countdown = 60;
      }
      this.cdr.detectChanges();
    });
  }

  stopAutoRefresh() {
    if (this.countdownSub) {
      this.countdownSub.unsubscribe();
    }
  }

  runScanner() {
    this.loading = true;
    this.cdr.detectChanges();
    
    const payload = {
      resolution: this.resolution,
      lookback: this.lookback
    };
    this.http.post<any>(`${environment.apiUrl}/api/scanner/volume-spike`, payload)
      .subscribe({
        next: (res) => {
          this.signals = res.signals;
          this.lastUpdated = res.timestamp;
          this.loading = false;
          this.cdr.detectChanges();
        },
        error: (err) => {
          console.error('Volume Spike Scanner failed', err);
          this.loading = false;
          this.cdr.detectChanges();
        }
      });
  }

  getRSIDisplay(rsi: any) {
    if (rsi === null || rsi === undefined) return 'N/A';
    return rsi;
  }

  getRSIClass(rsi: any) {
    if (rsi > 70) return 'rsi-overbought';
    if (rsi < 30) return 'rsi-oversold';
    return 'rsi-neutral';
  }

  getVWAPClass(signal: string) {
    return signal === 'ABOVE' ? 'vwap-above' : 'vwap-below';
  }
}
