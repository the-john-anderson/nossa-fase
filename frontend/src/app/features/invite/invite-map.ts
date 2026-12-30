import { Component, input } from '@angular/core';

/**
 * Mapa local em pixel art mostrando a estrada de acesso, estação de trem, ponto de ônibus,
 * estacionamento, tenda transparente e jardim do espaço — 100% local, sem scripts de mapa externos.
 */
@Component({
  selector: 'app-invite-map',
  template: `
    <figure class="map-frame">
      <svg
        viewBox="0 0 160 96"
        shape-rendering="crispEdges"
        role="img"
        [attr.aria-label]="'Mapa ilustrativo em pixel art mostrando o caminho até ' + venueName()"
      >
        <!-- Céu / base do gramado -->
        <rect width="160" height="96" fill="#7fc96b" />
        <!-- Textura do gramado -->
        <rect x="12" y="10" width="4" height="2" fill="#6ab556" />
        <rect x="44" y="18" width="4" height="2" fill="#6ab556" />
        <rect x="126" y="14" width="4" height="2" fill="#6ab556" />
        <rect x="134" y="74" width="4" height="2" fill="#6ab556" />
        <rect x="20" y="76" width="4" height="2" fill="#6ab556" />

        <!-- Linha férrea -->
        <rect x="0" y="16" width="160" height="8" fill="#5e5266" />
        <rect x="0" y="17" width="160" height="1" fill="#c6d1ea" />
        <rect x="0" y="22" width="160" height="1" fill="#c6d1ea" />
        <!-- Estação de trem -->
        <rect x="10" y="8" width="24" height="10" fill="#2f468f" />
        <rect x="12" y="10" width="20" height="6" fill="#f1ebf8" />
        <rect x="14" y="12" width="4" height="2" fill="#2f468f" />
        <rect x="20" y="12" width="10" height="2" fill="#5170c4" />

        <!-- Estrada de acesso -->
        <rect x="0" y="52" width="160" height="16" fill="#464b59" />
        <rect x="0" y="52" width="160" height="2" fill="#2c303b" />
        <rect x="0" y="66" width="160" height="2" fill="#2c303b" />
        <!-- Faixa tracejada -->
        <rect x="8" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="30" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="52" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="74" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="96" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="118" y="59" width="12" height="2" fill="#ffd23f" />
        <rect x="140" y="59" width="12" height="2" fill="#ffd23f" />

        <!-- Caminho de pedestres da estação até a estrada -->
        <rect x="20" y="24" width="6" height="28" fill="#d8caa8" />
        <rect x="20" y="24" width="1" height="28" fill="#b7a47b" />
        <rect x="25" y="24" width="1" height="28" fill="#b7a47b" />

        <!-- Ponto de ônibus -->
        <rect x="46" y="70" width="14" height="10" fill="#ea2239" />
        <rect x="48" y="72" width="10" height="6" fill="#ffffff" />
        <rect x="50" y="74" width="6" height="2" fill="#2f468f" />

        <!-- Entrada + Estacionamento do Espaço -->
        <rect x="82" y="38" width="20" height="14" fill="#9a8d7a" />
        <rect x="86" y="42" width="4" height="6" fill="#ffffff" />
        <rect x="94" y="42" width="4" height="6" fill="#ffffff" />

        <!-- Espaço da festa: tenda transparente + piscina decorativa + árvores -->
        <rect x="104" y="28" width="44" height="24" fill="#f1ebf8" />
        <rect x="104" y="28" width="44" height="2" fill="#180d12" />
        <rect x="104" y="50" width="44" height="2" fill="#180d12" />
        <rect x="104" y="28" width="2" height="24" fill="#180d12" />
        <rect x="146" y="28" width="2" height="24" fill="#180d12" />
        <!-- Tenda transparente -->
        <rect x="108" y="32" width="22" height="14" fill="#c6d1ea" />
        <rect x="110" y="34" width="18" height="10" fill="#ffffff" />
        <!-- Piscina decorativa -->
        <rect x="133" y="34" width="11" height="12" fill="#5170c4" />
        <rect x="135" y="36" width="7" height="8" fill="#8ceeff" />

        <!-- Árvores -->
        <rect x="64" y="30" width="10" height="10" fill="#2f7a3a" />
        <rect x="66" y="32" width="6" height="6" fill="#56b34a" />
        <rect x="68" y="40" width="2" height="6" fill="#5d3726" />

        <rect x="114" y="72" width="10" height="10" fill="#2f7a3a" />
        <rect x="116" y="74" width="6" height="6" fill="#56b34a" />
        <rect x="118" y="82" width="2" height="6" fill="#5d3726" />

        <!-- Pin coração no local -->
        <rect x="115" y="14" width="8" height="8" fill="#ea2239" />
        <rect x="114" y="15" width="10" height="5" fill="#ea2239" />
        <rect x="117" y="22" width="4" height="3" fill="#a81330" />
        <rect x="118" y="25" width="2" height="2" fill="#180d12" />
        <rect x="116" y="16" width="2" height="2" fill="#ffffff" />
      </svg>
      <figcaption class="legend">
        <span><span class="dot venue"></span> {{ venueName() }}</span>
        <span><span class="dot train"></span> Estação de trem</span>
        <span><span class="dot bus"></span> Ponto de ônibus</span>
        <span><span class="dot parking"></span> Estacionamento</span>
      </figcaption>
    </figure>
  `,
  styles: `
    .map-frame {
      margin: 0;
      border: 3px solid var(--pm-ink);
      border-radius: var(--shape-md);
      overflow: hidden;
      background: var(--md-surface-container-low);
    }

    svg {
      display: block;
      width: 100%;
      height: auto;
    }

    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem 1rem;
      padding: 0.625rem 0.875rem;
      border-top: 2px solid var(--pm-ink);
      font-size: var(--text-caption);
      font-weight: 600;
    }

    .legend > span {
      display: inline-flex;
      align-items: center;
      gap: 0.375rem;
    }

    .dot {
      display: inline-block;
      width: 0.75rem;
      height: 0.75rem;
      border: 2px solid var(--pm-ink);
      border-radius: 2px;
    }

    .dot.venue {
      background: #ea2239;
    }

    .dot.train {
      background: #2f468f;
    }

    .dot.bus {
      background: #ffd23f;
    }

    .dot.parking {
      background: #9a8d7a;
    }
  `,
})
export class InviteMap {
  readonly venueName = input.required<string>();
}
