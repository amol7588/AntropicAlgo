import { Routes } from '@angular/router';
import { LiveTerminalComponent } from './pages/live-terminal/live-terminal.component';
import { LoginComponent } from './pages/login/login.component';
import { BacktestComponent } from './pages/backtest/backtest.component';
import { EmaBacktest } from './pages/ema-backtest/ema-backtest';
import { LiveBacktestComponent } from './pages/live-backtest/live-backtest.component';
import { MqlBacktestComponent } from './pages/mql-backtest/mql-backtest.component';
import { AuthGuard } from './guards/auth.guard';

import { RsiBacktest } from './pages/rsi-backtest/rsi-backtest';
import { Nifty50SmcBacktest } from './pages/nifty50-smc-backtest/nifty50-smc-backtest';
import { Nifty50FirstCandleBacktest } from './pages/nifty50-first-candle-backtest/nifty50-first-candle-backtest';
import { VolumeSpikeScannerComponent } from './pages/volume-spike-scanner/volume-spike-scanner.component';
import { VolumeSpikeBacktest } from './pages/volume-spike-backtest/volume-spike-backtest';
import { SectorMomentumScannerComponent } from './pages/sector-momentum-scanner/sector-momentum-scanner.component';
import { SectorMomentumBacktest } from './pages/sector-momentum-backtest/sector-momentum-backtest';
import { SmcScannerComponent } from './pages/smc-scanner/smc-scanner.component';

export const routes: Routes = [
    { path: '', redirectTo: '/live-terminal', pathMatch: 'full' },
    { path: 'login', component: LoginComponent },
    { path: 'live-terminal',  component: LiveTerminalComponent,  canActivate: [AuthGuard] },
    { path: 'backtest',       component: BacktestComponent,       canActivate: [AuthGuard] },
    { path: 'ema-backtest',   component: EmaBacktest,             canActivate: [AuthGuard] },
    { path: 'rsi-backtest',   component: RsiBacktest,             canActivate: [AuthGuard] },
    { path: 'live-backtest',  component: LiveBacktestComponent,   canActivate: [AuthGuard] },
    { path: 'mql-backtest',   component: MqlBacktestComponent,    canActivate: [AuthGuard] },
    { path: 'nifty-smc-backtest', component: Nifty50SmcBacktest,  canActivate: [AuthGuard] },
    { path: 'nifty-candle-backtest', component: Nifty50FirstCandleBacktest, canActivate: [AuthGuard] },
    { path: 'volume-spike-scanner', component: VolumeSpikeScannerComponent, canActivate: [AuthGuard] },
    { path: 'volume-spike-backtest', component: VolumeSpikeBacktest, canActivate: [AuthGuard] },
    { path: 'sector-momentum-scanner', component: SectorMomentumScannerComponent, canActivate: [AuthGuard] },
    { path: 'sector-momentum-backtest', component: SectorMomentumBacktest, canActivate: [AuthGuard] },
    { path: 'smc-scanner', component: SmcScannerComponent, canActivate: [AuthGuard] },
    { path: '**', redirectTo: '/live-terminal' }
];
