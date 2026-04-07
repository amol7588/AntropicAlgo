import { Component, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router, RouterModule } from '@angular/router';
import { TradingApiService } from '../../services/trading-api.service';

@Component({
  selector: 'app-sidebar',
  standalone: true,
  imports: [CommonModule, RouterModule],
  template: `
    <nav class="sidebar">
      <div class="sidebar__brand">
        <img src="/logo.png?v=8" alt="Hand of Grace Capital" class="sidebar__logo-full">
        <div class="sidebar__brand-container">
          <span class="sidebar__brand-text">Hand of Grace</span>
          <span class="sidebar__brand-sub">Capital</span>
        </div>
      </div>

      <div class="sidebar__menu">
        <div class="menu-section">
          <span class="menu-label">Trading</span>
          <a routerLink="/live-terminal" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">⚡</span>
            <span class="menu-text">Live Terminal</span>
          </a>
          <a routerLink="/volume-spike-scanner" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">📊</span>
            <span class="menu-text">Volume Spike</span>
          </a>
          <a routerLink="/sector-momentum-scanner" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🌐</span>
            <span class="menu-text">Sectoral Momentum</span>
          </a>
          <a routerLink="/smc-scanner" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🏦</span>
            <span class="menu-text">SMC Pattern Scanner</span>
          </a>
        </div>

        <div class="menu-section">
          <span class="menu-label">Backtesting</span>
          <a routerLink="/backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🔍</span>
            <span class="menu-text">SMC Strategy</span>
          </a>
          <a routerLink="/volume-spike-backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🧪</span>
            <span class="menu-text">Vol Spike BT</span>
          </a>
          <a routerLink="/sector-momentum-backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">📉</span>
            <span class="menu-text">Sectoral BT</span>
          </a>
          <a routerLink="/rsi-backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">📈</span>
            <span class="menu-text">RSI Strategy</span>
          </a>
          <a routerLink="/nifty-smc-backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🏢</span>
            <span class="menu-text">Nifty 50 SMC</span>
          </a>
          <a routerLink="/nifty-candle-backtest" routerLinkActive="active" class="menu-item">
            <span class="menu-icon">🕯️</span>
            <span class="menu-text">First Candle</span>
          </a>
        </div>

        <div class="menu-section">
          <span class="menu-label">Settings</span>
          <a class="menu-item" (click)="logout()">
            <span class="menu-icon">🔓</span>
            <span class="menu-text">Logout</span>
          </a>
        </div>
      </div>

      <div class="sidebar__footer">
        <div class="connection-status">
          <span class="status-dot active"></span>
          <span class="status-text">Connected</span>
        </div>
      </div>
    </nav>
  `,
  styles: [`
    .sidebar {
      width: 240px;
      height: 100vh;
      background: #1a1f2e;
      color: #fff;
      display: flex;
      flex-direction: column;
      border-right: 1px solid #2d3748;
      font-family: 'Inter', sans-serif;
    }

    .sidebar__brand {
      padding: 2.5rem 1rem 1.5rem;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 1.25rem;
      border-bottom: 1px solid #2d3748;
      background: linear-gradient(to bottom, rgba(26, 31, 46, 0.9), rgba(26, 31, 46, 0.5));
    }

    .sidebar__logo-full {
      width: 150px;
      height: 150px;
      object-fit: contain;
      filter: brightness(1.2) contrast(1.1) drop-shadow(0 0 15px rgba(212, 175, 55, 0.3));
      transition: all 0.4s ease;
    }

    .sidebar__logo-full:hover {
      transform: scale(1.03);
      filter: brightness(1.3) contrast(1.1) drop-shadow(0 0 25px rgba(212, 175, 55, 0.5));
    }

    .sidebar__brand-container {
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      line-height: 1.1;
    }

    .sidebar__brand-text {
      font-size: 1.15rem;
      font-weight: 900;
      letter-spacing: -0.01em;
      color: #ffffff;
      text-transform: uppercase;
      text-shadow: 0 0 10px rgba(255, 255, 255, 0.1);
    }

    .sidebar__brand-sub {
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.5em;
      color: #dfbd69;
      font-weight: 800;
      margin-top: 4px;
      background: linear-gradient(to right, #bf953f, #fcf6ba, #b38728, #fbf5b7, #aa771c);
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
      filter: drop-shadow(0 0 5px rgba(191, 149, 63, 0.4));
    }

    .sidebar__menu {
      flex: 1;
      padding: 1.5rem 0.75rem;
      display: flex;
      flex-direction: column;
      gap: 1.5rem;
    }

    .menu-section {
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
    }

    .menu-label {
      font-size: 0.65rem;
      text-transform: uppercase;
      letter-spacing: 0.1em;
      color: #718096;
      padding-left: 0.75rem;
      margin-bottom: 0.25rem;
    }

    .menu-item {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      padding: 0.75rem 1rem;
      border-radius: 8px;
      color: #a0aec0;
      text-decoration: none;
      font-size: 0.88rem;
      font-weight: 500;
      transition: all 0.2s;
      cursor: pointer;

      &:hover {
        background: #2d3748;
        color: #fff;
      }

      &.active {
        background: #2563eb;
        color: #fff;
        box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
      }
    }

    .sidebar__footer {
      padding: 1rem 1.5rem;
      border-top: 1px solid #2d3748;
    }

    .connection-status {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.75rem;
      color: #718096;
    }

    .status-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #4a5568;

      &.active {
        background: #48bb78;
        box-shadow: 0 0 8px #48bb78;
      }
    }
  `]
})
export class SidebarComponent {
  private api = inject(TradingApiService);
  private router = inject(Router);

  logout() {
    this.api.logoutFyers().subscribe({
      next: () => this.router.navigate(['/login'])
    });
  }
}
