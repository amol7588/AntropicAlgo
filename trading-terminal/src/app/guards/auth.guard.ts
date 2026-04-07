import { Injectable } from '@angular/core';
import {
    CanActivate,
    ActivatedRouteSnapshot,
    RouterStateSnapshot,
    UrlTree,
    Router
} from '@angular/router';
import { Observable, of } from 'rxjs';
import { map, catchError } from 'rxjs/operators';
import { TradingApiService } from '../services/trading-api.service';

@Injectable({
    providedIn: 'root'
})
export class AuthGuard implements CanActivate {
    constructor(
        private tradingApi: TradingApiService,
        private router: Router
    ) { }

    canActivate(
        route: ActivatedRouteSnapshot,
        state: RouterStateSnapshot
    ): Observable<boolean | UrlTree> {

        // Check Fyers authentication status
        return this.tradingApi.getFyersStatus().pipe(
            map(res => {
                if (res && res.authenticated) {
                    return true;
                } else {
                    // If not authenticated, redirect to login page
                    return this.router.parseUrl('/login');
                }
            }),
            catchError(err => {
                console.error('AuthGuard error:', err);
                return of(this.router.parseUrl('/login'));
            })
        );
    }
}
