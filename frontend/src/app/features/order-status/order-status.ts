import {
  Component,
  computed,
  DestroyRef,
  effect,
  type ElementRef,
  inject,
  input,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { ApiClient } from '../../core/api/api-client';
import { cardShareText } from '../../core/api/card-share';
import {
  type ImmortalTierId,
  isCardMethod,
  type OrderView,
  type PaymentMethod,
} from '../../core/api/models';
import { lacksPaymentCode, type OrderWatch, OrderWatcher } from '../../core/api/order-watcher';
import { lastDueDate } from '../../core/api/pix-automatic-labels';
import { CalendarDatePipe } from '../../core/dates/dates';
import { BrlPipe } from '../../core/money/brl.pipe';
import { ActiveOrderStore } from '../../core/state/active-order.store';
import { CatalogStore } from '../../core/state/catalog.store';
import { MochilaStore } from '../../core/state/mochila.store';
import { Button } from '../../shared';
import { PayIcon, type PayIconName } from '../mochila/pay-icon';
import { refundedText } from '../refund/refund-notice';
import { BoletoPayment } from './boleto-payment';
import { OVERDUE_ADVICE } from './boleto-text';
import { LevelUp } from './level-up';
import { PixAutomaticPlan } from './pix-automatic-plan';
import { PixPayment } from './pix-payment';

/** Depois disso a tela para de prometer o código "em instantes" e oferece uma saída. */
export const LATE_CODE_MS = 60_000;

interface Ending {
  readonly icon: PayIconName;
  readonly title: string;
  readonly text: string;
  readonly retry: boolean;
}

const MISSING: Ending = {
  icon: 'lock',
  title: 'Pedido não encontrado',
  text: 'Por segurança, um pedido só pode ser consultado no navegador em que foi feito. Se você já pagou, o recibo chega por e-mail assim que o pagamento é confirmado.',
  retry: false,
};

const TIER_NAMES: Readonly<Record<Exclude<ImmortalTierId, 'none'>, string>> = {
  common: 'Recado Comum',
  gold: 'Recado Imortal Dourado',
  legendary: 'Modo Lendário',
};

const PENDING: Readonly<Record<PaymentMethod, { readonly title: string; readonly wait: string }>> =
  {
    pix: {
      title: 'Aguardando pagamento via Pix',
      wait: 'Aguardando a confirmação do Pix pelo banco.',
    },
    boleto: {
      title: 'Aguardando pagamento do boleto',
      wait: 'Aguardando a confirmação do boleto pelo banco.',
    },
    credit_card: {
      title: 'Processando pagamento no cartão',
      wait: 'Aguardando a confirmação da operadora do cartão.',
    },
    two_cards: {
      title: 'Processando pagamento nos dois cartões',
      wait: 'Aguardando a confirmação das operadoras dos dois cartões.',
    },
    pix_automatic: {
      title: 'Aguardando 1ª parcela do Pix Automático',
      wait: 'Aguardando o pagamento da 1ª parcela e a autorização do Pix Automático pelo banco.',
    },
  };

function endingFor({ status, method, immortal_tier, pix_automatic }: OrderView): Ending | null {
  switch (status) {
    case 'pending':
    case 'paid':
      return null;
    case 'declined':
      return {
        icon: 'alert',
        title: 'Pagamento não autorizado',
        text:
          method === 'two_cards'
            ? 'O pagamento não foi autorizado em um dos cartões, e nada ficou cobrado em nenhum dos dois; se aparecer uma reserva no extrato, o banco a desfaz em alguns dias. Os presentes continuam na sua Mochila para você tentar novamente.'
            : 'O pagamento não foi autorizado e nada foi cobrado. Os presentes continuam na sua Mochila para você tentar novamente.',
        retry: true,
      };
    case 'expired':
      if (isCardMethod(method)) {
        return {
          icon: 'alert',
          title: 'Pagamento não confirmado',
          text: 'A operadora do cartão não confirmou este pagamento, e o pedido foi encerrado. Os presentes continuam na sua Mochila para você tentar novamente.',
          retry: true,
        };
      }
      if (method === 'boleto') {
        return {
          icon: 'clock',
          title: 'Boleto vencido',
          text: `Não recebemos o pagamento até o vencimento. ${OVERDUE_ADVICE} Os presentes continuam na sua Mochila.`,
          retry: true,
        };
      }
      if (method === 'pix_automatic') {
        const isCancelled = pix_automatic?.status === 'cancelled';
        return {
          icon: 'clock',
          title: isCancelled ? 'Pix Automático cancelado' : 'Prazo do Pix Automático expirado',
          text: `${
            isCancelled
              ? 'A autorização foi cancelada antes da confirmação da 1ª parcela'
              : 'Não recebemos o pagamento da 1ª parcela dentro do prazo'
          }, e nenhuma parcela será debitada. Não pague mais este código. Se você já pagou, não pague de novo: a confirmação pode demorar, e o recibo chega por e-mail. Se não pagou, os presentes continuam na sua Mochila para você tentar novamente.`,
          retry: true,
        };
      }
      return {
        icon: 'clock',
        title: 'Prazo do Pix expirado',
        text: 'Não recebemos o pagamento dentro do prazo. Não pague mais este código. Se você já pagou, não pague de novo: a confirmação pode demorar, e o recibo chega por e-mail. Se não pagou, os presentes continuam na sua Mochila para você gerar um novo código Pix.',
        retry: true,
      };
    case 'refunded':
      return {
        icon: 'refund',
        title: 'Pagamento estornado',
        text: [
          refundedText(method),
          immortal_tier === 'none' ? '' : 'O recado deste pedido foi removido do mural.',
          'Em caso de dúvida, fale com John ou Laila.',
        ]
          .filter(Boolean)
          .join(' '),
        retry: false,
      };
  }
}

@Component({
  selector: 'app-order-status',
  imports: [
    BoletoPayment,
    BrlPipe,
    Button,
    CalendarDatePipe,
    LevelUp,
    PayIcon,
    PixAutomaticPlan,
    PixPayment,
    RouterLink,
  ],
  templateUrl: './order-status.html',
  styleUrls: ['../mochila/payment-surface.css', './order-status.css'],
})
export class OrderStatus {
  /** Vem da rota `/pedido/:id`. */
  readonly id = input.required<string>();

  private readonly api = inject(ApiClient);
  private readonly watcher = inject(OrderWatcher);
  private readonly activeOrder = inject(ActiveOrderStore);
  private readonly mochila = inject(MochilaStore);
  protected readonly catalog = inject(CatalogStore);
  private readonly destroyRef = inject(DestroyRef);
  private readonly router = inject(Router);

  private readonly watch = signal<OrderWatch | null>(null);
  protected readonly order = computed(() => {
    const order = this.watch()?.order() ?? null;
    return order?.origin === 'shop' ? order : null;
  });
  protected readonly closed = computed(() => this.watch()?.mode() === 'closed');
  protected readonly error = computed(() => this.watch()?.error() ?? null);
  /** O pagamento caiu agora, ou o convidado ainda não tinha visto que caiu. */
  protected readonly fresh = signal(false);
  protected readonly ending = computed<Ending | null>(() => {
    const order = this.order();
    if (order) {
      return endingFor(order);
    }
    return this.closed() && this.error()?.kind === 'not-found' ? MISSING : null;
  });

  protected readonly pendingTexts = PENDING;
  protected readonly shareText = cardShareText;
  protected readonly lastDueDate = lastDueDate;

  protected readonly simulating = signal(false);
  protected readonly simulateFailed = signal(false);

  private readonly missingCode = computed(() => {
    const order = this.order();
    return order !== null && lacksPaymentCode(order);
  });
  protected readonly codeIsLate = signal(false);

  /** Título da tela já com resposta. O Level Up cuida do foco dele. */
  private readonly title = viewChild<ElementRef<HTMLElement>>('title');

  constructor() {
    void this.catalog.load();
    effect((onCleanup) => {
      this.codeIsLate.set(false);
      if (this.missingCode()) {
        const timer = setTimeout(() => {
          this.codeIsLate.set(true);
        }, LATE_CODE_MS);
        onCleanup(() => {
          clearTimeout(timer);
        });
      }
    });
    // Vindo do checkout, o botão em foco deixou de existir. No primeiro carregamento o foco é do navegador.
    let needsFocus = this.router.navigated;
    effect(() => {
      const title = this.title()?.nativeElement;
      if (!title) {
        return;
      }
      if (needsFocus) {
        title.focus({ preventScroll: true });
      }
      // Outro título só aparece quando o resultado troca a tela aberta, e o foco sai junto com ela.
      needsFocus = true;
    });
    effect((onCleanup) => {
      const id = this.id();
      const watch = untracked(() => this.watcher.watch(id, this.destroyRef));
      this.watch.set(watch);
      this.fresh.set(false);
      onCleanup(() => {
        watch.stop();
      });
    });
    effect(() => {
      const order = this.order();
      const missing = this.ending() === MISSING;
      if (!this.mochila.restored()) {
        return;
      }
      if (order?.status === 'pending') {
        this.fresh.set(true);
      }
      untracked(() => {
        if (order && this.activeOrder.settle(order)) {
          this.fresh.set(true);
        } else if (missing) {
          this.activeOrder.forget(this.id());
        }
      });
    });
    // Um presente do quadro tem outra tela, sem a Mochila nem o mural.
    effect(() => {
      if (this.watch()?.order()?.origin === 'quadro') {
        untracked(
          () => void this.router.navigate(['/quadro/pedido', this.id()], { replaceUrl: true }),
        );
      }
    });
  }

  protected tierName(tier: Exclude<ImmortalTierId, 'none'>): string {
    return (
      this.catalog.catalog()?.immortal_tiers.find(({ id }) => id === tier)?.name ?? TIER_NAMES[tier]
    );
  }

  /** Sem código não há como pagar este pedido: a Mochila pode virar outro sem risco de pagar dois. */
  protected async startOver(): Promise<void> {
    this.activeOrder.discard(this.id());
    await this.router.navigate(['/mochila']);
  }

  protected retry(): void {
    const id = this.id();
    this.watch()?.stop();
    this.watch.set(this.watcher.watch(id, this.destroyRef));
  }

  protected async simulate(orderId: string): Promise<void> {
    if (this.simulating()) {
      return;
    }
    this.simulating.set(true);
    this.simulateFailed.set(false);
    try {
      await this.api.simulatePayment(orderId);
      await this.watch()?.refresh();
    } catch {
      this.simulateFailed.set(true);
    } finally {
      this.simulating.set(false);
    }
  }
}
