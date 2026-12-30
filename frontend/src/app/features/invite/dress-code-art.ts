import { Component, computed, input } from '@angular/core';

import { type DressCodeRole, type EventInfo } from '../../core/api/models';
import { COUPLE_FRAME, COUPLE_PALETTE, JOHN, LAILA } from '../../shared/art/couple-sprites';
import {
  type Palette,
  type PixelLayer,
  type PixelRows,
  toLayers,
} from '../../shared/art/pixel-art';

type ReservedColor = EventInfo['dress_code']['reserved_colors'][number];

const DRESS_START_ROW = 25;

/** Troca só o tecido do vestido nas linhas abaixo do rosto, preservando olhos e sorriso brancos. */
function recolorDress(rows: PixelRows): PixelRows {
  return rows.map((row, index) => (index >= DRESS_START_ROW ? row.replaceAll('W', 'z') : row));
}

const PALETTES: Readonly<Record<DressCodeRole, Palette>> = {
  bride: COUPLE_PALETTE,
  bridesmaids: {
    ...COUPLE_PALETTE,
    z: '#e7b5be',
    l: '#d699a4',
    L: '#c07c89',
    v: '#9f5d6b',
    V: '#6d3945',
  },
  groomsmen: {
    ...COUPLE_PALETTE,
    o: '#565d68',
    n: '#858d99',
    N: '#aeb6c2',
    M: '#cfd6e0',
  },
  groom: {
    ...COUPLE_PALETTE,
    o: '#1f2329',
    n: '#333942',
    N: '#4b525e',
    M: '#6a7280',
  },
};

const SPRITES: Readonly<Record<DressCodeRole, readonly PixelLayer[]>> = {
  bride: toLayers(LAILA.front, PALETTES.bride),
  bridesmaids: toLayers(recolorDress(LAILA.front), PALETTES.bridesmaids),
  groomsmen: toLayers(JOHN.front, PALETTES.groomsmen),
  groom: toLayers(JOHN.front, PALETTES.groom),
};

const SAFE_HEX = /^#[0-9A-Fa-f]{6}$/;

@Component({
  selector: 'app-dress-code-art',
  template: `
    <ul class="roles" aria-label="Cores reservadas para os noivos e padrinhos">
      @for (item of items(); track item.role) {
        <li class="role-card">
          <svg
            class="sprite"
            [attr.viewBox]="viewBox"
            shape-rendering="crispEdges"
            aria-hidden="true"
            focusable="false"
          >
            @for (layer of item.layers; track layer.color) {
              <path [attr.d]="layer.d" [attr.fill]="layer.color" />
            }
          </svg>
          <span class="role-label">{{ item.label }}</span>
          <span class="swatch-line">
            <span
              class="swatch"
              [style.background-color]="item.swatchHex"
              aria-hidden="true"
            ></span>
            <span>{{ item.color_name }}</span>
          </span>
        </li>
      }
    </ul>
  `,
  styles: `
    .roles {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(8.5rem, 1fr));
      gap: 0.75rem;
      list-style: none;
      padding: 0;
      margin: 0;
    }

    .role-card {
      display: grid;
      justify-items: center;
      gap: 0.375rem;
      padding: 0.875rem 0.625rem;
      border: 2px solid var(--md-outline-variant);
      border-radius: var(--shape-md);
      background: var(--md-surface);
      text-align: center;
    }

    .sprite {
      width: 3.5rem;
      height: 5.25rem;
    }

    .role-label {
      font-family: var(--font-display);
      font-size: 1.125rem;
      font-weight: 700;
    }

    .swatch-line {
      display: inline-flex;
      align-items: center;
      gap: 0.375rem;
      color: var(--md-on-surface-variant);
      font-size: var(--text-caption);
      font-weight: 600;
    }

    .swatch {
      display: inline-block;
      width: 0.875rem;
      height: 0.875rem;
      border: 2px solid var(--pm-ink);
      border-radius: 3px;
      flex-shrink: 0;
    }
  `,
})
export class DressCodeArt {
  readonly colors = input.required<readonly ReservedColor[]>();
  protected readonly viewBox = `0 0 ${COUPLE_FRAME.width} ${COUPLE_FRAME.height}`;

  protected readonly items = computed(() =>
    this.colors().map((entry) => ({
      ...entry,
      layers: SPRITES[entry.role],
      swatchHex: SAFE_HEX.test(entry.hex) ? entry.hex : '#cccccc',
    })),
  );
}
