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
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { FormField, type ReadonlyFieldTree, submit } from '@angular/forms/signals';
import { Router, RouterLink } from '@angular/router';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { type QuadroOrderRequest, type QuadroPaymentRequest } from '../../core/api/models';
import { PRIVACY_VERSION } from '../../core/legal/legal';
import { BrlPipe } from '../../core/money/brl.pipe';
import { type Cents, formatBrl, ZERO } from '../../core/money/money';
import { CatalogStore } from '../../core/state/catalog.store';
import { type PaymentAttempt } from '../../core/state/payment-attempt.store';
import { Button } from '../../shared';
import { cardBrand, maskCpf, maskPhone, maskPostalCode } from '../mochila/br-documents';
import { CardFields } from '../mochila/card-fields';
import {
  checkoutForm,
  type CheckoutModel,
  EMPTY_BILLING,
  EMPTY_CARD,
  mapServerErrors,
  type ServerProblem,
  toPaymentFields,
} from '../mochila/checkout-form';
import { InputMask } from '../mochila/input-mask';
import { installmentOptions } from '../mochila/installments';
import { PayIcon, type PayIconName } from '../mochila/pay-icon';
import {
  type FailureWording,
  ORDER_PAGE_FAILED,
  type PaymentFailure,
  REFUSED_BEFORE_CHARGE,
  toFailure,
} from '../mochila/payment-failure';
import { PaymentField } from '../mochila/payment-field';
import { QuadroAttemptStore, QuadroSessionStore } from './quadro-session.store';

type QuadroMethod = QuadroPaymentRequest['method'];

interface MethodOption {
  readonly method: QuadroMethod;
  readonly title: string;
  readonly hint: string;
  readonly icon: PayIconName;
}

interface SummaryEntry {
  readonly message: string;
  readonly field: ReadonlyFieldTree<unknown> | null;
}

const EMPTY_MODEL: CheckoutModel = {
  nickname: '',
  message: '',
  full_name: '',
  cpf: '',
  phone: '',
  email: '',
  accept_terms: false,
  method: 'pix',
  pix_auto_installments: 1,
  first_amount: '',
  first: EMPTY_CARD,
  second: EMPTY_CARD,
  billing: EMPTY_BILLING,
};

/** O formulário é o da Mochila, sem o que não existe aqui: recado, divisão e Pix Automático. */
const NOT_HERE = {
  wantsMessage: signal(false).asReadonly(),
  nicknameMax: signal(0).asReadonly(),
  messageMax: signal(0).asReadonly(),
  minCharge: signal(ZERO).asReadonly(),
  minInstallment: signal(ZERO).asReadonly(),
  pixAutoMaxInstallments: signal(0).asReadonly(),
  /** O piso e o teto são da etapa do valor: ela só abre o pagamento com um valor aceito. */
  totalProblem: signal<string | null>(null).asReadonly(),
};

/** Até o catálogo chegar, o cartão é cobrado à vista. */
const ONE_PAYMENT = {
  min_installment: ZERO,
  max_installments: 1,
  max_installments_other_brands: 1,
};

const WORDING: FailureWording = {
  notCharged:
    'Nada foi cobrado. O valor e o nome para o quadro continuam preenchidos nesta página.',
  resume:
    'Para retomar a tentativa anterior sem nova cobrança, informe os mesmos dados, o mesmo valor, o mesmo nome para o quadro e a mesma forma de pagamento.',
  refusals: new Map([
    [
      'privacy-outdated',
      'Os documentos mudaram depois que você abriu esta página. Recarregue para ler e aceitar a versão atual. O valor, o nome para o quadro e os dados de pagamento precisam ser preenchidos novamente.',
    ],
    [
      'below-floor',
      'O valor está abaixo do mínimo aceito para pagamento. Selecione "Voltar e alterar valor/nome".',
    ],
    [
      'above-limit',
      'O valor está acima do máximo aceito por pedido. Selecione "Voltar e alterar valor/nome".',
    ],
    [
      'payload-too-large',
      'Os dados passaram do tamanho aceito. Revise o preenchimento e tente novamente.',
    ],
  ]),
};

/** Segundo passo de `/quadro`: os dados do pagador, no mesmo tom e com as mesmas peças da Mochila. */
@Component({
  selector: 'app-quadro-payment',
  imports: [BrlPipe, Button, CardFields, FormField, InputMask, PayIcon, PaymentField, RouterLink],
  templateUrl: './quadro-payment.html',
  styleUrls: [
    '../mochila/payment-surface.css',
    '../mochila/payment-group.css',
    '../mochila/checkout.css',
    './quadro-payment.css',
  ],
  host: { '[hidden]': '!open()', '(window:beforeunload)': 'warnBeforeLeaving($event)' },
})
export class QuadroPayment {
  /** Fechado, guarda o que já foi preenchido: corrigir o nome não custa redigitar o CPF. */
  readonly open = input.required<boolean>();
  readonly amount = input.required<Cents>();
  /** Do jeito que vai para o servidor: `null` se o convidado deixou em branco. */
  readonly frameName = input.required<string | null>();
  readonly back = output();

  private readonly session = inject(QuadroSessionStore);
  private readonly attempts = inject(QuadroAttemptStore);
  private readonly catalog = inject(CatalogStore);
  private readonly api = inject(ApiClient);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly window = inject(DOCUMENT).defaultView;
  private destroyed = false;

  private readonly model = signal(EMPTY_MODEL);
  protected readonly form = checkoutForm(this.model, { ...NOT_HERE, total: this.amount });
  protected readonly method = computed(() => this.model().method);
  protected readonly isCard = computed(() => this.method() === 'credit_card');
  protected readonly sending = computed(() => this.form().submitting());

  protected readonly choices = computed(() =>
    installmentOptions(
      this.amount(),
      this.catalog.catalog()?.payment ?? ONE_PAYMENT,
      cardBrand(this.model().first.number),
    ),
  );
  private readonly plan = computed(
    () => this.choices()[Math.min(this.model().first.installments, this.choices().length) - 1],
  );
  protected readonly options = computed<readonly MethodOption[]>(() => {
    const longest = this.choices().length;
    return [
      {
        method: 'pix',
        title: 'Pix',
        hint: 'QR Code e código Copia e Cola na próxima tela',
        icon: 'qr',
      },
      {
        method: 'credit_card',
        title: 'Cartão de crédito',
        hint: longest === 1 ? 'À vista' : `Em até ${longest}x sem juros`,
        icon: 'card',
      },
    ];
  });
  /** O leitor de tela anuncia esta linha quando a forma de pagar ou a parcela muda. */
  protected readonly planLabel = computed(() => {
    if (!this.isCard()) {
      return 'Pix, à vista';
    }
    const plan = this.plan();
    return `Cartão de crédito, ${plan && plan.count > 1 ? plan.label : 'à vista'}`;
  });
  protected readonly payLabel = computed(() =>
    this.isCard() ? `Pagar ${formatBrl(this.amount())}` : 'Gerar código Pix',
  );

  protected readonly failure = signal<PaymentFailure | null>(null);
  /** Lembrete de uma tentativa sem resposta, de antes de recarregar ou de trocar a forma de pagar. */
  protected readonly unresolved = computed(
    () => this.attempts.unresolved() && !this.sending() && this.failure() === null,
  );
  private readonly showErrors = signal(false);
  protected readonly summary = computed<readonly SummaryEntry[]>(() =>
    this.showErrors()
      ? this.form()
          .errorSummary()
          .filter(
            ({ fieldTree }, index, all) =>
              all.findIndex((other) => other.fieldTree === fieldTree) === index,
          )
          .map(({ message, fieldTree }) => ({
            message: message ?? 'Confira este campo.',
            field: fieldTree === this.form ? null : fieldTree,
          }))
      : [],
  );
  protected readonly termsProblem = computed(() => {
    const terms = this.form.accept_terms();
    return terms.touched() ? (terms.errors()[0]?.message ?? null) : null;
  });
  private readonly problems = viewChild<ElementRef<HTMLElement>>('problems');

  protected readonly maskCpf = maskCpf;
  protected readonly maskPostalCode = maskPostalCode;
  protected readonly maskPhone = maskPhone;

  constructor() {
    // Quando a bandeira ou o valor reduz o máximo, fica a maior opção que ainda vale. Com a etapa
    // fechada o valor está sendo digitado, e um número pela metade não conta.
    effect(() => {
      const most = this.choices().length;
      if (this.open() && this.model().first.installments > most) {
        this.form.first.installments().value.set(most);
      }
    });
    // Voltar ao primeiro passo ou mudar valor/nome descarta o aviso do envio anterior.
    effect(() => {
      this.open();
      this.amount();
      this.frameName();
      this.failure.set(null);
      this.showErrors.set(false);
    });
    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      this.model.set(EMPTY_MODEL);
    });
  }

  protected choose(method: QuadroMethod): void {
    this.model.update((model) => ({ ...model, method }));
    this.failure.set(null);
    // O envio que falhou marcou tudo como tocado: os campos do cartão não nascem com erro.
    this.showErrors.set(false);
    this.resetCard();
  }

  /** O botão some com o aviso: o foco segue para a forma de pagamento que passou a valer. */
  protected switchToPix(): void {
    this.choose('pix');
    this.afterRender(() => {
      this.element.nativeElement
        .querySelector<HTMLInputElement>('input[name="quadro-method"][value="pix"]')
        ?.focus();
    });
  }

  protected goTo(entry: SummaryEntry): void {
    entry.field?.().focusBoundControl();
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
      this.afterRender(() => {
        this.problems()?.nativeElement.focus();
      });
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
    const draft = this.session.draft();
    const order = this.buildOrder();
    const attempt = this.attempts.begin(order);
    let id: string;
    try {
      ({ id } = await this.api.createQuadroOrder(order, attempt.key));
    } catch (cause) {
      return this.explain(toApiError(cause), attempt, order.payment.method);
    }
    this.session.track(id, draft);
    this.attempts.accepted(attempt);
    this.clearCard();
    if (!this.destroyed) {
      try {
        await this.router.navigate(['/quadro/pedido', id], { replaceUrl: true });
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
    method: QuadroMethod,
  ): readonly ServerProblem[] {
    if (error.kind === 'payment-declined') {
      this.attempts.notCharged(attempt);
      this.clearCard();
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
      this.failure.set(toFailure(error, attempt, method, WORDING));
    }
    return mapped;
  }

  private buildOrder(): QuadroOrderRequest {
    const amount = this.amount();
    const plan = { amount, installments: this.plan()?.count ?? 1 };
    const { payer, payment } = toPaymentFields(this.model(), {
      first: plan,
      second: plan,
      pixAuto: 1,
    });
    return {
      amount,
      frame_name: this.frameName(),
      privacy_version: PRIVACY_VERSION,
      payer,
      // A tela só oferece estas duas formas.
      payment: payment.method === 'credit_card' ? payment : { method: 'pix' },
    };
  }

  /** As parcelas ficam: não são dado de cartão. */
  private clearCard(): void {
    this.model.update((model) => ({
      ...model,
      first: { ...EMPTY_CARD, installments: model.first.installments },
      billing: EMPTY_BILLING,
    }));
    this.resetCard();
  }

  private resetCard(): void {
    this.form.first().reset();
    this.form.billing().reset();
  }

  private afterRender(run: () => void): void {
    afterNextRender(run, { injector: this.injector });
  }
}
