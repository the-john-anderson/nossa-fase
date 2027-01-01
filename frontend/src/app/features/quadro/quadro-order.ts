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
import { isCardMethod, type OrderView } from '../../core/api/models';
import { lacksPaymentCode, type OrderWatch, OrderWatcher } from '../../core/api/order-watcher';
import { BrlPipe } from '../../core/money/brl.pipe';
import { CatalogStore } from '../../core/state/catalog.store';
import { Button } from '../../shared';
import { PayIcon, type PayIconName } from '../mochila/pay-icon';
import { PixPayment } from '../order-status/pix-payment';
import { refundedText } from '../refund/refund-notice';
import { QuadroCelebration } from './quadro-celebration';
import { QuadroSessionStore } from './quadro-session.store';

/** Depois disso a tela para de prometer o código "em instantes" e oferece uma saída. */
export const LATE_CODE_MS = 60_000;

interface Ending {
  readonly icon: PayIconName;
  readonly title: string;
  readonly text: string;
}

const MISSING: Ending = {
  icon: 'lock',
  title: 'Pedido não encontrado',
  text: 'Por segurança, um pedido só pode ser consultado no navegador em que foi feito. Se você já pagou, o recibo chega por e-mail assim que o pagamento é confirmado.',
};

function endingFor({ status, method }: OrderView): Ending | null {
  switch (status) {
    case 'pending':
    case 'paid':
      return null;
    case 'declined':
      return {
        icon: 'alert',
        title: 'Pagamento não autorizado',
        text: 'O pagamento não foi autorizado e nada foi cobrado. Volte ao quadro para tentar novamente.',
      };
    case 'expired':
      return isCardMethod(method)
        ? {
            icon: 'alert',
            title: 'Pagamento não confirmado',
            text: 'A operadora do cartão não confirmou este pagamento, e o pedido foi encerrado. Volte ao quadro para tentar novamente.',
          }
        : {
            icon: 'clock',
            title: 'Prazo do Pix expirado',
            text: 'Não recebemos o pagamento dentro do prazo. Não pague mais este código. Se você já pagou, não pague de novo: a confirmação pode demorar, e o recibo chega por e-mail. Se não pagou, volte ao quadro para gerar um novo código Pix.',
          };
    case 'refunded':
      return {
        icon: 'refund',
        title: 'Pagamento estornado',
        text: `${refundedText(method)} Em caso de dúvida, fale com John ou Laila.`,
      };
  }
}

/** Acompanha o presente do quadro até o pagamento cair. Pago, dá lugar à festa. */
@Component({
  selector: 'app-quadro-order',
  imports: [BrlPipe, Button, PayIcon, PixPayment, QuadroCelebration, RouterLink],
  templateUrl: './quadro-order.html',
  styleUrls: [
    '../mochila/payment-surface.css',
    '../order-status/order-status.css',
    './quadro-order.css',
  ],
})
export class QuadroOrder {
  /** Vem da rota `/quadro/pedido/:id`. */
  readonly id = input.required<string>();

  private readonly api = inject(ApiClient);
  private readonly watcher = inject(OrderWatcher);
  private readonly session = inject(QuadroSessionStore);
  protected readonly catalog = inject(CatalogStore);
  private readonly destroyRef = inject(DestroyRef);
  private readonly router = inject(Router);

  private readonly attempt = signal(0);
  private readonly watch = signal<OrderWatch | null>(null);
  protected readonly order = computed(() => {
    const order = this.watch()?.order() ?? null;
    return order?.origin === 'quadro' ? order : null;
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

  protected readonly simulating = signal(false);
  protected readonly simulateFailed = signal(false);

  private readonly missingCode = computed(() => {
    const order = this.order();
    return order !== null && lacksPaymentCode(order);
  });
  protected readonly codeIsLate = signal(false);

  /** Título da tela já com resposta. A festa cuida do foco dela. */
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
    // Vindo do pagamento, o botão em foco deixou de existir. No primeiro carregamento o foco é do navegador.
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
      this.attempt();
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
      if (order?.status === 'pending') {
        this.fresh.set(true);
      }
      untracked(() => {
        if (order && this.session.settle(order)) {
          this.fresh.set(true);
        } else if (missing) {
          this.session.forget(this.id());
        }
      });
    });
    // Um pedido da lojinha tem outra tela, com os presentes dele.
    effect(() => {
      if (this.watch()?.order()?.origin === 'shop') {
        untracked(() => void this.router.navigate(['/pedido', this.id()], { replaceUrl: true }));
      }
    });
  }

  /** Sem código não há como pagar este pedido: dá para fazer outro sem risco de pagar dois. */
  protected async startOver(): Promise<void> {
    this.session.discard(this.id());
    await this.router.navigate(['/quadro']);
  }

  protected retry(): void {
    this.attempt.update((count) => count + 1);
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
