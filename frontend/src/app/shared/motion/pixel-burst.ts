import { Component, DestroyRef, ElementRef, inject } from '@angular/core';
import { type JSAnimation, utils } from 'animejs';

import { type IconName, iconPath } from '../ui/icon-paths';
import { Motion } from './motion';

/** De que são feitos os pedaços: quadrados ou, com `icons`, desenhos do conjunto do site. */
export interface BurstLook {
  readonly colors: readonly string[];
  readonly icons?: readonly IconName[];
}

const CONFETTI: BurstLook = {
  colors: [
    'var(--md-primary)',
    'var(--md-tertiary)',
    'var(--md-secondary)',
    'var(--md-inverse-surface)',
    'var(--pm-sky-3)',
  ],
};
const SVG = 'http://www.w3.org/2000/svg';

/**
 * Chuva de pixels para comemorar: `<pm-pixel-burst #burst />` dentro de um pai `position: relative`
 * e `burst.fire(24)`. Decorativa: com movimento reduzido não acontece nada.
 */
@Component({
  selector: 'pm-pixel-burst',
  host: { 'aria-hidden': 'true' },
  template: '',
  styles: `
    :host {
      position: absolute;
      inset: 50% auto auto 50%;
      z-index: 1;
      width: 0;
      height: 0;
      pointer-events: none;
    }
  `,
})
export class PixelBurst {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly motion = inject(Motion);
  private readonly running = new Set<JSAnimation>();

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      for (const animation of this.running) {
        animation.cancel();
      }
    });
  }

  fire(count = 20, spread = 150, look = CONFETTI): void {
    if (!this.motion.enabled()) {
      return;
    }
    const pieces = Array.from({ length: count }, (_, index) => this.createPiece(index, look));
    this.host.append(...pieces);
    const animation = this.motion.play(pieces, {
      x: () => utils.random(-spread, spread),
      y: [
        { to: () => utils.random(-spread, -spread * 0.3), duration: 380, ease: 'outQuad' },
        { to: () => utils.random(spread * 0.5, spread * 1.2), duration: 720, ease: 'inQuad' },
      ],
      rotate: () => utils.random(-2, 2) * 90,
      opacity: [
        { to: 1, duration: 800 },
        { to: 0, duration: 300 },
      ],
      duration: 1100,
      ease: 'outQuad',
      onComplete: (done: JSAnimation) => {
        this.running.delete(done);
        for (const piece of pieces) {
          piece.remove();
        }
      },
    });
    if (animation) {
      this.running.add(animation);
    }
  }

  private createPiece(index: number, { colors, icons = [] }: BurstLook): HTMLElement {
    const document = this.host.ownerDocument;
    const piece = document.createElement('i');
    const size = 8 + (index % 3) * 4;
    const color = colors[index % colors.length] ?? '';
    const icon = icons[index % icons.length];
    if (icon === undefined) {
      Object.assign(piece.style, {
        position: 'absolute',
        width: `${size}px`,
        height: `${size}px`,
        border: '2px solid var(--pm-ink)',
        background: color,
      });
      return piece;
    }
    // O desenho tem 12x12: ocupa mais do que o quadrado para os degraus aparecerem.
    Object.assign(piece.style, {
      position: 'absolute',
      width: `${size * 1.5}px`,
      height: `${size * 1.5}px`,
      color,
    });
    const svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', '0 0 12 12');
    svg.setAttribute('shape-rendering', 'crispEdges');
    const path = document.createElementNS(SVG, 'path');
    path.setAttribute('d', iconPath(icon));
    path.setAttribute('fill', 'currentColor');
    svg.append(path);
    piece.append(svg);
    return piece;
  }
}
