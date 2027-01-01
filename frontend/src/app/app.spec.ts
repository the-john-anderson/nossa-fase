import { ViewportScroller } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MOCK_PLATFORM_LOCATION_CONFIG } from '@angular/common/testing';
import { TestBed } from '@angular/core/testing';
import {
  NavigationEnd,
  provideRouter,
  Router,
  RouteReuseStrategy,
  withComponentInputBinding,
} from '@angular/router';
import { filter, firstValueFrom } from 'rxjs';

import { App } from './app';
import { HomeReuse, routes } from './app.routes';
import { AUDIO_ENGINE_LOADER, RAW_AUDIO_CONTEXT_FACTORY } from './core/audio/audio-engine';
import { MUSIC_MUTED_KEY, MUTED_KEY } from './core/audio/audio-preference';
import { provideAudio } from './core/audio/provide-audio';
import { cents } from './core/money/money';
import { SectionScroller } from './core/stage/section-scroller';
import { Stage } from './core/stage/stage';
import { MOCHILA_STORAGE_KEY, MochilaStore } from './core/state/mochila.store';
import { FakeToneHarness } from './testing/fake-tone-engine';
import {
  catalogJson,
  muralEntryJson,
  ORDER_ID,
  orderJson,
  problemJson,
  quadroOrderJson,
} from './testing/fixtures';

/** O que fica por baixo da tela PRESS START, fora do conteúdo da página. */
const SHELL = ['a.skip', 'app-pills', 'app-footer', 'pm-snackbar-region'];

describe('App', () => {
  let http: HttpTestingController;

  async function open(url: string): Promise<HTMLElement> {
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(App);
    await TestBed.inject(Router).navigateByUrl(url);
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
    return fixture.nativeElement as HTMLElement;
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
  }

  function byText(root: HTMLElement, text: string): HTMLElement {
    const found = Array.from(root.querySelectorAll<HTMLElement>('button, a')).find((element) =>
      element.textContent.includes(text),
    );
    if (!found) {
      throw new Error(`Não achei "${text}"`);
    }
    return found;
  }

  async function start(root: HTMLElement): Promise<void> {
    byText(root, 'Clique aqui para começar').click();
    await settle();
  }

  function covered(root: HTMLElement): boolean[] {
    return SHELL.map((selector) => {
      const element = root.querySelector(selector);
      return element?.hasAttribute('hidden') === true && element.hasAttribute('inert');
    });
  }

  beforeEach(() => {
    // O jsdom não implementa <dialog> modal nem window.scrollTo.
    HTMLDialogElement.prototype.showModal = function (): void {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function (): void {
      this.open = false;
      this.dispatchEvent(new Event('close'));
    };
    vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    sessionStorage.clear();
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter(routes, withComponentInputBinding()),
        { provide: RouteReuseStrategy, useExisting: HomeReuse },
        { provide: ViewportScroller, useExisting: SectionScroller },
        provideAudio(),
      ],
    });
  });

  afterEach(() => {
    document.body.replaceChildren();
    // A casca escreve a de robôs, e o quadro, a descrição e a prévia de link.
    document.head.querySelectorAll('meta[name], meta[property]').forEach((tag) => {
      tag.remove();
    });
    vi.restoreAllMocks();
  });

  it.each(['/', '/lojinha', '/mural'])(
    'em %s abre com Press Start, com todo o resto escondido e inerte',
    async (url) => {
      const root = await open(url);
      expect(root.querySelector('[data-testid="press-start"]')).not.toBeNull();
      expect(root.querySelector('[data-scroll-lock]')).not.toBeNull();
      expect(root.querySelector('[inert] app-shop')).not.toBeNull();
      expect(covered(root)).toEqual([true, true, true, true]);
      await start(root);
      expect(root.querySelector('[data-testid="press-start"]')).toBeNull();
      expect(root.querySelector('[data-scroll-lock]')).toBeNull();
      expect(root.querySelector('[inert]')).toBeNull();
      expect(covered(root)).toEqual([false, false, false, false]);
    },
  );

  it('segue a ordem História, Mural, Lojinha e rodapé', async () => {
    const root = await open('/');
    const parts = root.querySelectorAll('#historia, #mural, #lojinha, app-footer');
    expect(Array.from(parts, ({ id, localName }) => id || localName)).toEqual([
      'historia',
      'mural',
      'lojinha',
      'app-footer',
    ]);
  });

  it('em /lojinha vai para a seção depois do Start e conta o presente na pílula', async () => {
    const root = await open('/lojinha');
    document.body.append(root);
    await start(root);
    expect(document.activeElement?.id).toBe('shop-title');
    expect(TestBed.inject(Stage).section()).toBe('lojinha');
    http.expectOne('/api/catalog').flush(catalogJson);
    http
      .expectOne('/api/mural')
      .flush({ hall_of_fame: [], entries: [muralEntryJson], next_before: null });
    await settle();
    expect(root.textContent).toContain('Sofá da Soneca Lendária');
    expect(root.textContent).toContain('Tia do Pavê');
    byText(root, 'Quero dar').click();
    await settle();
    byText(root, 'Pôr na Mochila').click();
    await settle();
    expect(root.querySelector('[data-testid="bag-pill"] .sr-only')?.textContent).toBe(
      'Mochila, 1 presente',
    );
    expect(TestBed.inject(MochilaStore).total()).toBe(112_000);
  });

  it('troca de seção sem recriar a página nem buscar o mural de novo', async () => {
    const root = await open('/mural');
    await start(root);
    http.expectOne('/api/mural').flush({ hall_of_fame: [], entries: [], next_before: null });
    const home = root.querySelector('app-home');
    byText(root, 'Lojinha').click();
    await settle();
    expect(TestBed.inject(Router).url).toBe('/#lojinha');
    expect(document.title).toContain('John & Laila');
    expect(root.querySelector('app-home')).toBe(home);
    http.expectNone('/api/mural');
  });

  it('mostra o erro da lojinha e do mural', async () => {
    const root = await open('/lojinha');
    const failure = { status: 500, statusText: 'Erro' };
    http.expectOne('/api/catalog').flush(problemJson('internal', 500), failure);
    http.expectOne('/api/mural').flush(problemJson('internal', 500), failure);
    await settle();
    expect(root.querySelectorAll('app-home [role="alert"]')).toHaveLength(2);
  });

  it('mostra a Mochila e deixa tirar itens', async () => {
    TestBed.inject(MochilaStore).put('kit-ifood', cents(1400));
    const root = await open('/mochila');
    http.expectOne('/api/catalog').flush(catalogJson);
    await settle();
    expect(root.textContent).toContain('R$\u00a014,00');
    expect(root.querySelector('[data-testid="site-footer"]')).not.toBeNull();
    byText(root, 'Tirar da Mochila').click();
    await settle();
    expect(root.textContent).toContain('Só tem vento');
  });

  it('acompanha o pedido e o painel', async () => {
    const root = await open(`/pedido/${ORDER_ID}`);
    http.expectOne(`/api/orders/${ORDER_ID}`).flush({ ...orderJson, status: 'paid' });
    await settle();
    expect(root.textContent).toContain('Level Up');

    await TestBed.inject(Router).navigateByUrl('/admin');
    http
      .expectOne('/api/admin/auth/me')
      .flush(problemJson('unauthorized', 401), { status: 401, statusText: 'Unauthorized' });
    await settle();
    expect(root.textContent).toContain('Entrar no painel');
  });

  it('tem página para rota desconhecida e pulo para o conteúdo', async () => {
    const root = await open('/mato-alto');
    expect(root.textContent).toContain('Esta rota não está no mapa');
    expect(root.querySelector('[data-testid="site-footer"]')).not.toBeNull();
    document.body.append(root);
    byText(root, 'Pular para o conteúdo').click();
    expect(document.activeElement?.id).toBe('conteudo');
  });

  it('não perde o foco quando a pílula clicada some com a troca de página', async () => {
    const root = await open('/');
    document.body.append(root);
    await start(root);
    const bag = byText(root, 'Mochila');
    bag.focus();
    bag.click();
    await vi.waitFor(async () => {
      await settle();
      expect(TestBed.inject(Router).url).toBe('/mochila');
      expect(bag.isConnected).toBe(false);
    });
    expect(document.activeElement?.id).toBe('conteudo');
  });

  it.each([
    ['/termos', 'page'],
    ['/mochila', 'bag'],
    ['/mural?de=convite', 'home'],
  ])('desenha as pílulas de %s já no primeiro render, sem piscar', (url, place) => {
    TestBed.overrideProvider(MOCK_PLATFORM_LOCATION_CONFIG, {
      useValue: { startUrl: `http://localhost${url}` },
    });
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const pills = (fixture.nativeElement as HTMLElement).querySelector('app-pills');
    expect(pills?.getAttribute('data-place')).toBe(place);
  });

  describe('área do quadro', () => {
    const ORDER_PAGE = `/quadro/pedido/${ORDER_ID}`;
    const LEGAL_LINKS = ['Política de Privacidade', 'Termos de Uso'];

    function startAt(url: string): void {
      TestBed.overrideProvider(MOCK_PLATFORM_LOCATION_CONFIG, {
        useValue: { startUrl: `http://localhost${url}` },
      });
    }

    /** Cada página é baixada na hora: espera acabar a navegação que `go` começa. */
    async function travel(go: () => void): Promise<void> {
      const arrival = TestBed.inject(Router).events.pipe(
        filter((event) => event instanceof NavigationEnd),
      );
      const arrived = firstValueFrom(arrival);
      go();
      await arrived;
      await settle();
    }

    /** QR Code ou endereço digitado: como no navegador, a casca desenha antes de a rota chegar. */
    async function arrive(url: string): Promise<HTMLElement> {
      startAt(url);
      http = TestBed.inject(HttpTestingController);
      const fixture = TestBed.createComponent(App);
      fixture.detectChanges();
      await travel(() => {
        TestBed.inject(Router).initialNavigation();
      });
      for (const request of http.match(`/api/orders/${ORDER_ID}`)) {
        request.flush({ ...quadroOrderJson, status: 'paid', paid_at: '2027-05-29T23:00:00Z' });
      }
      await settle();
      return fixture.nativeElement as HTMLElement;
    }

    async function goHome(root: HTMLElement): Promise<void> {
      await travel(() => {
        byText(root, 'Não conhece nossa história?').click();
      });
    }

    function names(root: HTMLElement, selector: string): string[] {
      return Array.from(root.querySelectorAll(selector), ({ textContent }) =>
        textContent.replace(/\s+/g, ' ').trim(),
      );
    }

    function robots(): string[] {
      const tags = document.head.querySelectorAll<HTMLMetaElement>('meta[name="robots"]');
      return Array.from(tags, ({ content }) => content);
    }

    const isMuted = (root: HTMLElement): boolean =>
      byText(root, 'Mudo').getAttribute('aria-pressed') === 'true';

    beforeEach(() => {
      // A etiqueta de src/index.html, que o site troca em vez de repetir.
      const tag = document.createElement('meta');
      tag.name = 'robots';
      tag.content = 'noindex, nofollow';
      document.head.append(tag);
    });

    it.each(['/quadro', ORDER_PAGE])(
      '%s fica sem pílulas e sem Mochila, com o som e o rodapé enxuto; na inicial tudo volta',
      async (url) => {
        const root = await arrive(url);
        expect(root.querySelector('app-pills')).toBeNull();
        expect(root.querySelector('a[href="/mochila"]')).toBeNull();
        expect(names(root, 'app-footer a')).toEqual(LEGAL_LINKS);
        // Quem usa teclado passa pelo link de pular e pelo som, e já cai na página.
        const [skip, mute, music, first] = root.querySelectorAll('a, button, input');
        expect([skip, mute, music].map((stop) => stop?.textContent)).toEqual([
          'Pular para o conteúdo',
          'Mudo',
          'Música',
        ]);
        expect(first?.closest('main')).not.toBeNull();

        await goHome(root);
        await start(root);
        expect(covered(root)).toEqual([false, false, false, false]);
        expect(root.querySelector('app-pills')?.getAttribute('data-place')).toBe('home');
        expect(root.querySelector('app-pills a[href="/mochila"]')).not.toBeNull();
        expect(root.querySelectorAll('[aria-label="Som"]')).toHaveLength(1);
        expect(names(root, 'app-footer a')).toEqual([
          'Quadro dos Apoiadores',
          'Confirmar presença',
          ...LEGAL_LINKS,
          'Eu amo código aberto: veja o deste site no GitHub',
        ]);
      },
    );

    it.each(['/quadro?mesa=7', '/quadro/', `${ORDER_PAGE}?de=email#topo`])(
      'desenha %s à parte, no mudo e aberto aos buscadores já no primeiro render',
      (url) => {
        startAt(url);
        const fixture = TestBed.createComponent(App);
        fixture.detectChanges();
        const root = fixture.nativeElement as HTMLElement;
        expect(root.querySelector('app-pills')).toBeNull();
        expect(names(root, 'app-footer a')).toEqual(LEGAL_LINKS);
        expect(isMuted(root)).toBe(true);
        expect(robots()).toEqual(['index, follow']);
      },
    );

    it.each(['/quadro/pedido/', `${ORDER_PAGE}/extra`])(
      '%s não é página do quadro: fica com as pílulas e escondido dos buscadores',
      async (url) => {
        startAt(url);
        const fixture = TestBed.createComponent(App);
        fixture.detectChanges();
        const root = fixture.nativeElement as HTMLElement;
        expect(root.querySelector('app-pills')?.getAttribute('data-place')).toBe('page');
        expect(robots()).toEqual(['noindex, nofollow']);

        await travel(() => {
          TestBed.inject(Router).initialNavigation();
        });
        expect(root.querySelector('app-pills')?.getAttribute('data-place')).toBe('page');
        expect(robots()).toEqual(['noindex, nofollow']);
      },
    );

    it('só o quadro aparece em buscadores, e a etiqueta volta ao que era fora dele', async () => {
      await open('/termos');
      const seen = [['/termos', ...robots()]];
      for (const url of [
        '/quadro?mesa=7',
        '/quadro/',
        ORDER_PAGE,
        '/mochila',
        '/quadro#pagamento',
        // Sem o código do pedido ou com caminho a mais é uma página que não existe.
        '/quadro/pedido',
        '/quadro/pedido/',
        `${ORDER_PAGE}/extra`,
      ]) {
        await TestBed.inject(Router).navigateByUrl(url);
        seen.push([url, ...robots()]);
      }
      expect(seen).toEqual([
        ['/termos', 'noindex, nofollow'],
        ['/quadro?mesa=7', 'index, follow'],
        ['/quadro/', 'index, follow'],
        [ORDER_PAGE, 'index, follow'],
        ['/mochila', 'noindex, nofollow'],
        ['/quadro#pagamento', 'index, follow'],
        ['/quadro/pedido', 'noindex, nofollow'],
        ['/quadro/pedido/', 'noindex, nofollow'],
        [`${ORDER_PAGE}/extra`, 'noindex, nofollow'],
      ]);
    });

    it('restaura a descrição e as metatags de prévia ao sair do quadro (vindo de / ou direto)', async () => {
      const SITE_DESC =
        'A história de John & Laila em três fases, mural de recados e lojinha de presentes simbólicos. Pega a Mochila e vem!';
      const SITE_TAGS = {
        description: SITE_DESC,
        ogTitle: 'John & Laila • 29 de Maio de 2027',
        ogDescription: SITE_DESC,
        ogUrl: 'https://nossafase.test/',
        twitterTitle: 'John & Laila • 29 de Maio de 2027',
        twitterDescription:
          'A história de John & Laila em três fases, mural de recados e lojinha de presentes simbólicos.',
      };
      const QUADRO_DESC =
        'Deixe um presente de casamento para John & Laila e ganhe um lugar, com nome gigante, no quadro da casa dos dois.';
      const QUADRO_TAGS = {
        description: QUADRO_DESC,
        ogTitle: 'Quadro dos Apoiadores | John & Laila',
        ogDescription: QUADRO_DESC,
        ogUrl: 'https://nossafase.test/quadro',
        twitterTitle: 'Quadro dos Apoiadores | John & Laila',
        twitterDescription: QUADRO_DESC,
      };
      const readTags = () => ({
        description: document.head.querySelector<HTMLMetaElement>('meta[name="description"]')
          ?.content,
        ogTitle: document.head.querySelector<HTMLMetaElement>('meta[property="og:title"]')?.content,
        ogDescription: document.head.querySelector<HTMLMetaElement>(
          'meta[property="og:description"]',
        )?.content,
        ogUrl: document.head.querySelector<HTMLMetaElement>('meta[property="og:url"]')?.content,
        twitterTitle: document.head.querySelector<HTMLMetaElement>('meta[name="twitter:title"]')
          ?.content,
        twitterDescription: document.head.querySelector<HTMLMetaElement>(
          'meta[name="twitter:description"]',
        )?.content,
      });
      const seedOgUrl = (href: string): void => {
        const ogUrl = document.createElement('meta');
        ogUrl.setAttribute('property', 'og:url');
        ogUrl.content = href;
        document.head.append(ogUrl);
      };

      seedOgUrl('https://nossafase.test/');
      const root = await open('/');
      expect(readTags()).toEqual(SITE_TAGS);

      await TestBed.inject(Router).navigateByUrl('/quadro');
      await settle();
      expect(readTags()).toEqual(QUADRO_TAGS);

      await goHome(root);
      expect(readTags()).toEqual(SITE_TAGS);

      // Entrada direta em /quadro (como no HTML pré-renderizado) e saída para /.
      TestBed.resetTestingModule();
      document.head.querySelectorAll('meta[name], meta[property]').forEach((tag) => {
        tag.remove();
      });
      seedOgUrl('https://nossafase.test/quadro');
      TestBed.configureTestingModule({
        providers: [
          provideHttpClient(),
          provideHttpClientTesting(),
          provideRouter(routes, withComponentInputBinding()),
          { provide: RouteReuseStrategy, useExisting: HomeReuse },
          { provide: ViewportScroller, useExisting: SectionScroller },
          provideAudio(),
        ],
      });
      const directRoot = await arrive('/quadro');
      expect(readTags()).toEqual(QUADRO_TAGS);

      await goHome(directRoot);
      expect(readTags()).toEqual(SITE_TAGS);
    });

    it.each(['/quadro', ORDER_PAGE])(
      '%s não encosta na Mochila salva, que aparece quando o convidado vai para a inicial',
      async (url) => {
        // O espaço a mais denuncia quem ler e gravar de novo.
        const saved = '{"version":"1", "lines":[{"item_id":"sofa-soneca","amount_cents":5000}]}';
        localStorage.setItem(MOCHILA_STORAGE_KEY, saved);
        const uses = (['getItem', 'setItem', 'removeItem'] as const).map((method) =>
          vi.spyOn(Storage.prototype, method),
        );
        const touchedBag = (): boolean =>
          uses.some(({ mock }) => mock.calls.some(([key]) => key === MOCHILA_STORAGE_KEY));

        const root = await arrive(url);
        expect(touchedBag()).toBe(false);

        await goHome(root);
        expect(root.querySelector('[data-testid="bag-pill"] .sr-only')?.textContent).toBe(
          'Mochila, 1 presente',
        );
        expect(touchedBag()).toBe(true);
        expect(localStorage.getItem(MOCHILA_STORAGE_KEY)).toBe(saved);
      },
    );

    it('o link do rodapé leva ao quadro sem perder o foco, e o de pular continua valendo', async () => {
      const root = await open('/termos');
      const link = byText(root, 'Quadro dos Apoiadores');
      link.focus();
      await travel(() => {
        link.click();
      });
      expect(TestBed.inject(Router).url).toBe('/quadro');
      expect(link.isConnected).toBe(false);
      expect(document.activeElement?.id).toBe('conteudo');

      byText(root, 'Mudo').focus();
      byText(root, 'Pular para o conteúdo').click();
      expect(document.activeElement?.id).toBe('conteudo');
      expect(TestBed.inject(Router).url).toBe('/quadro');
    });

    it('quem abre o quadro pelo QR Code começa do topo, sem o foco pular para o conteúdo', async () => {
      await arrive('/quadro');
      expect(document.activeElement).toBe(document.body);
    });

    describe('som', () => {
      let harness: FakeToneHarness;

      const savedChoices = (): (string | null)[] =>
        [MUTED_KEY, MUSIC_MUTED_KEY].map((key) => localStorage.getItem(key));

      /** O motor monta depois de a tela responder ao toque. */
      async function engineReady(): Promise<void> {
        await vi.waitFor(() => {
          expect(harness.engines).toHaveLength(1);
        });
      }

      beforeEach(() => {
        harness = new FakeToneHarness();
        TestBed.configureTestingModule({
          providers: [
            { provide: AUDIO_ENGINE_LOADER, useValue: harness.loadModule },
            { provide: RAW_AUDIO_CONTEXT_FACTORY, useValue: harness.createRawContext },
          ],
        });
      });

      it('nasce mudo, liga pela pílula em toda a área do quadro e não vira a escolha do site', async () => {
        const root = await arrive('/quadro');
        document.dispatchEvent(new Event('touchend'));
        await settle();
        expect(isMuted(root)).toBe(true);
        expect(harness.contexts).toHaveLength(0);

        byText(root, 'Mudo').click();
        await engineReady();
        await settle();
        expect(isMuted(root)).toBe(false);
        expect(harness.lastEngine().startedScenes).toEqual(['checkout']);

        await TestBed.inject(Router).navigateByUrl(ORDER_PAGE);
        await settle();
        expect([isMuted(root), harness.lastEngine().muted]).toEqual([false, false]);
        expect(savedChoices()).toEqual([null, null]);
      });

      it('quem ouvia o site passa pelo quadro em silêncio e volta com som', async () => {
        const root = await open('/');
        await start(root);
        await engineReady();
        const engine = harness.lastEngine();
        expect(engine.muted).toBe(false);

        await travel(() => {
          byText(root, 'Quadro dos Apoiadores').click();
        });
        expect([isMuted(root), engine.muted]).toEqual([true, true]);

        await goHome(root);
        expect([isMuted(root), engine.muted]).toEqual([false, false]);
        expect(savedChoices()).toEqual([null, null]);
      });

      it('quem deixou o site mudo continua mudo, mesmo depois de ligar o som no quadro', async () => {
        localStorage.setItem(MUTED_KEY, '1');
        const root = await arrive('/quadro');
        byText(root, 'Mudo').click();
        await engineReady();
        expect(harness.lastEngine().muted).toBe(false);

        await goHome(root);
        expect([isMuted(root), harness.lastEngine().muted]).toEqual([true, true]);
        expect(savedChoices()).toEqual(['1', null]);
      });

      it.each(['/privacidade', '/termos', '/devolucao'])(
        'sair do quadro para %s sem ter ligado o som continua mudo no primeiro toque',
        async (legalUrl) => {
          const root = await arrive('/quadro');
          await TestBed.inject(Router).navigateByUrl(legalUrl);
          await settle();

          document.dispatchEvent(new Event('touchend'));
          await settle();
          expect(isMuted(root)).toBe(true);
          expect(harness.contexts).toHaveLength(0);
        },
      );

      it.each([
        ['/privacidade', '/quadro'],
        ['/termos', '/quadro'],
        ['/devolucao', ORDER_PAGE],
      ])(
        'abrir %s em nova aba vinda de %s (referrer na mesma origem) mantém o silêncio',
        async (legalUrl, referrerPath) => {
          vi.spyOn(document, 'referrer', 'get').mockReturnValue(
            new URL(referrerPath, document.location.href).href,
          );
          const root = await arrive(legalUrl);
          document.dispatchEvent(new Event('touchend'));
          await settle();
          expect(isMuted(root)).toBe(true);
          expect(harness.contexts).toHaveLength(0);
        },
      );

      it('abrir /privacidade direto (sem vir do quadro) não nasce mudo e liga o som no primeiro toque', async () => {
        const root = await arrive('/privacidade');
        expect(isMuted(root)).toBe(false);

        document.dispatchEvent(new Event('touchend'));
        await engineReady();
        await settle();
        expect([isMuted(root), harness.lastEngine().muted]).toEqual([false, false]);
      });

      it('referrer de outra origem não silencia /privacidade', async () => {
        vi.spyOn(document, 'referrer', 'get').mockReturnValue('https://outro.example/quadro');
        const root = await arrive('/privacidade');
        expect(isMuted(root)).toBe(false);

        document.dispatchEvent(new Event('touchend'));
        await engineReady();
        await settle();
        expect([isMuted(root), harness.lastEngine().muted]).toEqual([false, false]);
      });

      it.each(['/privacidade', '/termos', '/devolucao'])(
        'quem já destravou o som na inicial continua ouvindo em %s',
        async (legalUrl) => {
          const root = await open('/');
          await start(root);
          await engineReady();
          const engine = harness.lastEngine();
          expect(engine.muted).toBe(false);

          await TestBed.inject(Router).navigateByUrl(legalUrl);
          await settle();
          expect([isMuted(root), engine.muted]).toEqual([false, false]);
        },
      );
    });
  });
});
