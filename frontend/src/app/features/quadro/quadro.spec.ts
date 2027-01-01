import { Location, ViewportScroller } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MOCK_PLATFORM_LOCATION_CONFIG } from '@angular/common/testing';
import {
  APP_ID,
  ApplicationRef,
  type ComponentRef,
  createComponent,
  EnvironmentInjector,
} from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideClientHydration, withNoIncrementalHydration } from '@angular/platform-browser';
import {
  NavigationEnd,
  provideRouter,
  Router,
  RouteReuseStrategy,
  withComponentInputBinding,
  withInMemoryScrolling,
  withRouterConfig,
} from '@angular/router';
import { filter, firstValueFrom } from 'rxjs';

import { App } from '../../app';
import { HomeReuse, routes } from '../../app.routes';
import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { SectionScroller } from '../../core/stage/section-scroller';
import { MOCHILA_STORAGE_KEY } from '../../core/state/mochila.store';
import { restoreRealTimers } from '../../testing/fake-timers';
import { catalogJson, ORDER_ID, problemJson, quadroOrderJson } from '../../testing/fixtures';
import { BELOW_DELAY_MS, Quadro } from './quadro';
import { FRAME_NAME_MAX, NAME_INVITE } from './quadro-name';
import { QUADRO_ORDER_KEY, QuadroSessionStore } from './quadro-session.store';
import { QUADRO_TIERS, type QuadroTierId } from './quadro-tiers';

const ORDER_URL = `/api/orders/${ORDER_ID}`;
const INVITATION =
  'Dê um presente a partir de R$\u00a05,00 e o seu nome vai, gigante, para a parede da nossa casa.';
const TOO_LOW = 'O valor mínimo é R$\u00a05,00.';
const NOT_AN_AMOUNT = 'Digite um valor em reais, como 50 ou 1.234,56.';

const reactionOf = (id: QuadroTierId): string => {
  const tier = QUADRO_TIERS.find((candidate) => candidate.id === id);
  if (!tier) {
    throw new Error(`Não achei a faixa ${id}`);
  }
  return tier.reaction;
};

describe('Quadro, passo 1', () => {
  let http: HttpTestingController;
  let app: ComponentRef<App>;
  let root: HTMLElement;

  function queryAs<T extends HTMLElement>(selector: string, type: new () => T): T {
    const element = root.querySelector(selector);
    if (!(element instanceof type)) {
      throw new Error(`Não achei ${selector}`);
    }
    return element;
  }
  const query = (selector: string): HTMLElement => queryAs(selector, HTMLElement);
  const has = (selector: string): boolean => root.querySelector(selector) !== null;
  const text = (selector: string): string =>
    query(selector)
      .textContent.replace(/[^\S\u00a0]+/g, ' ')
      .trim();

  const field = (testId: string): HTMLInputElement =>
    queryAs(`[data-testid="${testId}"] input`, HTMLInputElement);
  const button = (): HTMLButtonElement => queryAs('[data-testid="continue"]', HTMLButtonElement);
  const errorText = (): string | null =>
    root.querySelector('[data-testid="quadro-amount"] .error')?.textContent.trim() ?? null;
  const reaction = (): string => text('[data-testid="reaction"]');
  const tierShown = (): string | null =>
    query('[data-testid="quadro-preview"]').getAttribute('data-tier');
  const nameShown = (): string =>
    Array.from(root.querySelectorAll('.giant .line'), (line) => line.textContent).join(' ');
  const url = (): string => TestBed.inject(Location).path(true);
  /** O valor e o nome, como o pagamento os repete para conferir. */
  const resume = (): string[] =>
    Array.from(root.querySelectorAll('[data-testid="quadro-resume"] dd'), (entry) =>
      entry.textContent.trim(),
    );
  /** O pagamento continua na página, escondido, depois de aberto uma vez. */
  const paymentOpen = (): boolean =>
    root.querySelector('app-quadro-payment:not([hidden]) [data-testid="payment-section"]') !== null;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
  }

  /** Um gesto que leva a outro endereço: espera a navegação acabar, sem contar com o relógio. */
  async function travel(gesture: () => void): Promise<void> {
    const arrived = firstValueFrom(
      TestBed.inject(Router).events.pipe(filter((event) => event instanceof NavigationEnd)),
    );
    gesture();
    await arrived;
    await settle();
  }

  /**
   * Abre o site inteiro no endereço, como o navegador: é o `bootstrap` que liga a navegação inicial,
   * a rolagem e o foco. Depois responde o catálogo, ou cai com `null`.
   */
  async function open(start = '/quadro', catalog: object | null = catalogJson): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter(
          routes,
          withComponentInputBinding(),
          withInMemoryScrolling({
            anchorScrolling: 'enabled',
            scrollPositionRestoration: 'enabled',
          }),
          withRouterConfig({ onSameUrlNavigation: 'reload' }),
        ),
        { provide: RouteReuseStrategy, useExisting: HomeReuse },
        { provide: ViewportScroller, useExisting: SectionScroller },
        { provide: AudioService, useExisting: SilentAudio },
        {
          provide: MOCK_PLATFORM_LOCATION_CONFIG,
          useValue: { startUrl: `http://localhost${start}` },
        },
      ],
    });
    const audio = TestBed.inject(AudioService);
    vi.spyOn(audio, 'play');
    vi.spyOn(audio, 'playCoin');
    http = TestBed.inject(HttpTestingController);
    root = document.createElement('app-root');
    document.body.append(root);
    await travel(() => {
      app = TestBed.inject(ApplicationRef).bootstrap(App, root);
    });
    const request = http.expectOne('/api/catalog');
    if (catalog) {
      request.flush(catalog);
    } else {
      request.error(new ProgressEvent('error'));
    }
    await settle();
  }

  function type(testId: string, typed: string): void {
    const input = field(testId);
    input.value = typed;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    TestBed.tick();
  }

  function leave(testId: string): void {
    field(testId).dispatchEvent(new Event('blur'));
    TestBed.tick();
  }

  /** Digita e sai do campo do valor. */
  function giveAmount(typed: string): void {
    type('quadro-amount', typed);
    leave('quadro-amount');
  }

  const goToPayment = (): Promise<void> =>
    travel(() => {
      button().click();
    });

  /** Troca o relógio com a página já aberta: a navegação precisa do de verdade. */
  function freezeClock(): void {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  }

  function pass(ms: number): void {
    vi.advanceTimersByTime(ms);
    TestBed.tick();
  }

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    // O jsdom não implementa window.scrollTo.
    vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
  });

  afterEach(() => {
    restoreRealTimers();
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  describe('ao abrir', () => {
    it('os campos vêm em branco, o quadro convida e o botão espera um valor', async () => {
      await open();
      expect(field('quadro-amount').value).toBe('');
      expect(field('quadro-name').value).toBe('');
      expect(reaction()).toBe(INVITATION);
      expect(tierShown()).toBeNull();
      expect(nameShown()).toBe(NAME_INVITE);
      expect(errorText()).toBeNull();
      expect(button().disabled).toBe(true);
      expect(text('#quadro-minimo')).toBe(
        'Para continuar, informe um valor a partir de R$\u00a05,00.',
      );
      expect(button().getAttribute('aria-describedby')).toBe('quadro-minimo');
      expect(has('app-quadro-payment')).toBe(false);
      expect(has('[data-testid="pending-notice"], [data-testid="paid-notice"]')).toBe(false);
      expect(has('app-pills')).toBe(false);
      expect(has('app-sound-control')).toBe(true);
      expect(url()).toBe('/quadro');
    });

    it('nasce muda: ninguém quer moedinha tocando no meio da festa', async () => {
      await open();
      expect(TestBed.inject(AudioService).muted()).toBe(true);
    });

    it('leva à história para quem chegou pelo QR Code da mesa', async () => {
      await open();
      const link = queryAs('app-story-invite a', HTMLAnchorElement);
      expect(link.textContent).toContain('Não conhece nossa história?');
      expect(link.getAttribute('href')).toBe('/');
    });
  });

  describe('metatags', () => {
    const content = (selector: string): string | null | undefined =>
      document.head.querySelector(`meta[${selector}]`)?.getAttribute('content');

    beforeEach(() => {
      // As dos testes anteriores ficam no documento.
      for (const meta of Array.from(document.head.querySelectorAll('meta'))) {
        meta.remove();
      }
    });

    it('descrevem o quadro nos buscadores e nas prévias de link, no endereço dele', async () => {
      const home = document.createElement('meta');
      home.setAttribute('property', 'og:url');
      home.content = 'https://nossafase.example/';
      document.head.append(home);
      await open();
      const description =
        'Deixe um presente de casamento para John & Laila e ganhe um lugar, com nome gigante, no quadro da casa dos dois.';
      expect(document.title).toBe('Quadro dos Apoiadores | Nossa Fase');
      expect(content('name="description"')).toBe(description);
      expect(content('property="og:description"')).toBe(description);
      expect(content('name="twitter:description"')).toBe(description);
      expect(content('property="og:title"')).toBe('Quadro dos Apoiadores | John & Laila');
      expect(content('name="twitter:title"')).toBe('Quadro dos Apoiadores | John & Laila');
      expect(content('property="og:url"')).toBe('https://nossafase.example/quadro');
      expect(content('name="robots"')).toBe('index, follow');
    });

    it('sem o endereço do site no HTML, não inventam um', async () => {
      await open();
      expect(content('property="og:url"')).toBeUndefined();
    });
  });

  describe('valor', () => {
    it.each([
      ['50', '50,00'],
      ['50,', '50,00'],
      ['50,5', '50,50'],
      ['12.50', '12,50'],
      ['1.234', '1.234,00'],
      ['1234,56', '1.234,56'],
      ['1.234,56', '1.234,56'],
      ['R$ 75', '75,00'],
      ['  99,90 ', '99,90'],
      ['5', '5,00'],
      ['50.000,00', '50.000,00'],
    ])('aceita %j e o arruma ao sair do campo', async (typed, tidy) => {
      await open();
      type('quadro-amount', typed);
      expect(field('quadro-amount').value).toBe(typed);
      expect(button().disabled).toBe(false);
      leave('quadro-amount');
      expect(field('quadro-amount').value).toBe(tidy);
      expect(errorText()).toBeNull();
      expect(button().disabled).toBe(false);
      expect(text('#quadro-minimo')).toBe('Você confere tudo antes de pagar.');
      expect(field('quadro-amount').getAttribute('aria-invalid')).toBeNull();
    });

    it.each(['abc', '-5', '1,234', ',5', '1.2.3', '0', '0,00', '50 reais'])(
      '%j não é valor: o aviso espera a saída do campo e o texto fica como está',
      async (typed) => {
        await open();
        type('quadro-amount', typed);
        expect(errorText()).toBeNull();
        expect(button().disabled).toBe(true);
        leave('quadro-amount');
        expect(errorText()).toBe(NOT_AN_AMOUNT);
        expect(field('quadro-amount').value).toBe(typed);
        expect(field('quadro-amount').getAttribute('aria-invalid')).toBe('true');
        expect(button().disabled).toBe(true);
        type('quadro-amount', '50');
        expect(errorText()).toBeNull();
        expect(button().disabled).toBe(false);
      },
    );

    it('campo vazio não é erro', async () => {
      await open();
      leave('quadro-amount');
      expect(errorText()).toBeNull();
      type('quadro-amount', '50');
      giveAmount('');
      expect(errorText()).toBeNull();
      expect(reaction()).toBe(INVITATION);
      expect(button().disabled).toBe(true);
    });

    it('a fala e o quadro acompanham a faixa do valor', async () => {
      await open();
      for (const [typed, id] of [
        ['5', 'roots'],
        ['50', 'hearts'],
        ['150', 'party'],
        ['500', 'boss'],
        ['1000', 'legendary'],
        ['20', 'roots'],
      ] as const) {
        type('quadro-amount', typed);
        expect(reaction(), typed).toBe(reactionOf(id));
        expect(tierShown(), typed).toBe(id);
        expect(query('[data-testid="reaction"]').dataset['tier']).toBe(id);
      }
    });

    it('acima do teto do catálogo o aviso é na hora, sem fanfarra, e o centavo exato do teto passa', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      type('quadro-amount', '50000,01');
      expect(errorText()).toBe('Haja amor! O máximo por pedido é R$\u00a050.000,00.');
      expect(text('#quadro-minimo')).toBe(
        'Para continuar, informe um valor até R$\u00a050.000,00.',
      );
      expect(tierShown()).toBeNull();
      expect(audio.playCoin).not.toHaveBeenCalled();
      expect(button().disabled).toBe(true);
      type('quadro-amount', '50000');
      expect(errorText()).toBeNull();
      expect(text('#quadro-minimo')).toBe('Você confere tudo antes de pagar.');
      expect(tierShown()).toBe('legendary');
      expect(audio.playCoin).toHaveBeenCalledOnce();
      expect(button().disabled).toBe(false);
    });

    it('sem catálogo, com a API fora do ar, o mínimo de R$ 5,00 ainda vale', async () => {
      await open('/quadro', null);
      expect(text('#quadro-minimo')).toBe(
        'Para continuar, informe um valor a partir de R$\u00a05,00.',
      );
      giveAmount('4,99');
      expect(errorText()).toBe(TOO_LOW);
      expect(button().disabled).toBe(true);
      giveAmount('5');
      expect(errorText()).toBeNull();
      expect(button().disabled).toBe(false);
      await goToPayment();
      expect(paymentOpen()).toBe(true);
    });

    it('um mínimo maior no catálogo vale para o botão e para os textos', async () => {
      await open('/quadro', {
        ...catalogJson,
        payment: { ...catalogJson.payment, min_charge: '10.00' },
      });
      expect(reaction()).toContain('a partir de R$\u00a010,00');
      giveAmount('9,99');
      expect(errorText()).toBe('O valor mínimo é R$\u00a010,00.');
      expect(button().disabled).toBe(true);
      giveAmount('10');
      expect(errorText()).toBeNull();
      expect(button().disabled).toBe(false);
    });

    it('o cartão diz em quantas parcelas o valor cabe, ou o máximo enquanto não há valor', async () => {
      await open();
      for (const [typed, expected] of [
        ['', 'em até 21x sem juros'],
        ['5', 'à vista'],
        ['9,99', 'à vista'],
        ['10', 'em até 2x sem juros'],
        ['100', 'em até 20x sem juros'],
        ['105', 'em até 21x sem juros'],
        ['1000', 'em até 21x sem juros'],
        ['3', 'em até 21x sem juros'],
        ['60000', 'em até 21x sem juros'],
      ] as const) {
        type('quadro-amount', typed);
        expect(text('.ways li:last-child'), typed).toBe(`Cartão de crédito ${expected}`);
      }
    });

    it('sem catálogo, o cartão não promete parcelas', async () => {
      await open('/quadro', null);
      type('quadro-amount', '100');
      expect(text('.ways li:first-child')).toBe('Pix na hora');
      expect(text('.ways li:last-child')).toBe('Cartão de crédito');
    });
  });

  describe('valor baixo', () => {
    it('a zoeira só entra depois da pausa, com o aviso, a careta e o som', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      freezeClock();
      type('quadro-amount', '3');
      pass(BELOW_DELAY_MS - 1);
      expect(reaction()).toBe(INVITATION);
      expect(tierShown()).toBeNull();
      expect(errorText()).toBeNull();
      expect(audio.play).not.toHaveBeenCalled();
      expect(button().disabled).toBe(true);

      pass(1);
      expect(reaction()).toBe(reactionOf('below'));
      expect(tierShown()).toBe('below');
      expect(errorText()).toBe(TOO_LOW);
      expect(audio.play).toHaveBeenCalledExactlyOnceWith('broke');
      expect(button().disabled).toBe(true);
    });

    it('sair do campo já mostra a zoeira, sem esperar a pausa', async () => {
      await open();
      freezeClock();
      giveAmount('4,99');
      expect(reaction()).toBe(reactionOf('below'));
      expect(errorText()).toBe(TOO_LOW);
      expect(field('quadro-amount').value).toBe('4,99');
      expect(TestBed.inject(AudioService).play).toHaveBeenCalledExactlyOnceWith('broke');
    });

    it('quem digita "100" passa por "1" e nunca vê a zoeira', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      freezeClock();
      const seen: (string | null)[] = [];
      for (const typed of ['1', '10', '100']) {
        type('quadro-amount', typed);
        seen.push(tierShown(), errorText());
        pass(300);
        seen.push(tierShown(), errorText());
      }
      pass(BELOW_DELAY_MS * 10);
      expect(seen).not.toContain('below');
      expect(seen).not.toContain(TOO_LOW);
      expect(tierShown()).toBe('hearts');
      expect(audio.play).not.toHaveBeenCalled();
      expect(audio.playCoin).toHaveBeenCalledTimes(2);
    });

    it('voltando a um valor aceito, a zoeira e o aviso somem na hora', async () => {
      await open();
      freezeClock();
      giveAmount('2');
      expect(tierShown()).toBe('below');
      type('quadro-amount', '25');
      expect(tierShown()).toBe('roots');
      expect(errorText()).toBeNull();
      expect(button().disabled).toBe(false);
      pass(BELOW_DELAY_MS * 2);
      expect(tierShown()).toBe('roots');
    });

    it('não dá para seguir, nem pelo Enter', async () => {
      await open();
      giveAmount('4');
      expect(button().disabled).toBe(true);
      const event = new SubmitEvent('submit', { bubbles: true, cancelable: true });
      query('.gift').dispatchEvent(event);
      await settle();
      expect(event.defaultPrevented).toBe(true);
      expect(paymentOpen()).toBe(false);
      expect(url()).toBe('/quadro');
    });

    it('sair da página no meio da pausa não toca nada depois', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      freezeClock();
      type('quadro-amount', '3');
      app.destroy();
      vi.advanceTimersByTime(BELOW_DELAY_MS * 2);
      expect(audio.play).not.toHaveBeenCalled();
    });
  });

  describe('nome', () => {
    it('é opcional, vai ao vivo para o quadro e tem no máximo 60 letras', async () => {
      await open();
      expect(text('[data-testid="quadro-name"] label')).toBe('Nome(s) para o quadro (opcional)');
      expect(text('[data-testid="quadro-name"] [id$="-dica"]')).toBe(
        'Usado apenas para compor o quadro físico da nossa casa.',
      );
      expect(field('quadro-name').getAttribute('maxlength')).toBe(String(FRAME_NAME_MAX));
      expect(FRAME_NAME_MAX).toBe(60);
      expect(text('[data-testid="quadro-name"] .counter')).toBe('0/60');
      type('quadro-name', 'Tio Carlos');
      expect(nameShown()).toBe('Tio Carlos');
      expect(text('[data-testid="quadro-name"] .counter')).toBe('10/60');
      type('quadro-name', 'Ana 👍');
      expect(text('[data-testid="quadro-name"] .counter')).toBe('5/60');
      type('quadro-name', 'a'.repeat(60));
      expect(text('[data-testid="quadro-name"] .counter')).toBe('60/60');
      type('quadro-name', '');
      expect(nameShown()).toBe(NAME_INVITE);
    });
  });

  describe('som', () => {
    it('cada faixa toca uma moedinha mais aguda, e a última toca a fanfarra', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      for (const typed of ['5', '50', '150', '500', '1000', '1500', '2000']) {
        type('quadro-amount', typed);
      }
      const notes = vi.mocked(audio.playCoin).mock.calls.map(([percent]) => percent);
      expect(notes).toHaveLength(QUADRO_TIERS.length - 1);
      expect(notes).toEqual([...new Set(notes)].sort((a, b) => a - b));
      expect(Math.max(...notes.slice(0, -1))).toBeLessThanOrEqual(100);
      expect(notes.at(-1)).toBeGreaterThan(100);
      expect(audio.play).not.toHaveBeenCalledWith('broke');
    });

    it('apagar o valor não toca nada', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      giveAmount('50');
      vi.mocked(audio.playCoin).mockClear();
      giveAmount('');
      expect(audio.playCoin).not.toHaveBeenCalled();
      expect(audio.play).not.toHaveBeenCalled();
    });
  });

  describe('ir ao pagamento e voltar', () => {
    it('Enter avança mesmo sem sair do campo, e o valor sai arrumado', async () => {
      await open();
      let prevented: boolean | null = null;
      root.addEventListener('submit', (event) => {
        prevented = event.defaultPrevented;
      });
      type('quadro-amount', '100');
      type('quadro-name', '  João   e Maria ');
      await travel(() => {
        queryAs('.gift', HTMLFormElement).requestSubmit();
      });
      expect(prevented).toBe(true);
      expect(paymentOpen()).toBe(true);
      expect(resume()).toEqual(['R$\u00a0100,00', 'João e Maria']);
    });

    it('o pagamento tem endereço próprio, com o foco no título dele', async () => {
      await open('/quadro?origem=mesa');
      giveAmount('100');
      await goToPayment();
      expect(url()).toBe('/quadro?origem=mesa#pagamento');
      expect(has('.choose')).toBe(false);
      expect(has('app-story-invite')).toBe(false);
      expect(query('#pagamento').contains(query('[data-testid="payment-section"]'))).toBe(true);
      expect(document.activeElement?.id).toBe('quadro-payment-title');
      expect(resume()).toEqual(['R$\u00a0100,00', 'Sem nome personalizado']);
    });

    it('o voltar do navegador devolve ao valor, e o avançar ao que já foi digitado', async () => {
      await open('/quadro?origem=mesa');
      giveAmount('100');
      type('quadro-name', 'João e Maria');
      // No celular o botão fica no fim da página: o voltar não deve restaurar essa rolagem.
      vi.spyOn(window, 'scrollY', 'get').mockReturnValue(600);
      await goToPayment();
      vi.spyOn(window, 'scrollY', 'get').mockReturnValue(0);
      type('full-name', 'Maria da Silva');

      const scrollTo = vi.mocked(window.scrollTo);
      scrollTo.mockClear();
      await travel(() => {
        TestBed.inject(Location).back();
      });
      expect(url()).toBe('/quadro?origem=mesa');
      expect(paymentOpen()).toBe(false);
      expect(has('#pagamento')).toBe(false);
      expect(document.activeElement?.id).toBe('quadro-title');
      expect(
        query('#quadro-title').compareDocumentPosition(field('quadro-amount')) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).not.toBe(0);
      expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'instant' });
      expect(scrollTo).not.toHaveBeenCalledWith(expect.objectContaining({ top: 600 }));
      expect(field('quadro-amount').value).toBe('100,00');
      expect(field('quadro-name').value).toBe('João e Maria');
      expect(tierShown()).toBe('hearts');

      await travel(() => {
        TestBed.inject(Location).forward();
      });
      expect(url()).toBe('/quadro?origem=mesa#pagamento');
      expect(paymentOpen()).toBe(true);
      expect(document.activeElement?.id).toBe('quadro-payment-title');
      expect(field('full-name').value).toBe('Maria da Silva');
    });

    it('"Voltar e alterar" muda o presente sem apagar os dados do pagador', async () => {
      await open();
      giveAmount('100');
      type('quadro-name', 'João');
      await goToPayment();
      type('full-name', 'Maria da Silva');
      type('email', 'maria@example.com');

      const back = query('.change');
      expect(back.textContent.trim()).toBe('Voltar e alterar valor/nome');
      await travel(() => {
        back.click();
      });
      expect(url()).toBe('/quadro');
      expect(paymentOpen()).toBe(false);
      expect(document.activeElement?.id).toBe('quadro-title');
      expect(field('quadro-amount').value).toBe('100,00');
      expect(field('quadro-name').value).toBe('João');

      giveAmount('1000');
      type('quadro-name', 'João e Maria');
      await goToPayment();
      expect(document.activeElement?.id).toBe('quadro-payment-title');
      expect(resume()).toEqual(['R$\u00a01.000,00', 'João e Maria']);
      expect(field('full-name').value).toBe('Maria da Silva');
      expect(field('email').value).toBe('maria@example.com');
    });

    it('avançar para #pagamento sem valor limpa o endereço e fica no passo 1', async () => {
      await open('/quadro?origem=mesa');
      giveAmount('100');
      await goToPayment();
      await travel(() => {
        TestBed.inject(Location).back();
      });
      giveAmount('');
      await travel(() => {
        TestBed.inject(Location).forward();
      });
      expect(paymentOpen()).toBe(false);
      expect(url()).toBe('/quadro?origem=mesa');
    });

    it('aberto direto no pagamento, sem valor, cai no começo e segue a vida', async () => {
      await open('/quadro?origem=mesa#pagamento');
      expect(url()).toBe('/quadro?origem=mesa');
      expect(has('app-quadro-payment')).toBe(false);
      expect(field('quadro-amount').value).toBe('');
      expect(document.activeElement).toBe(document.body);

      giveAmount('50');
      expect(has('app-quadro-payment')).toBe(false);
      await goToPayment();
      expect(url()).toBe('/quadro?origem=mesa#pagamento');
      expect(paymentOpen()).toBe(true);
      await travel(() => {
        TestBed.inject(Location).back();
      });
      expect(paymentOpen()).toBe(false);
      expect(field('quadro-amount').value).toBe('50,00');
    });
  });

  describe('pedido já enviado', () => {
    const pending = '[data-testid="pending-notice"]';
    const paid = '[data-testid="paid-notice"]';
    const remember = (): void => {
      localStorage.setItem(QUADRO_ORDER_KEY, JSON.stringify({ version: '1', order_id: ORDER_ID }));
    };

    async function answer(status: string): Promise<void> {
      http.expectOne(ORDER_URL).flush({ ...quadroOrderJson, status });
      await settle();
    }

    /** O convidado vai ao aplicativo do banco (`hidden`) e volta para esta aba (`visible`). */
    function tabBecomes(visibility: DocumentVisibilityState): void {
      vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(visibility);
      document.dispatchEvent(new Event('visibilitychange'));
      TestBed.tick();
    }

    it('em andamento, avisa para não pagar de novo e leva ao pedido, também no pagamento', async () => {
      remember();
      await open();
      await answer('pending');
      expect(text(`${pending} p`)).toBe(
        'Você já possui um presente em andamento. Caso já tenha pago, não realize um novo pagamento.',
      );
      expect(text(`${pending} a`)).toBe('Voltar ao pedido');
      expect(query(`${pending} a`).getAttribute('href')).toBe(`/quadro/pedido/${ORDER_ID}`);
      expect(query(pending).closest('[role="status"]')).not.toBeNull();
      giveAmount('50');
      await goToPayment();
      expect(has(pending)).toBe(true);
    });

    it('pago enquanto o convidado estava no aplicativo do banco, o aviso muda ao voltar', async () => {
      remember();
      await open();
      await answer('pending');
      tabBecomes('hidden');
      http.expectNone(ORDER_URL);
      tabBecomes('visible');
      await answer('paid');
      expect(has(pending)).toBe(false);
      expect(text(`${paid} p`)).toBe(
        'Pagamento confirmado. O seu lugar no quadro já está garantido.',
      );
      expect(text(`${paid} a`)).toBe('Ver o pedido');
      expect(query(`${paid} a`).getAttribute('href')).toBe(`/quadro/pedido/${ORDER_ID}`);
      expect(localStorage.getItem(QUADRO_ORDER_KEY)).toBe('');
      tabBecomes('visible');
      http.expectNone(ORDER_URL);
    });

    it('pago com a aba fechada, o aviso vem ao abrir', async () => {
      remember();
      await open();
      await answer('paid');
      expect(has(pending)).toBe(false);
      expect(has(paid)).toBe(true);
      expect(localStorage.getItem(QUADRO_ORDER_KEY)).toBe('');
    });

    it('pago, os campos dele esvaziam para o próximo; os de outro presente ficam', async () => {
      await open();
      const session = TestBed.inject(QuadroSessionStore);
      for (const [name, left] of [
        ['Ana', ''],
        ['Bia', 'Bia e Léo'],
      ] as const) {
        giveAmount('100');
        type('quadro-name', name);
        // O que o pagamento faz quando o servidor aceita o envio.
        session.track(ORDER_ID, session.draft());
        TestBed.tick();
        expect(has(pending)).toBe(true);
        if (left) {
          type('quadro-name', left);
        }
        tabBecomes('visible');
        await answer('paid');
        expect(has(paid)).toBe(true);
        expect(field('quadro-name').value).toBe(left);
        expect(field('quadro-amount').value).toBe(left && '100,00');
        expect(tierShown()).toBe(left ? 'hearts' : null);
      }
    });

    it('pago enquanto o convidado está no passo 2 fecha o pagamento e limpa o endereço', async () => {
      await open();
      const session = TestBed.inject(QuadroSessionStore);
      giveAmount('100');
      type('quadro-name', 'Tio Carlos');
      session.track(ORDER_ID, session.draft());
      await goToPayment();
      expect(paymentOpen()).toBe(true);

      tabBecomes('visible');
      await answer('paid');
      expect(paymentOpen()).toBe(false);
      expect(url()).toBe('/quadro');
      expect(has(paid)).toBe(true);
      expect(document.activeElement?.id).toBe('quadro-title');
    });

    it.each(['expired', 'declined', 'refunded'])(
      '%s: nada a avisar, e o próximo presente segue',
      async (status) => {
        remember();
        await open();
        await answer(status);
        expect(has(`${pending}, ${paid}`)).toBe(false);
        expect(localStorage.getItem(QUADRO_ORDER_KEY)).toBe('');
        expect(button().disabled).toBe(true);
      },
    );

    it('que o servidor não conhece mais some; sem resposta, o aviso fica', async () => {
      remember();
      await open();
      http
        .expectOne(ORDER_URL)
        .flush(problemJson('not-found', 404), { status: 404, statusText: 'Not Found' });
      await settle();
      expect(has(pending)).toBe(false);

      remember();
      window.dispatchEvent(new StorageEvent('storage', { key: QUADRO_ORDER_KEY }));
      TestBed.tick();
      expect(has(pending)).toBe(true);
      tabBecomes('visible');
      http.expectOne(ORDER_URL).error(new ProgressEvent('error'));
      await settle();
      expect(has(pending)).toBe(true);
    });

    it('o que está guardado estragado não vira aviso nem pergunta', async () => {
      localStorage.setItem(QUADRO_ORDER_KEY, '{"version":"1","order_id":"../admin"}');
      await open();
      expect(has(pending)).toBe(false);
      http.verify();
    });
  });

  it('a Mochila não é lida nem gravada, e o nome não fica guardado no navegador', async () => {
    localStorage.setItem(MOCHILA_STORAGE_KEY, 'da Mochila');
    const read = vi.spyOn(Storage.prototype, 'getItem');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const remove = vi.spyOn(Storage.prototype, 'removeItem');
    await open();
    giveAmount('100');
    type('quadro-name', 'Família Silva');
    await goToPayment();
    type('full-name', 'Maria da Silva');
    await travel(() => {
      query('.change').click();
    });
    const keys = [read, write, remove].flatMap((spy) => spy.mock.calls.map(([key]) => key));
    // Prova de que os espiões veem o armazenamento de verdade.
    expect(keys).toContain(QUADRO_ORDER_KEY);
    expect(keys).not.toContain(MOCHILA_STORAGE_KEY);
    expect(JSON.stringify(write.mock.calls)).not.toMatch(/Silva/);
    expect(localStorage.getItem(MOCHILA_STORAGE_KEY)).toBe('da Mochila');
  });

  it('o que foi digitado antes da hidratação fica nos campos e no quadro', async () => {
    // O documento como o servidor o entrega: o estado, o marcador e os campos já digitados.
    const early = (testId: string, typed: string): HTMLElement => {
      const host = document.createElement('pm-text-field');
      host.dataset['testid'] = testId;
      const input = document.createElement('input');
      input.value = typed;
      host.append(input);
      return host;
    };
    const host = document.createElement('app-quadro');
    host.append(early('quadro-amount', '150'), early('quadro-name', 'Tia Lúcia'));
    const state = document.createElement('script');
    state.id = 'ng-state';
    state.type = 'application/json';
    state.textContent = JSON.stringify({ __nghData__: [{}] });
    document.body.append(document.createComment('nghm'), host, state);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideClientHydration(withNoIncrementalHydration()),
        { provide: APP_ID, useValue: 'ng' },
        { provide: AudioService, useExisting: SilentAudio },
      ],
    });
    const page = createComponent(Quadro, {
      environmentInjector: TestBed.inject(EnvironmentInjector),
      hostElement: host,
    });
    TestBed.inject(ApplicationRef).attachView(page.hostView);
    await settle();
    // Sem as anotações do servidor, o Angular desenha a página ao lado do HTML antigo.
    root = document.createElement('div');
    root.append(...Array.from(host.children).slice(2));
    expect(field('quadro-amount').value).toBe('150');
    expect(field('quadro-name').value).toBe('Tia Lúcia');
    expect(nameShown()).toBe('Tia Lúcia');
    expect(tierShown()).toBe('party');
    expect(button().disabled).toBe(false);
    page.destroy();
  });
});
