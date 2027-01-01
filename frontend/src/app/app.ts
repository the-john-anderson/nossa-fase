import { isPlatformBrowser, Location } from '@angular/common';
import {
  afterNextRender,
  Component,
  DOCUMENT,
  type ElementRef,
  inject,
  Injector,
  PLATFORM_ID,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Meta } from '@angular/platform-browser';
import { NavigationEnd, Router, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs';

import { AudioPreference } from './core/audio/audio-preference';
import { AudioService } from './core/audio/audio-service';
import { MusicDirector } from './core/audio/music-director';
import { Stage } from './core/stage/stage';
import { GuestSessionStore } from './core/state/guest-session.store';
import { MochilaStore } from './core/state/mochila.store';
import { SnackbarRegion } from './shared';
import { Footer } from './shell/footer';
import { Pills, type Place as PillsPlace } from './shell/pills';
import { SoundControl } from './shell/sound-control';

/** `quadro` é uma entrada à parte, sem as pílulas nem a Mochila. */
type Place = PillsPlace | 'quadro';

const PLACES: ReadonlyMap<string, Place> = new Map([
  ['/', 'home'],
  ['/lojinha', 'home'],
  ['/mural', 'home'],
  ['/mochila', 'bag'],
  ['/convite', 'invite'],
  ['/quadro', 'quadro'],
]);

/** Rotas acessíveis direto do quadro: se o som ainda não foi ligado, seguem mudas. */
const QUIET_WITHOUT_SOUND: ReadonlySet<string> = new Set(['/devolucao', '/privacidade', '/termos']);

interface MetaCard {
  readonly robots: string;
  readonly description: string;
  readonly ogTitle: string;
  readonly ogDescription: string;
  readonly twitterTitle: string;
  readonly twitterDescription: string;
  readonly path: string;
}

const SITE_DESCRIPTION =
  'A história de John & Laila em três fases, mural de recados e lojinha de presentes simbólicos. Pega a Mochila e vem!';

const SITE_META: MetaCard = {
  robots: 'noindex, nofollow',
  description: SITE_DESCRIPTION,
  ogTitle: 'John & Laila • 29 de Maio de 2027',
  ogDescription: SITE_DESCRIPTION,
  twitterTitle: 'John & Laila • 29 de Maio de 2027',
  twitterDescription:
    'A história de John & Laila em três fases, mural de recados e lojinha de presentes simbólicos.',
  path: '/',
};

const QUADRO_DESCRIPTION =
  'Deixe um presente de casamento para John & Laila e ganhe um lugar, com nome gigante, no quadro da casa dos dois.';

const QUADRO_META: MetaCard = {
  robots: 'index, follow',
  description: QUADRO_DESCRIPTION,
  ogTitle: 'Quadro dos Apoiadores | John & Laila',
  ogDescription: QUADRO_DESCRIPTION,
  twitterTitle: 'Quadro dos Apoiadores | John & Laila',
  twitterDescription: QUADRO_DESCRIPTION,
  path: '/quadro',
};

function pathOf(url: string): string {
  return url.replace(/[?#].*$/, '').replace(/\/+$/, '') || '/';
}

function placeOf(path: string): Place {
  return PLACES.get(path) ?? (/^\/quadro\/pedido\/[^/]+$/.test(path) ? 'quadro' : 'page');
}

@Component({
  selector: 'app-root',
  imports: [Footer, Pills, RouterOutlet, SnackbarRegion, SoundControl],
  template: `
    <a
      class="skip"
      href="#conteudo"
      [hidden]="stage.gateOpen()"
      [attr.inert]="stage.gateOpen() ? '' : null"
      (click)="skipToContent($event)"
      >Pular para o conteúdo</a
    >
    @let where = place();
    @if (where === 'quadro') {
      <app-sound-control />
    } @else {
      <app-pills
        [place]="where"
        [hidden]="stage.gateOpen()"
        [attr.inert]="stage.gateOpen() ? '' : null"
      />
    }
    <main #main id="conteudo" tabindex="-1">
      <router-outlet />
    </main>
    <app-footer
      [lean]="where === 'quadro'"
      [hidden]="stage.gateOpen()"
      [attr.inert]="stage.gateOpen() ? '' : null"
    />
    <pm-snackbar-region [hidden]="stage.gateOpen()" [attr.inert]="stage.gateOpen() ? '' : null" />
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      min-height: 100dvh;
    }
    .skip {
      position: fixed;
      top: 0.5rem;
      left: 0.5rem;
      z-index: var(--z-skip);
      padding: 0.75rem 1.25rem;
      border: 2px solid var(--pm-ink);
      border-radius: var(--shape-button);
      background: var(--md-inverse-surface);
      color: var(--md-inverse-on-surface);
      font-weight: 600;
    }
    .skip:not(:focus) {
      transform: translateY(-200%);
    }
    main {
      flex: 1;
    }
    app-sound-control {
      position: absolute;
      top: calc(0.75rem + env(safe-area-inset-top));
      right: max(0.75rem, env(safe-area-inset-right));
      z-index: var(--z-pills);
    }
  `,
})
export class App {
  protected readonly stage = inject(Stage);
  private readonly location = inject(Location);
  private readonly isBrowser = isPlatformBrowser(inject(PLATFORM_ID));
  /** Lido do endereço, e não do roteador, para o primeiro render bater com o HTML do servidor. */
  protected readonly place = signal(placeOf(pathOf(this.location.path())));
  private readonly main = viewChild.required<ElementRef<HTMLElement>>('main');
  private readonly document = inject(DOCUMENT);
  private readonly mochila = inject(MochilaStore);
  private readonly audio = inject(AudioService);
  private readonly meta = inject(Meta);
  /** Mantém em silêncio as páginas legais e de devolução abertas a partir do quadro. */
  private fromQuadro = false;

  constructor() {
    const preference = inject(AudioPreference);
    const guestSession = inject(GuestSessionStore);
    const injector = inject(Injector);
    inject(MusicDirector);
    this.fromQuadro = this.isBrowser && this.cameFromQuadro();
    this.settle(pathOf(this.location.path()), this.place());
    inject(Router)
      .events.pipe(
        filter((event) => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(({ id, urlAfterRedirects }) => {
        const path = pathOf(urlAfterRedirects);
        const place = placeOf(path);
        this.place.set(place);
        this.settle(path, place);
        // A primeira navegação é o próprio carregamento: ali o foco fica com o navegador.
        if (id > 1) {
          this.openBag(place);
          afterNextRender(
            () => {
              this.rescueFocus();
            },
            { injector },
          );
        }
      });
    // Depois da hidratação, para o HTML pré-renderizado bater com o primeiro render do cliente.
    afterNextRender(() => {
      this.openBag(this.place());
      preference.restore();
      guestSession.restore();
    });
  }

  /** Um `#conteudo` puro sairia da rota atual, por causa do `<base href="/">`. */
  protected skipToContent(event: Event): void {
    event.preventDefault();
    this.main().nativeElement.focus();
  }

  /**
   * O quadro é aberto no salão da festa, por isso nasce mudo, assim como as páginas legais e de
   * devolução abertas a partir dele quando ninguém ligou o som ainda. Só o quadro quer aparecer
   * em buscadores.
   */
  private settle(path: string, place: Place): void {
    const isQuadro = place === 'quadro';
    const isQuietRoute = QUIET_WITHOUT_SOUND.has(path);
    if (isQuadro) {
      this.fromQuadro = true;
    } else if (!isQuietRoute) {
      this.fromQuadro = false;
    }
    this.audio.setQuiet(isQuadro || (this.fromQuadro && isQuietRoute && !this.audio.unlocked()));
    const tags = isQuadro ? QUADRO_META : SITE_META;
    const currentOgUrl = this.meta.getTag('property="og:url"')?.content;
    this.meta.updateTag({ name: 'robots', content: tags.robots });
    this.meta.updateTag({ name: 'description', content: tags.description });
    this.meta.updateTag({ property: 'og:title', content: tags.ogTitle });
    this.meta.updateTag({ property: 'og:description', content: tags.ogDescription });
    this.meta.updateTag({ name: 'twitter:title', content: tags.twitterTitle });
    this.meta.updateTag({ name: 'twitter:description', content: tags.twitterDescription });
    if (currentOgUrl) {
      this.meta.updateTag({ property: 'og:url', content: new URL(tags.path, currentOgUrl).href });
    }
  }

  /** Links do quadro com `target="_blank"` abrem outra aba preservando o `referrer` na mesma origem. */
  private cameFromQuadro(): boolean {
    const { referrer } = this.document;
    const origin = this.document.defaultView?.location.origin;
    if (!referrer || !origin) {
      return false;
    }
    try {
      const url = new URL(referrer);
      if (url.origin !== origin) {
        return false;
      }
      const path = pathOf(url.pathname);
      return path === '/quadro' || path.startsWith('/quadro/');
    } catch {
      return false;
    }
  }

  /** O quadro não lê a Mochila: ela só sai do armazenamento no resto do site. */
  private openBag(place: Place): void {
    if (place !== 'quadro') {
      this.mochila.restore();
    }
  }

  /** O link clicado some com a página anterior: sem isto o teclado recomeçaria do topo do site. */
  private rescueFocus(): void {
    const { activeElement, body } = this.document;
    if (activeElement === null || activeElement === body) {
      this.main().nativeElement.focus({ preventScroll: true });
    }
  }
}
