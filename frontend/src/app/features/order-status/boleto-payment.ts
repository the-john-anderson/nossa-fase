import {
  Component,
  computed,
  DestroyRef,
  DOCUMENT,
  type ElementRef,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

import { type BoletoCharge } from '../../core/api/models';
import { BrlPipe } from '../../core/money/brl.pipe';
import { type Cents } from '../../core/money/money';
import { Button } from '../../shared';
import { PayIcon } from '../mochila/pay-icon';
import { drawBarcode } from './boleto-barcode';
import { formatDueDate, groupDigitableLine, isOverdue, OVERDUE_ADVICE } from './boleto-text';

const COPIED_MS = 4000;

@Component({
  selector: 'app-boleto-payment',
  imports: [BrlPipe, Button, PayIcon],
  template: `
    <p class="value">{{ total() | brl }}</p>
    @if (overdue()) {
      <p class="late">Este boleto venceu em {{ dueDate() }}. {{ overdueAdvice }}</p>
    } @else {
      <p>Pague até {{ dueDate() }}, no aplicativo ou no caixa eletrônico de qualquer banco.</p>
    }
    <label for="boleto-line">Linha digitável</label>
    <textarea
      #line
      id="boleto-line"
      rows="2"
      readonly
      data-testid="boleto-line"
      [value]="grouped()"
      (focus)="line.select()"
    ></textarea>
    <button pmButton type="button" size="lg" (click)="copy()">
      <span class="copy-label">
        <app-pay-icon [name]="copied() ? 'check' : 'copy'" />
        {{ copied() ? 'Linha digitável copiada' : 'Copiar linha digitável' }}
      </span>
    </button>
    <p class="note" role="status">{{ copyMessage() }}</p>
    <div class="barcode">
      <svg
        role="img"
        aria-label="Código de barras do boleto"
        preserveAspectRatio="none"
        shape-rendering="crispEdges"
        [attr.viewBox]="'0 0 ' + barcode().width + ' 1'"
      >
        <path [attr.d]="barcode().path" fill="#000" />
      </svg>
    </div>
    <p>
      A linha digitável normalmente também vai por e-mail. Se ela não chegar, copie daqui: esta
      página continua disponível neste navegador.
    </p>
    <p>
      Depois de pagar, a confirmação leva até 3 dias úteis e chega por e-mail; você pode fechar esta
      página.
    </p>
  `,
  styleUrls: ['../mochila/payment-surface.css', './boleto-payment.css'],
})
export class BoletoPayment {
  readonly boleto = input.required<BoletoCharge>();
  readonly total = input.required<Cents>();

  protected readonly grouped = computed(() => groupDigitableLine(this.boleto().digitable_line));
  protected readonly barcode = computed(() => drawBarcode(this.boleto().barcode));
  protected readonly dueDate = computed(() => formatDueDate(this.boleto().due_date));
  protected readonly overdue = computed(() => isOverdue(this.boleto().due_date, Date.now()));
  protected readonly overdueAdvice = OVERDUE_ADVICE;
  protected readonly copied = signal(false);
  protected readonly copyMessage = signal('');

  private readonly line = viewChild.required<ElementRef<HTMLTextAreaElement>>('line');
  private readonly navigator = inject(DOCUMENT).defaultView?.navigator;
  private copiedTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.clearTimer();
    });
  }

  protected async copy(): Promise<void> {
    this.clearTimer();
    try {
      if (!this.navigator) {
        throw new Error('Sem navigator');
      }
      await this.navigator.clipboard.writeText(this.boleto().digitable_line);
      this.copied.set(true);
      this.copyMessage.set(
        'Linha digitável copiada. Cole na área de boletos, no aplicativo do seu banco.',
      );
      this.copiedTimer = setTimeout(() => {
        this.copied.set(false);
      }, COPIED_MS);
    } catch {
      // Sem permissão ou fora de HTTPS: deixa selecionada para copiar à mão.
      this.copied.set(false);
      this.line().nativeElement.focus();
      this.copyMessage.set(
        'Não foi possível copiar automaticamente. A linha digitável está selecionada para você copiar.',
      );
    }
  }

  private clearTimer(): void {
    if (this.copiedTimer !== null) {
      clearTimeout(this.copiedTimer);
      this.copiedTimer = null;
    }
  }
}
