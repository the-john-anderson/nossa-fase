import {
  afterRenderEffect,
  booleanAttribute,
  Component,
  computed,
  input,
  untracked,
  viewChild,
} from '@angular/core';

import { Icon, PixelBurst } from '../../shared';
import { Couple } from '../../shared/ui/couple';
import { fitName, GENERIC_NAME, NAME_INVITE, tidyName } from './quadro-name';
import { CROWD_NAMES, WEDDING_DATE } from './quadro-scene';
import { type QuadroTier } from './quadro-tiers';

/**
 * O quadro da casa em pixel art: moldura de madeira, a parede de nomes, a foto dos noivos e o nome
 * do convidado por cima de tudo. A faixa de valor muda a foto e os enfeites, nunca o nome.
 */
@Component({
  selector: 'app-quadro-preview',
  imports: [Couple, Icon, PixelBurst],
  templateUrl: './quadro-preview.html',
  styleUrl: './quadro-preview.css',
})
export class QuadroPreview {
  /** Do jeito que o convidado escreveu, ou `null`. */
  readonly name = input.required<string | null>();
  readonly tier = input.required<QuadroTier | null>();
  /** Presente confirmado: entra o selo, e sem nome o convite dá lugar ao título genérico. */
  readonly paid = input(false, { transform: booleanAttribute });

  protected readonly date = WEDDING_DATE;
  /** Sobra texto de propósito: ele passa do papel e é cortado pela moldura. */
  protected readonly crowd = [CROWD_NAMES, CROWD_NAMES.toReversed(), CROWD_NAMES, CROWD_NAMES]
    .flat()
    .join(' • ');
  private readonly written = computed(() => tidyName(this.name() ?? ''));
  protected readonly isInvite = computed(() => this.written() === '' && !this.paid());
  private readonly shown = computed(
    () => this.written() || (this.paid() ? GENERIC_NAME : NAME_INVITE),
  );
  protected readonly fit = computed(() => fitName(this.shown()));
  /** Presente confirmado é festa para todo mundo, qualquer que seja o valor. */
  protected readonly pose = computed(() => (this.paid() ? 'cheer' : (this.tier()?.pose ?? 'hold')));
  protected readonly description = computed(() => {
    const photo = `Quadro com a foto de John e Laila, de ${WEDDING_DATE}`;
    return this.isInvite()
      ? `${photo}, e um espaço enorme para o seu nome.`
      : `${photo}, e em letras gigantes: ${this.shown()}.`;
  });
  private readonly burst = viewChild.required(PixelBurst);

  constructor() {
    // A chuva marca a troca de faixa. A faixa que já estava lá quando o quadro apareceu não conta.
    let last: QuadroTier | null | undefined;
    afterRenderEffect(() => {
      const tier = this.tier();
      const changed = last !== undefined && tier !== last;
      last = tier;
      if (changed && tier !== null) {
        untracked(() => {
          this.celebrate(tier);
        });
      }
    });
  }

  celebrate(tier: QuadroTier): void {
    if (tier.burst) {
      const { count, spread, look } = tier.burst;
      this.burst().fire(count, spread, look);
    }
  }
}
