import { Component, OnInit, OnDestroy, ChangeDetectorRef } from '@angular/core';
import { HttpClient, HttpClientModule } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { environment } from '../../../environments/environment';
import { interval, Subscription } from 'rxjs';

@Component({
  selector: 'app-sector-momentum-scanner',
  templateUrl: './sector-momentum-scanner.component.html',
  styleUrls: ['./sector-momentum-scanner.component.scss'],
  standalone: true,
  imports: [CommonModule, HttpClientModule, FormsModule]
})
export class SectorMomentumScannerComponent implements OnInit, OnDestroy {
  loading = false;
  scanResults: any = null;
  lastUpdated: string = '';
  
  // Settings
  showSettings = false;
  config = {
    refreshIntervalMins: 5,
    resolution: "15",
    showSectorsCount: 10,
    minMomentumScore: 0.3,
    minBeta: 0.8
  };

  resolutions = [
    { label: '1 Minute', value: '1' },
    { label: '5 Minutes', value: '5' },
    { label: '15 Minutes', value: '15' },
    { label: '30 Minutes', value: '30' },
    { label: '1 Hour', value: '60' },
    { label: 'Daily', value: 'D' }
  ];

  countdown: number = this.config.refreshIntervalMins * 60;
  refreshInterval: Subscription | null = null;
  timerInterval: Subscription | null = null;
  Math = Math;

  constructor(private http: HttpClient, private cdr: ChangeDetectorRef) { }

  ngOnInit(): void {
    this.fetchScan();
    this.startTimer();
  }

  ngOnDestroy(): void {
    this.stopIntervals();
  }

  private stopIntervals() {
    if (this.refreshInterval) this.refreshInterval.unsubscribe();
    if (this.timerInterval) this.timerInterval.unsubscribe();
  }

  fetchScan(): void {
    this.loading = true;
    this.cdr.detectChanges();

    const url = `${environment.apiUrl}/api/scanner/sector-momentum?resolution=${this.config.resolution}`;
    this.http.get(url).subscribe({
      next: (res: any) => {
        this.scanResults = res;
        this.lastUpdated = res.timestamp;
        this.loading = false;
        this.resetTimer();
        this.cdr.detectChanges();
      },
      error: (err) => {
        console.error('Scan error:', err);
        this.loading = false;
        this.cdr.detectChanges();
      }
    });
  }

  startTimer(): void {
    this.stopIntervals();

    // Auto-refresh based on config
    this.refreshInterval = interval(this.config.refreshIntervalMins * 60 * 1000).subscribe(() => {
      this.fetchScan();
    });

    // Visual countdown
    this.timerInterval = interval(1000).subscribe(() => {
      if (this.countdown > 0) {
        this.countdown--;
      } else {
        this.resetTimer();
      }
      this.cdr.detectChanges();
    });
  }

  resetTimer(): void {
    this.countdown = this.config.refreshIntervalMins * 60;
  }

  applySettings() {
    this.showSettings = false;
    this.resetTimer();
    this.startTimer();
    this.fetchScan();
  }

  formatCountdown(): string {
    const min = Math.floor(this.countdown / 60);
    const sec = this.countdown % 60;
    return `${min}:${sec < 10 ? '0' : ''}${sec}`;
  }
}
