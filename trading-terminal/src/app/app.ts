import { Component, inject } from '@angular/core';
import { RouterOutlet, Router } from '@angular/router';
import { SidebarComponent } from './components/sidebar/sidebar';
import { CommonModule } from '@angular/common';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, SidebarComponent, CommonModule],
  template: `
    <div class="app-layout" [class.no-sidebar]="isLoginPage()">
      @if (!isLoginPage()) {
        <app-sidebar />
      }
      <main class="main-content">
        <router-outlet />
      </main>
    </div>
  `,
  styles: [`
    .app-layout {
      display: flex;
      height: 100vh;
      overflow: hidden;
      background: var(--bg-primary);
    }
    .main-content {
      flex: 1;
      height: 100vh;
      overflow-y: auto;
      position: relative;
    }
    .no-sidebar {
      display: block;
    }
  `]
})
export class App {
  private router = inject(Router);

  isLoginPage(): boolean {
    return this.router.url === '/login';
  }
}
