import {
  afterNextRender,
  Component,
  computed,
  DestroyRef,
  DOCUMENT,
  effect,
  ElementRef,
  inject,
  Injector,
  linkedSignal,
  type Signal,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { FormField, type ReadonlyFieldTree, submit } from '@angular/forms/signals';
import { Router, RouterLink } from '@angular/router';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { isCardMethod, type OrderRequest, type PaymentMethod } from '../../core/api/models';
import { PRIVACY_VERSION } from '../../core/legal/legal';
import { BrlPipe } from '../../core/money/brl.pipe';
import { cents, type Cents, formatBrl, formatBrlNumber, ZERO } from '../../core/money/money';
import { ActiveOrderStore } from '../../core/state/active-order.store';
import { CatalogStore } from '../../core/state/catalog.store';
import { OrderDraftStore } from '../../core/state/order-draft.store';
import { type PaymentAttempt, PaymentAttemptStore } from '../../core/state/payment-attempt.store';
import { Button } from '../../shared';
import { BagSummary } from './bag-summary';
import { cardBrand, maskCpf, maskPhone, maskPostalCode } from './br-documents';
import { CardFields } from './card-fields';
import { canSplit, evenShare, maskAmount, splitTotal } from './card-split';
import {
  type CardModel,
  type CardPlan,
  checkoutForm,
  type CheckoutModel,
  EMPTY_BILLING,
  EMPTY_CARD,
  hasField,
  mapServerErrors,
  type ServerProblem,
  toPaymentFields,
} from './checkout-form';
import { InputMask } from './input-mask';
import { type InstallmentOption, installmentOptions } from './installments';
import { InstallmentsField } from './installments-field';
import { MessageStep } from './message-step';
import { PayIcon, type PayIconName } from './pay-icon';
import {
  ORDER_PAGE_FAILED,
  type PaymentFailure,
  REFUSED_BEFORE_CHARGE,
  toFailure,
} from './payment-failure';
import { PaymentField } from './payment-field';
import { pixAutomaticEndMonth, pixAutomaticOptions } from './pix-automatic';

interface SummaryEntry {
  readonly message: string;
  readonly field: ReadonlyFieldTree<unknown> | null;
}

interface MethodOption {
  readonly method: PaymentMethod;
  readonly title: string;
  readonly hint: string;
  readonly icon: PayIconName;
  readonly disabled: boolean;
}

/** Um cartão na tela: o valor que ele paga e as parcelas que cabem nele. */
interface CardSlot {
  readonly amount: Signal<Cents>;
  readonly choices: Signal<readonly InstallmentOption[]>;
  /** A opção escolhida, ou a maior que ainda cabe. */
  readonly plan: Signal<InstallmentOption | undefined>;
}

type DraftText = Pick<CheckoutModel, 'nickname' | 'message'>;

@Component({
  selector: 'app-checkout',
  imports: [
    BagSummary,
    BrlPipe,
    Button,
    CardFields,
    FormField,
    InputMask,
    InstallmentsField,
    MessageStep,
    PayIcon,
    PaymentField,
    RouterLink,
  ],
  templateUrl: './checkout.html',
  styleUrls: ['./payment-surface.css', './payment-group.css', './checkout.css'],
  host: { '(window:beforeunload)': 'warnBeforeLeaving($event)' },
})
export class Checkout {
  protected readonly draft = inject(OrderDraftStore);
  private readonly catalog = inject(CatalogStore);
  private readonly api = inject(ApiClient);
  private readonly activeOrder = inject(ActiveOrderStore);
  private readonly attempts = inject(PaymentAttemptStore);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly window = inject(DOCUMENT).defaultView;
  private destroyed = false;

  protected readonly payment = computed(() => this.catalog.catalog()?.payment ?? null);
  protected readonly totalProblem = computed(() => this.findTotalProblem());

  /** O convidado já mexeu no valor do primeiro cartão. O texto não basta: pode coincidir com a metade. */
  protected readonly amountTyped = signal(false);
  /**
   * Apelido e recado são públicos e vêm do rascunho, que os apaga quando o pedido é pago. O valor
   * do primeiro cartão é metade do total até o convidado digitar outro.
   */
  private readonly model = linkedSignal<{ text: DraftText; half: string }, CheckoutModel>({
    source: () => ({
      text: { nickname: this.draft.nickname(), message: this.draft.message() },
      half: formatBrlNumber(evenShare(this.draft.total())),
    }),
    computation: ({ text, half }, previous) => {
      const kept = previous?.value ?? {
        full_name: '',
        cpf: '',
        email: '',
        phone: '',
        accept_terms: false,
        method: untracked(this.payment)?.methods[0] ?? 'pix',
        pix_auto_installments: 2,
        first_amount: half,
        first: EMPTY_CARD,
        second: EMPTY_CARD,
        billing: EMPTY_BILLING,
      };
      const isTyped = untracked(this.amountTyped);
      return { ...kept, first_amount: isTyped ? kept.first_amount : half, ...text };
    },
  });
  protected readonly form = checkoutForm(this.model, {
    total: this.draft.total,
    minCharge: computed(() => this.payment()?.min_charge ?? ZERO),
    minInstallment: computed(() => this.payment()?.min_installment ?? ZERO),
    pixAutoMaxInstallments: computed(() => this.payment()?.pix_automatic_max_installments ?? 12),
    nicknameMax: computed(() => this.catalog.catalog()?.limits.nickname_max_length ?? 40),
    messageMax: computed(() => this.catalog.catalog()?.limits.message_max_length ?? 280),
    wantsMessage: this.draft.wantsMessage,
    totalProblem: this.totalProblem,
  });

  protected readonly method = computed(() => this.model().method);
  protected readonly sending = computed(() => this.form().submitting());
  protected readonly termsProblem = computed(() => {
    const terms = this.form.accept_terms();
    return terms.touched() ? (terms.errors()[0]?.message ?? null) : null;
  });

  protected readonly isCard = computed(() => isCardMethod(this.method()));
  protected readonly isSplit = computed(() => this.method() === 'two_cards');
  protected readonly isPixAuto = computed(() => this.method() === 'pix_automatic');
  protected readonly pixAutoChoices = computed(() => {
    const payment = this.payment();
    return payment
      ? pixAutomaticOptions(
          this.draft.total(),
          payment.min_installment,
          payment.pix_automatic_max_installments,
        )
      : [];
  });
  protected readonly pixAutoPlan = computed(() => {
    const choices = this.pixAutoChoices();
    if (choices.length === 0) {
      return null;
    }
    const wanted = this.model().pix_auto_installments;
    const first = choices[0];
    return (
      choices.find(({ count }) => count === wanted) ??
      (first && wanted < first.count ? first : choices.at(-1)) ??
      null
    );
  });
  protected readonly pixAutoEndMonth = computed(() => {
    const plan = this.pixAutoPlan();
    return plan ? pixAutomaticEndMonth(plan.count) : '';
  });
  /** Enquanto o valor é digitado, um número ainda pela metade não reduz as parcelas escolhidas. */
  protected readonly editingAmount = signal(false);
  private readonly shares = computed(() =>
    splitTotal(this.draft.total(), this.model().first_amount),
  );
  protected readonly first = this.cardSlot(
    'first',
    computed(() => (this.isSplit() ? this.shares()[0] : this.draft.total())),
  );
  protected readonly second = this.cardSlot(
    'second',
    computed(() => this.shares()[1]),
  );

  protected readonly options = computed<readonly MethodOption[]>(() => {
    const payment = this.payment();
    if (!payment) {
      return [];
    }
    const total = this.draft.total();
    const longest = this.choicesFor(total, this.model().first).length;
    const isDivisible = canSplit(total, payment.min_charge);
    const pixAutoMax = this.pixAutoChoices().at(-1)?.count ?? 0;
    const canPixAuto = pixAutoMax >= 2;
    const details: Readonly<Record<PaymentMethod, Omit<MethodOption, 'method'>>> = {
      pix: {
        title: 'Pix',
        hint: 'QR Code e código Copia e Cola na próxima tela',
        icon: 'qr',
        disabled: false,
      },
      credit_card: {
        title: 'Cartão de crédito',
        hint: longest === 1 ? 'À vista' : `Em até ${longest}x sem juros`,
        icon: 'card',
        disabled: false,
      },
      boleto: {
        title: 'Boleto',
        hint: 'Vence em 3 dias. Copie o código na próxima tela',
        icon: 'barcode',
        disabled: false,
      },
      two_cards: {
        title: 'Dois cartões',
        hint: isDivisible
          ? 'Divida o valor entre dois cartões de crédito'
          : `Disponível em pedidos a partir de ${formatBrl(cents(payment.min_charge * 2))}`,
        icon: 'cards',
        disabled: !isDivisible,
      },
      pix_automatic: {
        title: 'Pix Automático',
        hint: canPixAuto
          ? `Parcele em até ${pixAutoMax}x mensais sem cartão`
          : `Disponível em pedidos a partir de ${formatBrl(cents(payment.min_installment * 2))}`,
        icon: 'pix-auto',
        disabled: !canPixAuto,
      },
    };
    return payment.methods.map((method) => ({ method, ...details[method] }));
  });
  protected readonly methodProblem = computed(
    () => this.form.method().errors()[0]?.message ?? null,
  );

  /** O leitor de tela anuncia esta linha quando a parcela ou a divisão muda. */
  protected readonly planLabel = computed(() => {
    const first = this.first.plan();
    const second = this.second.plan();
    const pixAuto = this.pixAutoPlan();
    switch (this.method()) {
      case 'pix':
        return 'Pix, à vista';
      case 'boleto':
        return 'Boleto, à vista';
      case 'pix_automatic':
        return pixAuto ? `Pix Automático, ${pixAuto.label}` : 'Pix Automático';
      case 'credit_card':
        return `Cartão de crédito, ${first && first.count > 1 ? first.label : 'à vista'}`;
      case 'two_cards':
        return `Primeiro cartão: ${decapitalize(first?.label ?? '')}. Segundo cartão: ${decapitalize(second?.label ?? '')}.`;
    }
  });
  protected readonly payLabel = computed(() => {
    switch (this.method()) {
      case 'pix':
        return 'Gerar código Pix';
      case 'boleto':
        return 'Gerar boleto';
      case 'pix_automatic':
        return 'Gerar QR Code do Pix Automático';
      case 'credit_card':
      case 'two_cards':
        return `Pagar ${formatBrl(this.draft.total())}`;
    }
  });
  protected readonly receiptNote = computed(() => {
    switch (this.method()) {
      case 'pix':
      case 'credit_card':
        return 'O recibo é enviado por e-mail depois da confirmação do pagamento.';
      case 'boleto':
        return 'O código do boleto aparece na próxima tela e normalmente também vai por e-mail. O recibo é enviado por e-mail depois da confirmação do banco, em até 3 dias úteis após o pagamento.';
      case 'two_cards':
        return 'O recibo é enviado por e-mail depois que os dois cartões são cobrados. Se um deles não for aprovado, o valor do outro não é cobrado ou é devolvido.';
      case 'pix_automatic':
        return 'A 1ª parcela é paga agora no QR Code e autoriza o débito mensal das próximas no aplicativo do seu banco. O recibo chega por e-mail assim que a 1ª parcela for confirmada.';
    }
  });

  protected readonly failure = signal<PaymentFailure | null>(null);
  /** Lembrete de uma tentativa sem resposta, de antes de recarregar ou de trocar a forma de pagar. */
  protected readonly unresolved = computed(
    () => this.attempts.unresolved() && !this.sending() && this.failure() === null,
  );
  private readonly showErrors = signal(false);
  protected readonly summary = computed<readonly SummaryEntry[]>(() => {
    if (!this.showErrors()) {
      return [];
    }
    const seen = new Set<unknown>();
    return this.form()
      .errorSummary()
      .filter(({ fieldTree }) => !seen.has(fieldTree) && seen.add(fieldTree))
      .map(({ kind, message, fieldTree }) => ({
        // O servidor recusa apelido e recado com o humor do mural: aqui vai a versão neutra.
        message:
          kind === 'server' && (fieldTree === this.form.nickname || fieldTree === this.form.message)
            ? 'O recado para o mural não foi aceito. Revise o texto.'
            : this.withCardName(message ?? 'Confira este campo.', fieldTree),
        field: fieldTree === this.form ? null : fieldTree,
      }));
  });
  private readonly problems = viewChild<ElementRef<HTMLElement>>('problems');
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  protected readonly maskAmount = maskAmount;
  protected readonly maskCpf = maskCpf;
  protected readonly maskPostalCode = maskPostalCode;
  protected readonly maskPhone = maskPhone;

  constructor() {
    // O rascunho sobrevive a um pulo até a lojinha; o resto do formulário some com a tela.
    effect(() => {
      this.syncDraft();
    });
    // Quando o total cai, ajusta o Pix Automático para a maior parcela que ainda cabe.
    effect(() => {
      const choices = this.pixAutoChoices();
      if (choices.length === 0) {
        return;
      }
      const min = choices[0]?.count ?? 2;
      const max = choices.at(-1)?.count ?? 2;
      const current = this.model().pix_auto_installments;
      if (current > max) {
        this.form.pix_auto_installments().value.set(max);
      } else if (current < min) {
        this.form.pix_auto_installments().value.set(min);
      }
    });
    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      this.model.update((model) => ({
        ...model,
        full_name: '',
        cpf: '',
        email: '',
        phone: '',
        first: EMPTY_CARD,
        second: EMPTY_CARD,
        billing: EMPTY_BILLING,
      }));
    });
  }

  protected goToPayment(): void {
    this.heading().nativeElement.focus();
  }

  protected choose(method: PaymentMethod): void {
    this.model.update((model) => ({ ...model, method }));
    this.failure.set(null);
    this.editingAmount.set(false);
    // O envio que falhou marcou tudo como tocado: os campos do cartão não nascem com erro.
    this.showErrors.set(false);
    this.resetCards();
  }

  /** O botão some com o aviso: o foco segue para a forma de pagamento que passou a valer. */
  protected switchToPix(): void {
    this.choose('pix');
    afterNextRender(
      () => {
        this.focusMethod('pix');
      },
      { injector: this.injector },
    );
  }

  protected goTo(entry: SummaryEntry): void {
    if (entry.field === this.form.method) {
      this.focusMethod(this.method());
    } else {
      entry.field?.().focusBoundControl();
    }
  }

  protected reload(): void {
    this.window?.location.reload();
  }

  /** `submit` marca os campos como tocados e ignora um segundo envio enquanto o primeiro voa. */
  protected async pay(event: Event, abandoned: PaymentAttempt | null = null): Promise<void> {
    event.preventDefault();
    if (this.sending()) {
      return;
    }
    this.failure.set(null);
    this.showErrors.set(true);
    const valid = await submit(this.form, () => this.send(abandoned));
    // Queda de rede e cartão recusado não são erro de campo: para o `submit` deu tudo certo.
    if ((!valid || this.failure() !== null) && !this.destroyed) {
      this.focusProblems();
    }
  }

  /** Só enquanto a resposta não vem ou se o navegador não guardou a chave da tentativa. */
  protected warnBeforeLeaving(event: BeforeUnloadEvent): void {
    const waiting = this.sending() && this.attempts.unresolved();
    if (waiting || this.attempts.onlyInMemory()) {
      event.preventDefault();
    }
  }

  private async send(abandoned: PaymentAttempt | null): Promise<readonly ServerProblem[]> {
    if (abandoned) {
      this.attempts.abandon(abandoned);
    }
    const order = this.buildOrder();
    const attempt = this.attempts.begin(order);
    let id: string;
    try {
      ({ id } = await this.api.createOrder(order, attempt.key));
    } catch (cause) {
      return this.explain(toApiError(cause), attempt, order.payment.method);
    }
    this.activeOrder.track(id, order);
    this.attempts.accepted(attempt);
    this.clearCards();
    if (!this.destroyed) {
      try {
        await this.router.navigate(['/pedido', id]);
      } catch {
        // A tela do pedido é baixada na hora: sem rede, o pedido existe mas ela não abre.
        this.failure.set(ORDER_PAGE_FAILED);
      }
    }
    return [];
  }

  private explain(
    error: ApiError,
    attempt: PaymentAttempt,
    method: PaymentMethod,
  ): readonly ServerProblem[] {
    if (error.kind === 'payment-declined') {
      this.attempts.notCharged(attempt);
      this.clearCards();
    } else if (error.notCharged) {
      this.attempts.notCharged(attempt);
    } else if (REFUSED_BEFORE_CHARGE.has(error.kind)) {
      this.attempts.refused(attempt);
    } else {
      this.attempts.unanswered(attempt);
    }
    if (error.kind === 'privacy-outdated') {
      // O aceite valia para a versão que saiu do ar.
      this.model.update((model) => ({ ...model, accept_terms: false }));
      this.form.accept_terms().reset();
    }
    const mapped = mapServerErrors(this.form, error.fieldErrors);
    // O cartão e o aceite apagados acima não são campos que o convidado esqueceu de preencher.
    this.showErrors.set(mapped.length > 0);
    if (mapped.length === 0 || mapped.length < error.fieldErrors.length) {
      this.failure.set(toFailure(error, attempt, method));
    }
    return mapped;
  }

  private buildOrder(): OrderRequest {
    this.syncDraft();
    return {
      ...this.draft.toPublicFields(),
      privacy_version: PRIVACY_VERSION,
      expected_total: this.draft.total(),
      ...toPaymentFields(this.model(), {
        first: planOf(this.first),
        second: planOf(this.second),
        pixAuto: this.pixAutoPlan()?.count ?? 2,
      }),
    };
  }

  private cardSlot(card: 'first' | 'second', amount: Signal<Cents>): CardSlot {
    const choices = computed(() => this.choicesFor(amount(), this.model()[card]));
    // Quando a bandeira ou o valor reduz o máximo, fica a maior opção que ainda vale.
    effect(() => {
      const most = Math.max(1, choices().length);
      if (!this.editingAmount() && this.model()[card].installments > most) {
        this.form[card].installments().value.set(most);
      }
    });
    return {
      amount,
      choices,
      plan: computed(
        () => choices()[Math.min(this.model()[card].installments, choices().length) - 1],
      ),
    };
  }

  private choicesFor(amount: Cents, card: CardModel): readonly InstallmentOption[] {
    const payment = this.payment();
    return payment ? installmentOptions(amount, payment, cardBrand(card.number)) : [];
  }

  /** Com dois cartões, o mesmo aviso pode ser de qualquer um deles. */
  private withCardName(message: string, field: ReadonlyFieldTree<unknown>): string {
    if (!this.isSplit()) {
      return message;
    }
    if (hasField(this.form.first, field)) {
      return `Primeiro cartão: ${decapitalize(message)}`;
    }
    return hasField(this.form.second, field) ? `Segundo cartão: ${decapitalize(message)}` : message;
  }

  private focusMethod(method: PaymentMethod): void {
    const target = this.element.nativeElement.querySelector<HTMLInputElement>(
      `input[name="method"][value="${method}"]`,
    );
    if (target && !target.disabled) {
      target.focus();
    } else {
      this.element.nativeElement
        .querySelector<HTMLInputElement>('input[name="method"]:not(:disabled)')
        ?.focus();
    }
  }

  private syncDraft(): void {
    const { nickname, message } = this.model();
    this.draft.nickname.set(nickname);
    this.draft.message.set(message);
  }

  /** As parcelas e a divisão ficam: não são dado de cartão. */
  private clearCards(): void {
    this.model.update((model) => ({
      ...model,
      first: { ...EMPTY_CARD, installments: model.first.installments },
      second: { ...EMPTY_CARD, installments: model.second.installments },
      billing: EMPTY_BILLING,
    }));
    this.resetCards();
  }

  private resetCards(): void {
    this.form.first_amount().reset();
    this.form.first().reset();
    this.form.second().reset();
    this.form.billing().reset();
  }

  private focusProblems(): void {
    afterNextRender(
      () => {
        this.problems()?.nativeElement.focus();
      },
      { injector: this.injector },
    );
  }

  private findTotalProblem(): string | null {
    const catalog = this.catalog.catalog();
    const total = this.draft.total();
    if (!catalog) {
      return null;
    }
    const { min_charge: floor } = catalog.payment;
    if (total < floor) {
      return `O valor mínimo para pagamento é ${formatBrl(floor)}. Faltam ${formatBrl(cents(floor - total))}.`;
    }
    const { max_order_total: limit } = catalog.limits;
    return total > limit
      ? `O valor máximo por pedido é ${formatBrl(limit)}. Para um valor maior, faça mais de um pedido.`
      : null;
  }
}

function planOf({ amount, plan }: CardSlot): CardPlan {
  return { amount: amount(), installments: plan()?.count ?? 1 };
}

function decapitalize(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}
