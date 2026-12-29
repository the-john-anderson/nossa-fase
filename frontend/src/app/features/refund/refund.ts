import {
  afterNextRender,
  Component,
  computed,
  type ElementRef,
  inject,
  Injector,
  signal,
  viewChild,
} from '@angular/core';
import { FormField, submit } from '@angular/forms/signals';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { type RefundAnswer, type RefundReason } from '../../core/api/models';
import { Button, TextField } from '../../shared';
import { ContactLink } from '../legal/contact-link';
import { PayIcon } from '../mochila/pay-icon';
import { PaymentField } from '../mochila/payment-field';
import {
  isOrderCode,
  mapServerErrors,
  refundForm,
  type RefundModel,
  type ServerProblem,
} from './refund-form';
import { BOLETO_REFUND, refundNotice } from './refund-notice';
import { REFUND_REASONS } from './refund-reasons';

/** Pedido de devolução. O código do pedido pode vir no endereço, depois do `#`, e não chega ao servidor. */
@Component({
  selector: 'app-refund',
  imports: [Button, ContactLink, FormField, PayIcon, PaymentField, RouterLink, TextField],
  templateUrl: './refund.html',
  styleUrls: ['../mochila/payment-surface.css', './refund.css'],
})
export class Refund {
  private readonly api = inject(ApiClient);
  private readonly injector = inject(Injector);
  protected readonly reasons = REFUND_REASONS;
  protected readonly boletoRefund = BOLETO_REFUND;
  private readonly model = signal<RefundModel>({
    order_id: codeFrom(inject(ActivatedRoute).snapshot.fragment),
    email: '',
    reason: '',
    comment: '',
  });
  protected readonly form = refundForm(this.model);
  protected readonly sending = computed(() => this.form().submitting());
  protected readonly reasonProblem = computed(() => {
    const reason = this.form.reason();
    return reason.touched() ? (reason.errors()[0]?.message ?? null) : null;
  });
  protected readonly failure = signal<ApiError | null>(null);
  private readonly answer = signal<RefundAnswer | null>(null);
  protected readonly notice = computed(() => {
    const answer = this.answer();
    return answer && refundNotice(answer.refund, answer.method);
  });

  private readonly title = viewChild.required<ElementRef<HTMLElement>>('title');
  private readonly problem = viewChild<ElementRef<HTMLElement>>('problem');
  private readonly firstReason = viewChild<ElementRef<HTMLInputElement>>('firstReason');

  protected choose(reason: RefundReason): void {
    this.form.reason().value.set(reason);
  }

  /** `submit` marca os campos como tocados e ignora um segundo envio enquanto o primeiro voa. */
  protected async send(event: Event): Promise<void> {
    event.preventDefault();
    this.failure.set(null);
    await submit(this.form, () => this.post());
    if (this.answer()) {
      this.focusLater(() => this.title());
    } else if (this.failure()) {
      this.focusLater(() => this.problem());
    } else {
      this.focusFirstProblem();
    }
  }

  private async post(): Promise<readonly ServerProblem[] | undefined> {
    const { order_id, email, reason, comment } = this.model();
    if (reason === '') {
      return undefined;
    }
    try {
      this.answer.set(
        await this.api.requestRefund({
          order_id: order_id.trim(),
          email: email.trim(),
          reason,
          comment: comment.trim() || null,
        }),
      );
      return undefined;
    } catch (cause) {
      const error = toApiError(cause);
      const mapped = mapServerErrors(this.form, error.fieldErrors);
      if (mapped.length === 0) {
        this.failure.set(error);
      }
      return mapped;
    }
  }

  private focusFirstProblem(): void {
    const { order_id, email, reason, comment } = this.form;
    const wrong = [order_id, email, reason, comment].find((field) => field().invalid());
    if (wrong === reason) {
      this.firstReason()?.nativeElement.focus();
    } else {
      wrong?.().focusBoundControl();
    }
  }

  private focusLater(target: () => ElementRef<HTMLElement> | undefined): void {
    afterNextRender(
      () => {
        target()?.nativeElement.focus();
      },
      { injector: this.injector },
    );
  }
}

function codeFrom(fragment: string | null): string {
  return fragment !== null && isOrderCode(fragment) ? fragment : '';
}
