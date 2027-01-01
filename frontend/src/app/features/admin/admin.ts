import { Component, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { type AdminMe } from '../../core/api/models';
import { Button, Chip } from '../../shared';
import { AdminBuyers } from './admin-buyers';
import { AdminLogin } from './admin-login';
import { AdminModeration } from './admin-moderation';
import { AdminOrders } from './admin-orders';
import { AdminProblem } from './admin-problem';
import { AdminRefundsView } from './admin-refunds';
import { AdminSummaryView } from './admin-summary';
import { AdminSummaryState } from './admin-summary-state';

const COUPLE_VIEWS = [
  { id: 'summary', label: 'Resumo' },
  { id: 'orders', label: 'Contribuições' },
  { id: 'refunds', label: 'Devoluções' },
  { id: 'mural', label: 'Mural' },
  { id: 'buyers', label: 'Compradores' },
] as const;

type ViewId = (typeof COUPLE_VIEWS)[number]['id'];

@Component({
  selector: 'app-admin',
  imports: [
    AdminBuyers,
    AdminLogin,
    AdminModeration,
    AdminOrders,
    AdminProblem,
    AdminRefundsView,
    AdminSummaryView,
    Button,
    Chip,
  ],
  providers: [AdminSummaryState],
  template: `
    <div class="page py-8 sm:py-12">
      <div class="admin-header">
        <div>
          <h1 class="text-headline">
            {{ isPlanner() ? 'Painel da cerimonialista' : 'Painel dos noivos' }}
          </h1>
          <p class="mt-1 text-on-surface-variant">
            @if (isPlanner()) {
              Área restrita à cerimonialista. Os dados financeiros ficam apenas com os noivos.
            } @else {
              Aqui os valores aparecem de verdade. Nada disto é público.
            }
          </p>
        </div>
        @if (session(); as me) {
          <div class="session-bar" data-testid="admin-session-bar">
            <span class="session-identity">
              <span class="role-badge">{{
                me.role === 'couple' ? 'Noivos' : 'Cerimonialista'
              }}</span>
              <span class="session-email">{{ me.email }}</span>
            </span>
            <button
              pmButton
              type="button"
              variant="outlined"
              data-testid="admin-logout"
              [loading]="loggingOut()"
              (click)="logout()"
            >
              Sair
            </button>
          </div>
        }
      </div>

      @if (logoutError(); as error) {
        <p class="logout-error mt-4" role="alert" data-testid="admin-logout-error">
          <strong>Você ainda não saiu: a sessão continua aberta neste aparelho.</strong>
          {{ error.message }} Para tentar de novo, use o botão Sair.
        </p>
      }

      @if (checking()) {
        <p class="mt-6" role="status">Verificando acesso...</p>
      } @else if (sessionError(); as error) {
        <app-admin-problem class="mt-6 block" [error]="error" (retry)="checkSession()" />
      } @else if (!session()) {
        <app-admin-login (authenticated)="onAuthenticated($event)" />
      } @else if (isPlanner()) {
        <section class="planner-card mt-6" data-testid="planner-home">
          <h2>Acesso da cerimonialista ativo</h2>
          <p>
            Você está autenticado como cerimonialista. As abas financeiras, contribuições,
            devoluções, mural e base de compradores ficam restritas aos noivos.
          </p>
          <p class="text-on-surface-variant">
            As ferramentas de convidados, disparos de WhatsApp e check-in entram aqui nas próximas
            etapas.
          </p>
        </section>
      } @else {
        <nav class="my-6 flex flex-wrap gap-1.5 sm:gap-2" aria-label="Seções do painel">
          @for (option of views; track option.id) {
            <button
              pmChip
              type="button"
              [selected]="view() === option.id"
              (click)="view.set(option.id)"
            >
              {{ option.label }}
              @if (option.id === 'refunds' && openRefunds() > 0) {
                ({{ openRefunds() }}<span class="sr-only"> esperando vocês</span>)
              }
            </button>
          }
        </nav>
        @switch (view()) {
          @case ('summary') {
            <app-admin-summary />
          }
          @case ('orders') {
            <app-admin-orders />
          }
          @case ('refunds') {
            <app-admin-refunds />
          }
          @case ('mural') {
            <app-admin-moderation />
          }
          @case ('buyers') {
            <app-admin-buyers />
          }
        }
      }
    </div>
  `,
  styles: `
    .admin-header {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      justify-content: space-between;
      gap: 1rem;
    }

    .session-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
    }

    .session-identity {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
    }

    .role-badge {
      display: inline-block;
      padding: 0.125rem 0.625rem;
      border-radius: var(--shape-chip);
      background: var(--md-secondary-container);
      color: var(--md-on-secondary-container);
      font-size: var(--text-caption);
      font-weight: 700;
    }

    .session-email {
      color: var(--md-on-surface-variant);
      font-size: var(--text-caption);
    }

    .logout-error {
      padding: 0.75rem 1rem;
      border: 2px solid var(--md-error);
      border-radius: var(--shape-md);
      background: var(--md-error-container);
      color: var(--md-on-error-container);
    }

    .planner-card {
      display: grid;
      gap: 0.75rem;
      max-width: 40rem;
      padding: 1.5rem;
      border: 2px solid var(--md-outline-variant);
      border-radius: var(--shape-lg);
      background: var(--md-surface-container-low);
    }

    .planner-card h2 {
      font-size: var(--text-title);
    }
  `,
})
export class Admin {
  protected readonly views = COUPLE_VIEWS;
  protected readonly view = signal<ViewId>('summary');
  protected readonly checking = signal(true);
  protected readonly session = signal<AdminMe | null>(null);
  protected readonly sessionError = signal<ApiError | null>(null);
  protected readonly loggingOut = signal(false);
  protected readonly logoutError = signal<ApiError | null>(null);

  private readonly api = inject(ApiClient);
  private readonly summary = inject(AdminSummaryState);
  protected readonly openRefunds = computed(() => this.summary.summary()?.open_refunds ?? 0);
  protected readonly isPlanner = computed(() => this.session()?.role === 'planner');

  constructor() {
    void this.checkSession();
  }

  protected async checkSession(): Promise<void> {
    this.checking.set(true);
    this.sessionError.set(null);
    try {
      const me = await this.api.getAdminMe();
      this.enter(me);
    } catch (cause) {
      const error = toApiError(cause);
      if (error.kind === 'unauthorized') {
        this.session.set(null);
      } else {
        this.sessionError.set(error);
      }
    } finally {
      this.checking.set(false);
    }
  }

  protected onAuthenticated(me: AdminMe): void {
    this.enter(me);
  }

  protected async logout(): Promise<void> {
    if (this.loggingOut()) {
      return;
    }
    this.loggingOut.set(true);
    this.logoutError.set(null);
    try {
      await this.api.logoutAdmin();
      this.session.set(null);
      this.view.set('summary');
    } catch (cause) {
      // Só o servidor encerra a sessão: mostrar o login aqui esconderia um painel ainda aberto.
      this.logoutError.set(toApiError(cause));
    } finally {
      this.loggingOut.set(false);
    }
  }

  private enter(me: AdminMe): void {
    this.session.set(me);
    this.sessionError.set(null);
    if (me.role === 'couple') {
      void this.summary.load();
    }
  }
}
