import { Component, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { TradingApiService } from '../../services/trading-api.service';
import { Router } from '@angular/router';
import { timeout, catchError, finalize } from 'rxjs/operators';
import { of } from 'rxjs';

@Component({
    selector: 'app-login',
    standalone: true,
    imports: [CommonModule],
    templateUrl: './login.component.html',
    styleUrls: ['./login.component.scss']
})
export class LoginComponent implements OnInit {
    loading = false;
    isCheckingAuth = true;
    error: string | null = null;

    constructor(
        private tradingApi: TradingApiService,
        private router: Router
    ) { }

    ngOnInit(): void {
        // Check if already authenticated
        this.checkAuthStatus();
    }

    checkAuthStatus(): void {
        this.isCheckingAuth = true;
        this.error = null;
        console.log('DEBUG: Initiating Fyers auth check...');

        this.tradingApi.getFyersStatus().pipe(
            timeout(5000), // Wait max 5s for the local backend
            catchError(err => {
                console.warn('DEBUG: Auth check timed out or failed. Defaulting to login state.', err);
                return of({ authenticated: false, client_id: '' });
            }),
            finalize(() => {
                this.isCheckingAuth = false;
            })
        ).subscribe({
            next: (res) => {
                console.log('DEBUG: Auth response received:', res);
                if (res && res.authenticated) {
                    this.router.navigate(['/live-terminal']);
                }
            }
        });
    }

    loginWithFyers(): void {
        this.loading = true;
        this.error = null;

        this.tradingApi.getFyersLoginUrl().subscribe({
            next: (res) => {
                if (res.success && res.login_url) {
                    // Absolute redirect to Fyers OAuth
                    window.location.href = res.login_url;
                } else {
                    this.error = 'Could not generate login URL. Please try again.';
                    this.loading = false;
                }
            },
            error: (err) => {
                this.error = 'Server connection failed. Is the backend running?';
                this.loading = false;
            }
        });
    }
}
