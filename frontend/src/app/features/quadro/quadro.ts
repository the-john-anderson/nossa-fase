import { Location } from '@angular/common';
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
  signal,
  untracked,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { Meta } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { AudioService } from '../../core/audio/audio-service';
import {
  cents,
  type Cents,
  formatBrl,
  formatBrlNumber,
  parseBrlInput,
  ZERO,
} from '../../core/money/money';
import { SectionScroller } from '../../core/stage/section-scroller';
import { CatalogStore } from '../../core/state/catalog.store';
import { Button, Icon, TextField } from '../../shared';
import { installmentOptions } from '../mochila/installments';
import { PayIcon } from '../mochila/pay-icon';
import { FRAME_NAME_MAX, tidyName } from './quadro-name';
import { QuadroPayment } from './quadro-payment';
import { QuadroPreview } from './quadro-preview';
import { QuadroSessionStore } from './quadro-session.store';
import { QUADRO_MIN, QUADRO_TIERS, type QuadroTier, tierFor } from './quadro-tiers';
import { StoryInvite } from './story-invite';

/** O passo do pagamento mora no endereço, para o voltar do celular trazer de volta ao valor. */
export const PAYMENT_FRAGMENT = 'pagamento';
/** Quem digita "100" passa por "1": a zoeira do valor baixo só entra se a pessoa parar nele. */
export const BELOW_DELAY_MS = 700;

const TITLE = 'Quadro dos Apoiadores | John & Laila';
const DESCRIPTION =
  'Deixe um presente de casamento para John & Laila e ganhe um lugar, com nome gigante, no quadro da casa dos dois.';

@Component({
  selector: 'app-quadro',
  imports: [
    Button,
    Icon,
    PayIcon,
    QuadroPayment,
    QuadroPreview,
    RouterLink,
    StoryInvite,
    TextField,
  ],
  templateUrl: './quadro.html',
  styleUrl: './quadro.css',
  host: { '(document:visibilitychange)': 'recheckOrder()' },
})
export class Quadro {
  protected readonly session = inject(QuadroSessionStore);
  protected readonly catalog = inject(CatalogStore);
  private readonly audio = inject(AudioService);
  private readonly document = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly scroller = inject(SectionScroller);
  private readonly fragment = toSignal(this.route.fragment);

  protected readonly nameMax = FRAME_NAME_MAX;
  protected readonly amount = computed<Cents | null>(() => {
    const amount = parseBrlInput(this.session.amount());
    return amount === 0 ? null : amount;
  });
  /** Para a etapa do pagamento, que só abre com um valor aceito. */
  protected readonly due = computed(() => this.amount() ?? ZERO);
  protected readonly frameName = computed(() => tidyName(this.session.frameName()) || null);

  private readonly floor = computed(() =>
    cents(Math.max(QUADRO_MIN, this.catalog.catalog()?.payment.min_charge ?? QUADRO_MIN)),
  );
  protected readonly floorText = computed(() => formatBrl(this.floor()));
  private readonly isTooLow = computed(() => {
    const amount = this.amount();
    return amount !== null && amount < this.floor();
  });
  protected readonly isTooHigh = computed(() => {
    const limit = this.catalog.catalog()?.limits.max_order_total;
    const amount = this.amount();
    return amount !== null && limit !== undefined && amount > limit;
  });
  protected readonly limitText = computed(() => {
    const limit = this.catalog.catalog()?.limits.max_order_total;
    return limit === undefined ? '' : formatBrl(limit);
  });
  protected readonly canPay = computed(
    () => this.amount() !== null && !this.isTooLow() && !this.isTooHigh(),
  );

  /** O convidado parou de digitar: agora vale apontar um texto que não virou valor. */
  private readonly settled = signal(false);
  /** A faixa que o quadro está comemorando. Segue o valor, mas a de valor baixo espera um pouco. */
  protected readonly tier = signal<QuadroTier | null>(
    untracked(() => (this.isTooHigh() ? null : tierFor(this.amount()))),
  );
  protected readonly amountError = computed(() => {
    if (this.isTooHigh()) {
      return `Haja amor! O máximo por pedido é ${this.limitText()}.`;
    }
    if (this.isTooLow()) {
      return this.settled() ? `O valor mínimo é ${this.floorText()}.` : null;
    }
    return this.settled() && this.amount() === null && this.session.amount().trim() !== ''
      ? 'Digite um valor em reais, como 50 ou 1.234,56.'
      : null;
  });
  /** "em até 20x sem juros", com o que cabe no valor digitado. */
  protected readonly installments = computed(() => {
    const payment = this.catalog.catalog()?.payment;
    if (!payment) {
      return '';
    }
    const amount = this.canPay() ? this.amount() : null;
    const most =
      amount === null ? payment.max_installments : installmentOptions(amount, payment, null).length;
    return most > 1 ? `em até ${most}x sem juros` : 'à vista';
  });

  /**
   * Lido quando o endereço muda, e não a cada tecla: recarregada no pagamento, a página volta ao
   * começo e fica lá, porque o valor não é guardado.
   */
  protected readonly paying = linkedSignal(
    () => this.fragment() === PAYMENT_FRAGMENT && untracked(this.canPay),
  );
  /** Depois de aberto, o formulário continua vivo: corrigir o nome não custa redigitar o CPF. */
  protected readonly opened = linkedSignal<boolean, boolean>({
    source: this.paying,
    computation: (paying, previous) => paying || (previous?.value ?? false),
  });

  /** O navegador pode lembrar de um pedido que o HTML pré-renderizado não conhece. */
  protected readonly ready = signal(false);
  /** Pedido que caiu enquanto o convidado estava longe: explica por que os campos esvaziaram. */
  protected readonly paidOrderId = signal<string | null>(null);

  constructor() {
    this.describe();
    this.keepEarlyTyping();
    void this.catalog.load();

    let timer: ReturnType<typeof setTimeout> | undefined;
    inject(DestroyRef).onDestroy(() => {
      clearTimeout(timer);
    });
    effect(() => {
      const next = this.isTooHigh() ? null : tierFor(this.amount());
      clearTimeout(timer);
      if (next?.id === 'below' && untracked(this.tier)?.id !== 'below') {
        timer = setTimeout(() => {
          this.settle();
        }, BELOW_DELAY_MS);
      } else {
        this.react(next);
      }
    });

    effect(() => {
      if (this.paying() && !this.canPay()) {
        untracked(() => void this.changeGift());
      }
    });

    const location = inject(Location);
    effect(() => {
      if (this.ready() && !this.paying() && this.fragment() === PAYMENT_FRAGMENT) {
        location.replaceState(location.path());
      }
    });

    let wasPaying: boolean | undefined;
    effect(() => {
      const paying = this.paying();
      if (wasPaying === undefined) {
        wasPaying = paying;
        return;
      }
      if (paying === wasPaying) {
        return;
      }
      wasPaying = paying;
      afterNextRender(
        () => {
          this.scroller.scrollToAnchor(paying ? PAYMENT_FRAGMENT : 'quadro-title');
        },
        { injector: this.injector },
      );
    });

    afterNextRender(() => {
      this.ready.set(true);
      void this.checkOrder();
    });
  }

  protected type(text: string): void {
    this.settled.set(false);
    this.session.amount.set(text);
  }

  /** Ao sair do campo: arruma o texto ("50" vira "50,00") ou mostra o que falta. */
  protected commitAmount(): void {
    const amount = this.amount();
    if (amount !== null) {
      this.session.amount.set(formatBrlNumber(amount));
    }
    this.settle();
  }

  protected async goToPayment(): Promise<void> {
    if (!this.canPay()) {
      return;
    }
    this.commitAmount();
    this.paying.set(true);
    await this.router.navigate([], {
      relativeTo: this.route,
      fragment: PAYMENT_FRAGMENT,
      queryParamsHandling: 'preserve',
    });
  }

  protected async changeGift(): Promise<void> {
    this.paying.set(false);
    await this.router.navigate([], {
      relativeTo: this.route,
      queryParamsHandling: 'preserve',
      replaceUrl: true,
    });
  }

  /** O convidado volta do app do banco para esta aba. */
  protected recheckOrder(): void {
    if (this.document.visibilityState === 'visible') {
      void this.checkOrder();
    }
  }

  private settle(): void {
    this.settled.set(true);
    this.react(this.isTooHigh() ? null : tierFor(this.amount()));
  }

  private react(next: QuadroTier | null): void {
    const current = untracked(this.tier);
    if (next === current) {
      return;
    }
    this.tier.set(next);
    if (next?.id === 'below') {
      this.audio.play('broke');
    } else if (next) {
      // A moedinha sobe de tom com a faixa, e a última toca a fanfarra.
      const step = QUADRO_TIERS.indexOf(next);
      this.audio.playCoin(step === QUADRO_TIERS.length - 1 ? 101 : step * 25);
    }
  }

  private async checkOrder(): Promise<void> {
    const order = await this.session.check();
    if (order?.status === 'paid') {
      this.paidOrderId.set(order.id);
    }
  }

  /** O HTML pré-renderizado já aceita digitação: o que foi escrito antes da hidratação fica. */
  private keepEarlyTyping(): void {
    const { nativeElement } = inject<ElementRef<HTMLElement>>(ElementRef);
    const typed = (testId: string): string =>
      nativeElement.querySelector<HTMLInputElement>(`[data-testid="${testId}"] input`)?.value ?? '';
    this.session.amount.update((current) => current || typed('quadro-amount'));
    this.session.frameName.update((current) => current || typed('quadro-name'));
  }

  /** O que buscadores e prévias de link mostram. A página inicial tem as dela em index.html. */
  private describe(): void {
    const meta = inject(Meta);
    const home = meta.getTag('property="og:url"')?.content;
    meta.updateTag({ name: 'description', content: DESCRIPTION });
    meta.updateTag({ property: 'og:title', content: TITLE });
    meta.updateTag({ property: 'og:description', content: DESCRIPTION });
    meta.updateTag({ name: 'twitter:title', content: TITLE });
    meta.updateTag({ name: 'twitter:description', content: DESCRIPTION });
    if (home) {
      meta.updateTag({ property: 'og:url', content: new URL('/quadro', home).href });
    }
  }
}
