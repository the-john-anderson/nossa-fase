import {
  afterNextRender,
  Component,
  computed,
  type ElementRef,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { type OrderView } from '../../core/api/models';
import { AudioService } from '../../core/audio/audio-service';
import { BrlPipe } from '../../core/money/brl.pipe';
import { Button, Icon, PixelBurst, PixelFrame } from '../../shared';
import { refundNotice } from '../refund/refund-notice';
import { QuadroSouvenir } from './quadro-canvas-export';
import { QuadroPreview } from './quadro-preview';
import { QuadroSessionStore } from './quadro-session.store';
import { tierFor } from './quadro-tiers';
import { StoryInvite } from './story-invite';

/** Pagamento confirmado: a festa volta, mas a confirmação e o valor ficam em texto claro. */
@Component({
  selector: 'app-quadro-celebration',
  imports: [Button, BrlPipe, Icon, PixelBurst, PixelFrame, QuadroPreview, RouterLink, StoryInvite],
  templateUrl: './quadro-celebration.html',
  styleUrl: './quadro-celebration.css',
})
export class QuadroCelebration {
  readonly order = input.required<OrderView>();
  /** `true` na primeira vez que o convidado vê o pedido pago: solta a chuva de pixels e leva o foco. */
  readonly fresh = input.required<boolean>();

  private readonly session = inject(QuadroSessionStore);
  private readonly souvenir = inject(QuadroSouvenir);
  private readonly router = inject(Router);

  protected readonly tier = computed(() => tierFor(this.order().total));
  protected readonly how = computed(() => {
    const { method, installments } = this.order();
    return method === 'pix'
      ? 'pago com Pix'
      : `pago no cartão de crédito${installments > 1 ? ` em ${installments}x sem juros` : ''}`;
  });
  protected readonly refund = computed(() => {
    const { refund, method } = this.order();
    return refund && refundNotice(refund, method);
  });
  protected readonly saving = signal(false);
  protected readonly saveFailed = signal(false);

  private readonly title = viewChild.required<ElementRef<HTMLElement>>('title');
  private readonly burst = viewChild.required(PixelBurst);

  constructor() {
    const audio = inject(AudioService);
    // Quem chegou por um link do site perdeu o foco junto com ele.
    const arrivedByLink = this.router.navigated;
    afterNextRender(() => {
      const title = this.title().nativeElement;
      if (this.fresh() || arrivedByLink) {
        title.focus({ preventScroll: true });
      }
      if (this.fresh()) {
        title.ownerDocument.defaultView?.scrollTo({ top: 0 });
        // Só se ouve se o convidado ligou o som: esta página nasce muda.
        audio.play('level-up');
        this.burst().fire(44, 260);
      }
    });
  }

  protected async save(): Promise<void> {
    if (this.saving()) {
      return;
    }
    this.saving.set(true);
    this.saveFailed.set(false);
    try {
      await this.souvenir.download(this.order().frame_name);
    } catch {
      this.saveFailed.set(true);
    } finally {
      this.saving.set(false);
    }
  }

  protected async startOver(): Promise<void> {
    this.session.startOver(this.order().id);
    await this.router.navigate(['/quadro']);
  }
}
