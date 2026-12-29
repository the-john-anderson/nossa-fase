import { Component, computed, inject, signal } from '@angular/core';

import { Chip } from '../../shared';
import { AdminModeration } from './admin-moderation';
import { AdminOrders } from './admin-orders';
import { AdminRefundsView } from './admin-refunds';
import { AdminSummaryView } from './admin-summary';
import { AdminSummaryState } from './admin-summary-state';

const VIEWS = [
  { id: 'summary', label: 'Resumo' },
  { id: 'orders', label: 'Contribuições' },
  { id: 'refunds', label: 'Devoluções' },
  { id: 'mural', label: 'Mural' },
] as const;

type ViewId = (typeof VIEWS)[number]['id'];

@Component({
  selector: 'app-admin',
  imports: [AdminModeration, AdminOrders, AdminRefundsView, AdminSummaryView, Chip],
  providers: [AdminSummaryState],
  template: `
    <div class="page py-8 sm:py-12">
      <h1 class="text-headline">Painel dos noivos</h1>
      <p class="mt-1 text-on-surface-variant">
        Aqui os valores aparecem de verdade. Nada disto é público.
      </p>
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
      }
    </div>
  `,
})
export class Admin {
  protected readonly views = VIEWS;
  protected readonly view = signal<ViewId>('summary');

  private readonly summary = inject(AdminSummaryState);
  protected readonly openRefunds = computed(() => this.summary.summary()?.open_refunds ?? 0);

  constructor() {
    void this.summary.load();
  }
}
