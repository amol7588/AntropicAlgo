import {
  Component,
  Input,
  OnChanges,
  SimpleChanges,
  OnDestroy,
  AfterViewInit,
  ElementRef,
  ViewChild,
  NgZone,
  ChangeDetectorRef
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

declare const LightweightCharts: any;

export interface ChartSignal {
  time: number;        // Unix timestamp (seconds)
  price: number;
  type: 'bullish' | 'bearish' | string;
  label: string;       // e.g. "ENTRY" or "EXIT"
  color?: string;
}

@Component({
  selector: 'app-price-chart',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="chart-wrapper">
      <!-- Chart Controls Header -->
      <div class="chart-header">
        <div class="chart-title-group">
          <span class="chart-icon">📈</span>
          <span class="chart-title">{{ title }}</span>
          <span class="chart-subtitle" *ngIf="subtitle">{{ subtitle }}</span>
        </div>
        <div class="chart-controls">
          <div class="chart-info-badge">⏰ IST Timezone</div>
        </div>
      </div>

      <!-- Loading bar -->
      <div class="chart-loading-bar" *ngIf="isLoading">
        <div class="chart-loading-bar__fill"></div>
      </div>

      <!-- Error State -->
      <div class="chart-error" *ngIf="error && !isLoading">
        ⚠️ {{ error }}
      </div>

      <!-- Chart Container -->
      <div class="chart-canvas-wrap" #chartContainer [style.height.px]="height" [style.min-height.px]="height">
        <div *ngIf="!hasData && !isLoading && !error" class="chart-empty-state">
          <span class="chart-empty-icon">📊</span>
          <p>No chart data yet. Check filters or try refreshing.</p>
        </div>
      </div>

      <!-- Legend -->
      <div class="chart-legend" *ngIf="hasData">
        <div class="legend-item">
          <span class="legend-dot" style="background:#22c55e"></span> Bullish entry
        </div>
        <div class="legend-item">
          <span class="legend-dot" style="background:#ef4444"></span> Bearish entry
        </div>
        <div class="legend-item">
          <span class="legend-dot" style="background:#f59e0b"></span> Exit
        </div>
        <div class="legend-count">{{ candleCount }} candles · {{ signals?.length || 0 }} signals</div>
      </div>
    </div>
  `,
  styles: [`
    :host { display: block; }

    .chart-wrapper {
      background: var(--bg-surface, #1e2130);
      border: 1px solid var(--border-subtle, #2a2e42);
      border-radius: 12px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    .chart-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0.65rem 1rem;
      border-bottom: 1px solid var(--border-subtle, #2a2e42);
      background: var(--bg-elevated, #252840);
      flex-wrap: wrap;
      gap: 0.5rem;
    }

    .chart-title-group {
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }

    .chart-icon { font-size: 1.1rem; }

    .chart-title {
      font-size: 0.88rem;
      font-weight: 700;
      color: var(--text-primary, #e2e8f0);
      letter-spacing: 0.03em;
    }

    .chart-subtitle {
      font-size: 0.7rem;
      color: var(--text-muted, #94a3b8);
      background: rgba(99,102,241,0.12);
      border: 1px solid rgba(99,102,241,0.3);
      padding: 0.15rem 0.5rem;
      border-radius: 4px;
    }

    .chart-info-badge {
      font-size: 0.7rem;
      color: var(--text-muted, #94a3b8);
      background: rgba(255,255,255,0.05);
      border: 1px solid var(--border-subtle, #2a2e42);
      padding: 0.2rem 0.6rem;
      border-radius: 20px;
    }

    .chart-loading-bar {
      height: 3px;
      background: var(--bg-elevated, #252840);
      overflow: hidden;
      flex-shrink: 0;
      &__fill {
        height: 100%;
        width: 40%;
        background: linear-gradient(90deg, transparent, var(--accent-primary, #6366f1), transparent);
        animation: loadBar 1.4s ease-in-out infinite;
        border-radius: 2px;
      }
    }
    @keyframes loadBar {
      0% { transform: translateX(-200%); }
      100% { transform: translateX(400%); }
    }

    .chart-error {
      padding: 0.6rem 1rem;
      font-size: 0.8rem;
      color: #ef4444;
      background: rgba(239,68,68,0.08);
      border-bottom: 1px solid rgba(239,68,68,0.2);
      flex-shrink: 0;
    }

    .chart-canvas-wrap {
      width: 100%;
      height: 480px;
      min-height: 480px;
      position: relative;
      background: #0d1117;
      flex-shrink: 0;
    }

    .chart-empty-state {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      height: 100%;
      color: var(--text-muted, #94a3b8);
      gap: 0.75rem;
      p {
        font-size: 0.85rem;
        text-align: center;
        line-height: 1.6;
        margin: 0;
        opacity: 0.7;
      }
    }
    .chart-empty-icon { font-size: 2.5rem; opacity: 0.5; }

    .chart-legend {
      display: flex;
      align-items: center;
      gap: 1.25rem;
      padding: 0.45rem 1rem;
      border-top: 1px solid var(--border-subtle, #2a2e42);
      background: var(--bg-elevated, #252840);
      flex-wrap: wrap;
      flex-shrink: 0;
    }

    .legend-item {
      display: flex;
      align-items: center;
      gap: 0.35rem;
      font-size: 0.68rem;
      color: var(--text-muted, #94a3b8);
    }

    .legend-dot {
      width: 8px; height: 8px;
      border-radius: 50%;
      flex-shrink: 0;
    }

    .legend-count {
      margin-left: auto;
      font-size: 0.7rem;
      font-weight: 600;
      color: var(--text-secondary, #cbd5e1);
    }
  `],
})
export class PriceChartComponent implements OnChanges, AfterViewInit, OnDestroy {
  @ViewChild('chartContainer', { static: true }) chartContainer!: ElementRef<HTMLDivElement>;

  @Input() title: string = 'Price Chart';
  @Input() subtitle: string = '';
  @Input() resolution: string = '5';
  @Input() candles: any[] = [];
  @Input() signals: ChartSignal[] = [];
  @Input() todaySignalsOnly: boolean = false;
  @Input() isLoading: boolean = false;
  @Input() error: string = '';
  @Input() height: number = 480;

  hasData = false;
  candleCount = 0;

  private chart: any = null;
  private candleSeries: any = null;
  private resizeObserver: ResizeObserver | null = null;
  private viewReady = false;

  constructor(private zone: NgZone, private cdr: ChangeDetectorRef) { }

  ngAfterViewInit() {
    this.viewReady = true;
    this.initChart();
    if (this.candles?.length) {
      setTimeout(() => this.renderCandles(), 100);
    }
  }

  ngOnChanges(changes: SimpleChanges) {
    if (!this.viewReady) return;

    if (changes['candles']) {
      this.renderCandles();
    } else if (changes['signals']) {
      this.drawSignals();
    }
  }

  ngOnDestroy() {
    this.destroyChart();
    this.resizeObserver?.disconnect();
  }

  private initChart() {
    if (!this.chartContainer?.nativeElement) return;
    if (typeof LightweightCharts === 'undefined') {
      this.error = 'Chart library (LWCharts) not loaded.';
      return;
    }

    const el = this.chartContainer.nativeElement;

    this.chart = LightweightCharts.createChart(el, {
      width: el.clientWidth || 900,
      height: this.height || 480,
      layout: {
        background: { type: 'solid', color: '#0d1117' },
        textColor: '#94a3b8',
        fontFamily: 'Inter, monospace, sans-serif',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#1a2035' },
        horzLines: { color: '#1a2035' },
      },
      crosshair: {
        mode: 1,
        vertLine: { color: '#6366f1', labelBackgroundColor: '#6366f1' },
        horzLine: { color: '#6366f1', labelBackgroundColor: '#6366f1' },
      },
      rightPriceScale: {
        borderColor: '#2a2e42',
        textColor: '#94a3b8',
      },
      localization: {
        locale: 'en-IN',
        timeFormatter: (time: number) => {
          const d = new Date(time * 1000);
          return d.toLocaleString('en-IN', {
            timeZone: 'Asia/Kolkata',
            hour: '2-digit', minute: '2-digit', second: '2-digit',
            hour12: false
          });
        },
      },
      timeScale: {
        borderColor: '#2a2e42',
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (time: number, tickMarkType: any) => {
          const d = new Date(time * 1000);
          const options: Intl.DateTimeFormatOptions = { timeZone: 'Asia/Kolkata', hour12: false };
          if (tickMarkType === 0) options.year = 'numeric';
          else if (tickMarkType === 1) options.month = 'short';
          else if (tickMarkType === 2) { options.day = 'numeric'; options.month = 'short'; }
          else { options.hour = '2-digit'; options.minute = '2-digit'; }
          return d.toLocaleString('en-IN', options);
        },
      },
    });

    this.candleSeries = this.chart.addCandlestickSeries({
      upColor: '#22c55e', downColor: '#ef4444',
      borderUpColor: '#22c55e', borderDownColor: '#ef4444',
      wickUpColor: '#4ade80', wickDownColor: '#f87171',
    });

    this.resizeObserver = new ResizeObserver(() => {
      this.zone.runOutsideAngular(() => {
        if (this.chart && el.clientWidth > 0) {
          this.chart.applyOptions({ width: el.clientWidth });
        }
      });
    });
    this.resizeObserver.observe(el);
  }

  private renderCandles() {
    if (!this.candleSeries || !this.chart) return;

    try {
      const formatted = (this.candles || [])
        .filter(c => c && (c.timestamp || c.time))
        .map(c => ({
          time: (c.timestamp || c.time) as number,
          open: Number(c.open), high: Number(c.high),
          low: Number(c.low), close: Number(c.close),
        }))
        .filter(c => !isNaN(c.time) && !isNaN(c.open))
        .sort((a, b) => a.time - b.time);

      if (!formatted.length) {
        this.candleSeries.setData([]);
        this.hasData = false;
        this.candleCount = 0;
        return;
      }

      // Ensure strictly increasing
      const unique = [];
      let last = -1;
      for (const c of formatted) { if (c.time > last) { unique.push(c); last = c.time; } }

      this.candleSeries.setData(unique);
      this.candleCount = unique.length;
      this.hasData = unique.length > 0;
      this.chart.timeScale().fitContent();
      this.drawSignals();
      this.cdr.detectChanges();
    } catch (e) {
      console.error('Chart error:', e);
    }
  }

  public drawSignals() {
    if (!this.candleSeries) return;

    const todayStart = this.getTodayStart();
    const sigs = this.todaySignalsOnly
      ? (this.signals || []).filter(s => s.time >= todayStart)
      : (this.signals || []);

    const markers = sigs.map(sig => ({
      time: sig.time,
      position: sig.label.includes('EXIT') ? 'aboveBar' : (sig.type === 'bullish' ? 'belowBar' : 'aboveBar'),
      color: sig.label.includes('EXIT') ? '#f59e0b' : (sig.type === 'bullish' ? '#22c55e' : '#ef4444'),
      shape: sig.label.includes('EXIT') ? 'arrowDown' : (sig.type === 'bullish' ? 'arrowUp' : 'arrowDown'),
      text: sig.label,
      size: 2,
    })).sort((a, b) => a.time - b.time);

    this.candleSeries.setMarkers(markers);
  }

  private getTodayStart(): number {
    const options: Intl.DateTimeFormatOptions = { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' };
    const istStr = new Intl.DateTimeFormat('en-CA', options).format(new Date());
    const midnightIST = new Date(`${istStr}T00:00:00+05:30`);
    return Math.floor(midnightIST.getTime() / 1000);
  }

  private destroyChart() {
    if (this.chart) { try { this.chart.remove(); } catch (_) { } this.chart = null; }
  }
}
