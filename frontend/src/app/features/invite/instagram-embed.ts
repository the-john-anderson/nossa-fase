import {
  afterRenderEffect,
  Component,
  computed,
  DOCUMENT,
  type ElementRef,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

import { Button } from '../../shared';

/** Apenas a URL oficial de incorporação de perfil do Instagram é aceita neste quadro. */
const SAFE_INSTAGRAM_EMBED = /^https:\/\/www\.instagram\.com\/[A-Za-z0-9._]{1,30}\/embed\/?$/;

@Component({
  selector: 'app-instagram-embed',
  imports: [Button],
  template: `
    <div class="embed-card" data-testid="instagram-card">
      <div class="embed-head">
        <div>
          <p class="handle">&#64;{{ handle() }}</p>
          <p class="hint">Fotos e bastidores oficiais do espaço no Instagram.</p>
        </div>
        <a
          pmButton
          variant="outlined"
          [href]="profileUrl()"
          target="_blank"
          rel="noopener noreferrer"
          data-testid="instagram-profile-link"
        >
          Abrir no Instagram
        </a>
      </div>

      @if (canEmbed()) {
        <div
          #host
          class="frame-host"
          [class.loaded]="loaded()"
          data-testid="instagram-embed-host"
        ></div>
        @if (!loaded()) {
          <p class="fallback-note">
            Se o Instagram bloquear a prévia neste navegador, toque em
            <strong>Abrir no Instagram</strong> acima para ver o perfil completo.
          </p>
        }
      } @else {
        <p class="fallback-note">
          Veja as fotos do espaço diretamente em <strong>Abrir no Instagram</strong>.
        </p>
      }
    </div>
  `,
  styles: `
    .embed-card {
      display: grid;
      gap: 0.75rem;
      padding: 1rem;
      border: 2px solid var(--md-outline-variant);
      border-radius: var(--shape-md);
      background: var(--md-surface);
    }

    .embed-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
    }

    .handle {
      font-family: var(--font-display);
      font-size: 1.25rem;
      font-weight: 700;
    }

    .hint,
    .fallback-note {
      color: var(--md-on-surface-variant);
      font-size: var(--text-caption);
    }

    .frame-host {
      min-height: 22rem;
      border: 2px solid var(--md-outline-variant);
      border-radius: var(--shape-md);
      overflow: hidden;
      background: var(--md-surface-container-low);
    }
  `,
})
export class InstagramEmbed {
  readonly handle = input.required<string>();
  readonly profileUrl = input.required<string>();
  readonly embedUrl = input.required<string>();

  private readonly document = inject(DOCUMENT);
  private readonly host = viewChild<ElementRef<HTMLElement>>('host');
  protected readonly loaded = signal(false);
  protected readonly canEmbed = computed(() => SAFE_INSTAGRAM_EMBED.test(this.embedUrl()));

  constructor() {
    afterRenderEffect((onCleanup) => {
      const container = this.host()?.nativeElement;
      const url = this.embedUrl();
      if (!container || !SAFE_INSTAGRAM_EMBED.test(url)) {
        return;
      }
      this.loaded.set(false);
      const frame = this.document.createElement('iframe');
      frame.src = url;
      frame.title = `Perfil oficial @${this.handle()} no Instagram`;
      frame.loading = 'lazy';
      frame.referrerPolicy = 'no-referrer';
      frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-popups');
      frame.style.display = 'block';
      frame.style.width = '100%';
      frame.style.height = '26rem';
      frame.style.border = '0';
      const onLoad = (): void => {
        this.loaded.set(true);
      };
      frame.addEventListener('load', onLoad, { once: true });
      container.replaceChildren(frame);
      onCleanup(() => {
        frame.removeEventListener('load', onLoad);
        container.replaceChildren();
      });
    });
  }
}
