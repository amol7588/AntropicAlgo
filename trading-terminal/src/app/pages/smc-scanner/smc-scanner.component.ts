import { Component, OnInit, OnDestroy, ChangeDetectorRef, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient, HttpClientModule } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { interval, Subscription } from 'rxjs';
import { environment } from '../../../environments/environment';

@Component({
  selector: 'app-smc-scanner',
  standalone: true,
  imports: [CommonModule, FormsModule, HttpClientModule],
  templateUrl: './smc-scanner.component.html',
  styleUrls: ['./smc-scanner.component.scss']
})
export class SmcScannerComponent implements OnInit, OnDestroy {
  signals: any[] = [];
  loading = false;
  lastUpdated: string = '';
  resolution = '15';
  autoRefreshSub: Subscription | null = null;
  
  // For the countdown timer
  countdown = 120; // 2 minutes for SMC scan as it's heavier
  countdownSub: Subscription | null = null;

  resolutions = [
    { label: '1 Minute', value: '1' },
    { label: '5 Minutes', value: '5' },
    { label: '15 Minutes', value: '15' },
    { label: '30 Minutes', value: '30' },
    { label: '1 Hour', value: '60' },
    { label: 'Daily', value: 'D' }
  ];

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
    this.countdown = 120;
    
    this.countdownSub = interval(1000).subscribe(() => {
      this.countdown--;
      if (this.countdown <= 0) {
        this.runScanner();
        this.countdown = 120;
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
    
    const url = `${environment.apiUrl}/api/scanner/smc?resolution=${this.resolution}`;
    this.http.get<any>(url)
      .subscribe({
        next: (res) => {
          this.signals = res.signals;
          this.lastUpdated = res.timestamp;
          this.loading = false;
          this.cdr.detectChanges();
        },
        error: (err) => {
          console.error('SMC Scanner failed', err);
          this.loading = false;
          this.cdr.detectChanges();
        }
      });
  }

  getPatternClass(pattern: string) {
    if (pattern.includes('BULLISH')) return 'pattern-bullish';
    if (pattern.includes('BEARISH')) return 'pattern-bearish';
    return '';
  }
}
