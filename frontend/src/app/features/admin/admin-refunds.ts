import { Component, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import {
  type AdminOrder,
  type AdminRefunds,
  isCardMethod,
  type RefundReason,
} from '../../core/api/models';
import { answerDeadline, FullDatePipe, isAnswerLate } from '../../core/dates/dates';
import { BrlPipe } from '../../core/money/brl.pipe';
import { Button, Dialog, Icon } from '../../shared';
import { AdminProblem } from './admin-problem';
import { AdminSummaryState } from './admin-summary-state';
import { cardSplit, paymentLabel, returnedInstallments } from './payment-label';

const REASON_LABELS: Readonly<Record<RefundReason, string>> = {
  duplicate: 'Pagamento em duplicidade',
  wrong_amount: 'Valor digitado errado',
  site_failure: 'Falha do site ou do pagamento',
  unrecognized: 'Não reconhece a cobrança',
  changed_mind: 'Desistência',
  other: 'Outro motivo',
};

@Component({
  selector: 'app-admin-refunds',
  imports: [AdminProblem, BrlPipe, Button, Dialog, FullDatePipe, Icon],
  templateUrl: './admin-refunds.html',
  styleUrls: ['./admin-moderation.css', './admin-refunds.css'],
})
export class AdminRefundsView {
  private readonly api = inject(ApiClient);
  private readonly summary = inject(AdminSummaryState);
  protected readonly refunds = signal<AdminRefunds | null>(null);
  protected readonly groups = computed(() => {
    const board = this.refunds();
    return board === null
      ? []
      : [
          {
            id: 'open-refunds',
            title: 'Em aberto',
            orders: board.open,
            empty: 'Nenhum pedido de devolução em aberto.',
          },
          { id: 'finished-refunds', title: 'Encerradas', orders: board.finished, empty: '' },
        ];
  });
  protected readonly loading = signal(false);
  protected readonly error = signal<ApiError | null>(null);
  /** Pedido à espera de confirmação. Continua preenchido enquanto o diálogo fecha. */
  protected readonly candidate = signal<AdminOrder | null>(null);
  protected readonly confirming = signal(false);
  protected readonly saving = signal<string | null>(null);
  protected readonly failure = signal<{ readonly id: string; readonly error: ApiError } | null>(
    null,
  );
  protected readonly announcement = signal('');
  protected readonly deadline = answerDeadline;
  protected readonly isLate = isAnswerLate;
  protected readonly methodLabel = paymentLabel;
  protected readonly split = cardSplit;
  protected readonly returned = returnedInstallments;
  protected readonly isCard = isCardMethod;

  constructor() {
    void this.load();
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      this.refunds.set(await this.api.getAdminRefunds());
    } catch (cause) {
      this.error.set(toApiError(cause));
    } finally {
      this.loading.set(false);
    }
  }

  protected who(order: AdminOrder): string {
    return order.payer_name ?? 'Dados apagados';
  }

  protected reasonLabel(reason: RefundReason | null): string {
    return reason === null ? 'Apagado com os dados pessoais' : REASON_LABELS[reason];
  }

  protected replyHref({ id, payer_email }: AdminOrder): string | null {
    const subject = encodeURIComponent(`Seu pedido de devolução (${id})`);
    return payer_email === null ? null : `mailto:${payer_email}?subject=${subject}`;
  }

  protected askToClose(order: AdminOrder): void {
    this.candidate.set(order);
    this.confirming.set(true);
  }

  protected confirmClose(): void {
    const order = this.candidate();
    this.confirming.set(false);
    if (order) {
      void this.setClosed(order, true);
    }
  }

  protected async setClosed(order: AdminOrder, closed: boolean): Promise<void> {
    if (this.saving() !== null) {
      return;
    }
    this.saving.set(order.id);
    this.failure.set(null);
    this.announcement.set('');
    try {
      await this.api.setRefundClosed(order.id, closed);
      await Promise.all([this.load(), this.summary.load()]);
      this.announcement.set(
        `Devolução de ${this.who(order)} ${closed ? 'encerrada sem devolver' : 'reaberta'}.`,
      );
    } catch (cause) {
      this.failure.set({ id: order.id, error: toApiError(cause) });
    } finally {
      this.saving.set(null);
    }
  }
}
