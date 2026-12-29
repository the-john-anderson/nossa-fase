import { Component, computed, input } from '@angular/core';

import { type PixAutomaticView } from '../../core/api/models';
import {
  installmentStatusLabel,
  pixAutoPlanStatusLabel,
} from '../../core/api/pix-automatic-labels';
import { CalendarDatePipe } from '../../core/dates/dates';
import { BrlPipe } from '../../core/money/brl.pipe';
import { type Cents, formatBrl } from '../../core/money/money';

@Component({
  selector: 'app-pix-automatic-plan',
  imports: [BrlPipe, CalendarDatePipe],
  template: `
    <section
      class="payment-surface plan"
      aria-labelledby="pix-auto-plan-title"
      data-testid="pix-auto-plan"
    >
      <header class="plan-header">
        <h2 id="pix-auto-plan-title">Plano do Pix Automático</h2>
        <span class="badge" [attr.data-state]="plan().status" data-testid="pix-auto-status">
          {{ statusLabel() }}
        </span>
      </header>

      <div class="progress-block">
        <p class="progress-text" data-testid="pix-auto-progress">
          {{ plan().installments_paid }} de {{ count() }} parcelas pagas ({{
            plan().paid_amount | brl
          }}
          de {{ total() | brl }})
        </p>
        <progress
          [value]="plan().installments_paid"
          [max]="count()"
          [attr.aria-label]="progressAria()"
        ></progress>
        @if (plan().next_due_date; as nextDue) {
          <p class="next-due" data-testid="pix-auto-next-due">
            Próximo débito previsto: <strong>{{ nextDue | calendarDate }}</strong>
          </p>
        }
      </div>

      @if (isStopped()) {
        <p class="reassurance" data-testid="pix-auto-stopped">
          As parcelas já pagas continuam válidas, e nenhuma nova parcela será debitada
          automaticamente.
        </p>
      } @else if (hasUpcoming()) {
        <p class="reminder">
          @if (plan().status === 'created') {
            Seu banco ainda está confirmando a autorização dos próximos débitos. Recarregue esta
            página mais tarde para ver a situação.
          }
          Você pode cancelar as próximas parcelas a qualquer momento no aplicativo do seu banco.
        </p>
      }

      @if (plan().installments.length > 0) {
        <!-- Papéis explícitos: no celular o CSS troca o display e a tabela perderia a semântica. -->
        <table role="table">
          <caption class="sr-only">
            Parcelas do Pix Automático
          </caption>
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col">Parcela</th>
              <th role="columnheader" scope="col">Vencimento</th>
              <th role="columnheader" scope="col" class="number">Valor</th>
              <th role="columnheader" scope="col">Situação</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            @for (item of plan().installments; track item.number) {
              <tr role="row">
                <th role="rowheader" scope="row">{{ item.number }}/{{ count() }}</th>
                <td role="cell">{{ item.due_date | calendarDate }}</td>
                <td role="cell" class="number">{{ item.amount | brl }}</td>
                <td role="cell" class="situation">
                  <span class="row-status" [attr.data-status]="item.status">
                    {{ installmentLabel(item.status) }}
                  </span>
                </td>
              </tr>
            }
          </tbody>
        </table>
      }
    </section>
  `,
  styleUrls: ['../mochila/payment-surface.css', './pix-automatic-plan.css'],
})
export class PixAutomaticPlan {
  readonly plan = input.required<PixAutomaticView>();
  readonly total = input.required<Cents>();
  readonly count = input.required<number>();

  protected readonly statusLabel = computed(() =>
    pixAutoPlanStatusLabel(this.plan(), this.count()),
  );
  /** A autorização acabou antes da última parcela, qualquer que seja o motivo. */
  protected readonly isStopped = computed(() => {
    const { status, installments_paid } = this.plan();
    return ['refused', 'cancelled', 'expired'].includes(status) && installments_paid < this.count();
  });
  protected readonly hasUpcoming = computed(() => {
    const { status, installments } = this.plan();
    return (
      (status === 'active' || status === 'created') &&
      installments.some((item) => item.status === 'scheduled' || item.status === 'created')
    );
  });
  protected readonly progressAria = computed(
    () =>
      `${this.plan().installments_paid} de ${this.count()} parcelas pagas, ${formatBrl(this.plan().paid_amount)} de ${formatBrl(this.total())}`,
  );
  protected readonly installmentLabel = installmentStatusLabel;
}
