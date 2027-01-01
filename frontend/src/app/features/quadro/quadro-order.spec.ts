import { Location } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { type QuadroOrderRequest } from '../../core/api/models';
import { EVENT_SOURCE_FACTORY, POLL_INTERVAL_MS } from '../../core/api/order-watcher';
import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { cents } from '../../core/money/money';
import { ACTIVE_ORDER_STORAGE_KEY } from '../../core/state/active-order.store';
import { MOCHILA_STORAGE_KEY } from '../../core/state/mochila.store';
import { FakeEventSource } from '../../testing/fake-event-source';
import { restoreRealTimers } from '../../testing/fake-timers';
import {
  catalogJson,
  ORDER_ID,
  orderJson,
  problemJson,
  quadroOrderJson,
} from '../../testing/fixtures';
import { jokesIn } from '../../testing/serious-text';
import { LATE_CODE_MS, QuadroOrder } from './quadro-order';
import { QUADRO_ORDER_KEY, QuadroAttemptStore, QuadroSessionStore } from './quadro-session.store';

@Component({ template: '' })
class Blank {}

const ORDER_URL = `/api/orders/${ORDER_ID}`;
const OTHER_ORDER_ID = '0198a5b2-1111-7000-8000-000000000002';
const noCodeJson = { ...quadroOrderJson, pix: null };
const cardJson = { ...quadroOrderJson, method: 'credit_card', pix: null };
const paidJson = { ...noCodeJson, status: 'paid', paid_at: '2027-01-01T00:05:00Z' };

const DRAFT = { amount: '100,00', frameName: 'Tio Carlos e Tia Ana' };
const REQUEST: QuadroOrderRequest = {
  amount: cents(10_000),
  frame_name: DRAFT.frameName,
  privacy_version: '2027-01-01',
  payer: {
    full_name: 'Maria Convidada',
    cpf: '52998224725',
    email: 'maria@example.com',
    phone: '11999998888',
  },
  payment: { method: 'pix' },
};

describe('pedido do quadro', () => {
  let fixture: ComponentFixture<unknown>;
  let root: HTMLElement;
  let http: HttpTestingController;
  let stream: FakeEventSource | null;

  const session = (): QuadroSessionStore => TestBed.inject(QuadroSessionStore);

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
  }

  /** Com o relógio de mentira: passa o tempo e mostra o que mudou. */
  async function pass(ms: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(ms);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
  }

  function control(text: string): HTMLElement {
    const found = Array.from(root.querySelectorAll<HTMLElement>('button, a')).find((element) =>
      element.textContent.includes(text),
    );
    if (!found) {
      throw new Error(`Não achei "${text}"`);
    }
    return found;
  }

  const textOf = (selector: string): string =>
    root.querySelector(selector)?.textContent.replace(/\s+/g, ' ').trim() ?? '';

  /** Em cada momento a tela tem um título só, que também dá nome à seção. */
  function title(): string {
    const titles = Array.from(root.querySelectorAll('h1'), ({ id }) => id);
    expect(titles).toEqual([root.querySelector('section')?.getAttribute('aria-labelledby')]);
    return textOf('h1');
  }

  function create(): void {
    const created = TestBed.createComponent(QuadroOrder);
    created.componentRef.setInput('id', ORDER_ID);
    fixture = created;
    root = created.nativeElement as HTMLElement;
    document.body.append(root);
    TestBed.tick();
  }

  function answer(order: object): void {
    http.expectOne(ORDER_URL).flush(order);
  }

  function fail(slug: string, status: number, extra: object = {}): void {
    http.expectOne(ORDER_URL).flush(problemJson(slug, status, extra), { status, statusText: slug });
  }

  async function open(order: object, sandbox = false): Promise<void> {
    create();
    const payment = { ...catalogJson.payment, sandbox };
    http.expectOne('/api/catalog').flush({ ...catalogJson, payment });
    answer(order);
    await settle();
  }

  async function reopen(order: object): Promise<void> {
    fixture.destroy();
    create();
    answer(order);
    await settle();
  }

  /** O convidado acabou de enviar o pedido: os campos e o id ainda estão com ele. */
  function justSent(): string {
    session().amount.set(DRAFT.amount);
    session().frameName.set(DRAFT.frameName);
    session().track(ORDER_ID, DRAFT);
    const attempts = TestBed.inject(QuadroAttemptStore);
    const attempt = attempts.begin(REQUEST);
    attempts.accepted(attempt);
    return attempt.key;
  }

  beforeEach(() => {
    localStorage.clear();
    stream = null;
    vi.stubGlobal('scrollTo', vi.fn());
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter(
          [
            { path: 'quadro/pedido/:id', component: QuadroOrder },
            { path: '**', component: Blank },
          ],
          withComponentInputBinding(),
        ),
        { provide: AudioService, useExisting: SilentAudio },
        {
          provide: EVENT_SOURCE_FACTORY,
          useValue: (url: string) => (stream = new FakeEventSource(url)),
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    fixture.destroy();
    restoreRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe('Pix pendente', () => {
    const resume = (): readonly (readonly string[])[] =>
      Array.from(root.querySelectorAll('[data-testid=quadro-resume] > div'), (row) =>
        Array.from(row.children, (cell) => cell.textContent.trim()),
      );

    it('mostra o QR Code, o copia e cola, o valor e o nome no quadro, em tom sério', async () => {
      await open(quadroOrderJson, true);
      expect(title()).toBe('Aguardando pagamento via Pix');
      const qr = root.querySelector('img');
      expect(qr?.getAttribute('src')).toBe('data:image/png;base64,iVBORw0KGgo=');
      expect(qr?.getAttribute('alt')).toBe('QR Code do Pix');
      expect(root.querySelector<HTMLInputElement>('#pix-code')?.value).toBe('000201');
      expect(resume()).toEqual([
        ['Valor', 'R$\u00a0100,00'],
        ['Nome no quadro', 'Tio Carlos e Tia Ana'],
      ]);
      expect(jokesIn(root.textContent)).toEqual([]);
      expect(root.textContent).not.toMatch(/mochila|lojinha|recado/i);
    });

    it('sem nome, o resumo diz "Sem nome personalizado"', async () => {
      await open({ ...quadroOrderJson, frame_name: null });
      expect(resume()).toContainEqual(['Nome no quadro', 'Sem nome personalizado']);
    });

    it('o código que faltava aparece sozinho, e a saída não é oferecida depois', async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      create();
      answer(noCodeJson);
      await pass(0);
      stream?.emitStatus('pending');
      expect(root.textContent).toContain('está sendo gerado e aparecerá aqui em instantes');
      expect(root.querySelector('#pix-code')).toBeNull();
      expect(jokesIn(root.textContent)).toEqual([]);

      await pass(POLL_INTERVAL_MS);
      answer(quadroOrderJson);
      await pass(0);
      expect(root.querySelector<HTMLInputElement>('#pix-code')?.value).toBe('000201');
      await pass(LATE_CODE_MS);
      expect(root.textContent).not.toContain('Voltar ao quadro');
    });

    it('um minuto sem código: dá para voltar ao quadro e gerar outro, sem redigitar', async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      const key = justSent();
      create();
      answer(noCodeJson);
      await pass(0);
      stream?.emitStatus('pending');
      // As consultas que voltam ainda sem o código não podem reiniciar a espera.
      for (let waited = 0; waited < LATE_CODE_MS; waited += POLL_INTERVAL_MS) {
        expect(root.textContent).not.toContain('Voltar ao quadro');
        await pass(POLL_INTERVAL_MS);
        answer(noCodeJson);
        await pass(0);
      }
      expect(root.textContent).toContain('nada foi cobrado');
      expect(root.textContent).not.toContain('em instantes');
      expect(jokesIn(root.textContent)).toEqual([]);

      control('Voltar ao quadro').click();
      await pass(0);
      expect(TestBed.inject(Router).url).toBe('/quadro');
      expect(session().draft()).toEqual(DRAFT);
      expect(session().orderId()).toBeNull();
      // Com a mesma chave, o servidor devolveria este mesmo pedido, que não tem código.
      expect(TestBed.inject(QuadroAttemptStore).begin(REQUEST).key).not.toBe(key);
    });

    it('consulta que falha no meio: avisa, mantém o código na tela e segue tentando', async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      create();
      answer(quadroOrderJson);
      await pass(0);
      stream?.fail();
      await pass(POLL_INTERVAL_MS);
      fail('internal', 500);
      await pass(0);
      expect(textOf('.progress')).toBe(
        'Não foi possível consultar o pagamento agora. Tentaremos novamente em instantes.',
      );
      expect(root.querySelector<HTMLInputElement>('#pix-code')?.value).toBe('000201');

      await pass(POLL_INTERVAL_MS);
      answer(quadroOrderJson);
      await pass(0);
      expect(textOf('.progress')).toBe('Aguardando a confirmação do Pix pelo banco.');
    });
  });

  it('cartão pendente: pede para não pagar de novo, por mais que demore', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    create();
    answer(cardJson);
    await pass(LATE_CODE_MS);
    expect(title()).toBe('Processando pagamento no cartão');
    expect(root.textContent).toContain('Aguardando a confirmação da operadora do cartão.');
    expect(root.textContent).toMatch(/Não é necessário realizar um\s+novo pagamento/);
    expect(root.textContent).not.toMatch(/código|voltar ao quadro/i);
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it('primeira consulta que falha: avisa em texto próprio, sem o do servidor, e segue', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    create();
    fail('internal', 500, { detail: 'O caixa da lojinha está fora do ar.' });
    await pass(0);
    expect(title()).toBe('Acompanhamento do pedido');
    expect(root.textContent).toContain('Tentaremos novamente em instantes');
    expect(jokesIn(root.textContent)).toEqual([]);

    stream?.fail();
    await pass(POLL_INTERVAL_MS);
    answer(quadroOrderJson);
    await pass(0);
    expect(title()).toBe('Aguardando pagamento via Pix');
    expect(root.textContent).not.toContain('Tentaremos novamente');
  });

  describe('ambiente de teste', () => {
    const CONFIRM_URL = `/api/dev/orders/${ORDER_ID}/confirm`;

    it('simula o pagamento, uma vez só por mais que se clique', async () => {
      await open(quadroOrderJson, true);
      control('Simular pagamento').click();
      control('Simular pagamento').click();
      http.expectOne(CONFIRM_URL).flush(null, { status: 204, statusText: 'No Content' });
      await settle();
      answer(paidJson);
      await settle();
      expect(title()).toContain('Você está no quadro!');
    });

    it('se a simulação falha, avisa, e a próxima tentativa limpa o aviso', async () => {
      await open(quadroOrderJson, true);
      control('Simular pagamento').click();
      http
        .expectOne(CONFIRM_URL)
        .flush(problemJson('internal', 500), { status: 500, statusText: 'Erro' });
      await settle();
      expect(textOf('[role=alert]')).toBe('Não foi possível simular o pagamento. Tente novamente.');
      control('Simular pagamento').click();
      await settle();
      expect(root.querySelector('[role=alert]')).toBeNull();
      http.expectOne(CONFIRM_URL);
    });

    it('com cobrança de verdade, não há o que simular', async () => {
      await open(quadroOrderJson, false);
      expect(root.textContent).not.toMatch(/simular|ambiente de teste/i);
    });
  });

  describe('confirmação', () => {
    let sounds: () => readonly unknown[];

    /** O que muda para quem está na tela quando o pagamento cai. */
    const party = (): object => ({
      title: title(),
      focused: document.activeElement === root.querySelector('h1'),
      sounds: sounds(),
      confetti: root.querySelectorAll('pm-pixel-burst i').length > 0,
    });
    const PARTY = {
      title: 'Pagamento confirmado! Você está no quadro!',
      focused: true,
      sounds: ['level-up'],
      confetti: true,
    };
    const QUIET = { ...PARTY, focused: false, sounds: [], confetti: false };

    beforeEach(() => {
      const play = vi.spyOn(TestBed.inject(SilentAudio), 'play');
      sounds = () => play.mock.calls.splice(0).flat();
    });

    it('avisada pelo SSE, a tela vira festa sozinha; reaberta, não repete', async () => {
      justSent();
      await open(quadroOrderJson);
      stream?.emitStatus('paid');
      await settle();
      answer(paidJson);
      await settle();
      expect(party()).toEqual(PARTY);
      expect(root.querySelector('#pix-code')).toBeNull();
      expect(session().orderId()).toBeNull();

      await reopen(paidJson);
      expect(party()).toEqual(QUIET);
    });

    it('com o SSE fora do ar, a consulta de tempos em tempos também traz a festa', async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      create();
      answer(quadroOrderJson);
      await pass(0);
      stream?.fail();
      await pass(POLL_INTERVAL_MS);
      answer(paidJson);
      await pass(0);
      expect(party()).toEqual(PARTY);
    });

    it('pago com a aba fechada: a festa espera a volta e acontece uma vez só', async () => {
      const stored = JSON.stringify({ version: '1', order_id: ORDER_ID });
      localStorage.setItem(QUADRO_ORDER_KEY, stored);
      await open(paidJson);
      expect(party()).toEqual(PARTY);

      await reopen(paidJson);
      expect(party()).toEqual(QUIET);
    });

    it('outro pedido na mesma tela não herda a festa, e o primeiro deixa de ser seguido', async () => {
      await open(quadroOrderJson);
      const first = stream;
      fixture.componentRef.setInput('id', OTHER_ORDER_ID);
      TestBed.tick();
      http
        .expectOne(`/api/orders/${OTHER_ORDER_ID}`)
        .flush({ ...paidJson, id: OTHER_ORDER_ID, frame_name: 'Dona Neide' });
      await settle();
      expect(root.querySelector('[data-testid=giant-name]')?.textContent).toContain('Dona');
      expect(party()).toEqual(QUIET);

      first?.emitStatus('paid');
      await settle();
      http.expectNone(ORDER_URL);
    });
  });

  it.each(['pending', 'paid'])(
    '%s sem nome: o de quem pagou não aparece nem se a API o mandar por engano',
    async (status) => {
      // O decodificador ignora o que não está no contrato: o pedido abre, e o campo a mais se perde.
      const { payer } = REQUEST;
      const leak = { payer, payer_name: payer.full_name, payer_email: payer.email };
      await open({ ...quadroOrderJson, ...leak, status, frame_name: null });
      expect(root.textContent).toContain(status === 'paid' ? 'OFICIAL' : 'Sem nome personalizado');
      const html = new XMLSerializer().serializeToString(root);
      expect(html).not.toMatch(/maria|convidada|529\D?982/i);
    },
  );

  describe('desfechos', () => {
    const ending = (): string => textOf('[data-testid=order-ending]');

    it.each([
      ['declined', 'credit_card', 'Pagamento não autorizado', 'nada foi cobrado'],
      ['expired', 'credit_card', 'Pagamento não confirmado', 'A operadora do cartão não confirmou'],
      ['expired', 'pix', 'Prazo do Pix expirado', 'Não pague mais este código.'],
      ['refunded', 'pix', 'Pagamento estornado', 'O valor foi devolvido pelo mesmo meio'],
      ['refunded', 'credit_card', 'Pagamento estornado', 'aparece na fatura no prazo da operadora'],
    ])('%s, %s: %s', async (status, method, expected, text) => {
      const key = justSent();
      await open({ ...noCodeJson, status, method });
      expect(title()).toBe(expected);
      expect(ending()).toContain(text);
      expect(jokesIn(ending())).toEqual([]);
      expect(control('Voltar ao quadro').getAttribute('href')).toBe('/quadro');
      // O pedido acabou, mas o valor e o nome esperam por outra tentativa, que tem de ser outro pedido.
      expect(session().orderId()).toBeNull();
      expect(session().draft()).toEqual(DRAFT);
      expect(TestBed.inject(QuadroAttemptStore).begin(REQUEST).key).not.toBe(key);
    });

    it('Pix vencido: não diz que nada foi cobrado, porque a confirmação pode atrasar', async () => {
      await open({ ...noCodeJson, status: 'expired' });
      expect(ending()).toContain('Se você já pagou, não pague de novo');
      expect(ending()).not.toMatch(/nada foi cobrado/i);
    });

    it.each([true, false])(
      'com a tela aberta, o foco vai para o resultado (navegou até aqui: %s)',
      async (navigated) => {
        TestBed.inject(Router).navigated = navigated;
        await open(cardJson);
        // Vindo do pagamento, o botão que tinha o foco sumiu. No carregamento, ele é do navegador.
        expect(document.activeElement).toBe(navigated ? root.querySelector('h1') : document.body);

        stream?.emitStatus('declined');
        await settle();
        answer({ ...cardJson, status: 'declined' });
        await settle();
        expect(title()).toBe('Pagamento não autorizado');
        expect(document.activeElement).toBe(root.querySelector('h1'));
      },
    );

    it('pedido que este navegador não pode ver: explica, e o id guardado some', async () => {
      justSent();
      create();
      fail('not-found', 404);
      await settle();
      expect(title()).toBe('Pedido não encontrado');
      expect(ending()).toContain('só pode ser consultado no navegador em que foi feito');
      expect(ending()).toContain('Se você já pagou, o recibo chega por e-mail');
      expect(jokesIn(ending())).toEqual([]);
      expect(control('Voltar ao quadro').getAttribute('href')).toBe('/quadro');
      expect(session().orderId()).toBeNull();
      expect(localStorage.getItem(QUADRO_ORDER_KEY) ?? '').not.toContain(ORDER_ID);
    });

    it('o link de outra pessoa não apaga o pedido que este navegador guardou', async () => {
      session().track(OTHER_ORDER_ID, DRAFT);
      create();
      fail('not-found', 404);
      await settle();
      expect(title()).toBe('Pedido não encontrado');
      expect(session().orderId()).toBe(OTHER_ORDER_ID);
    });
  });

  it('resposta que a tela não entende: não pede outro pagamento e deixa tentar de novo', async () => {
    justSent();
    await open({ ...quadroOrderJson, status: 'inventado' });
    expect(title()).toBe('Acompanhamento do pedido');
    expect(textOf('[role=alert]')).toContain('Se você já pagou, não pague novamente');
    expect(jokesIn(root.textContent)).toEqual([]);
    expect(session().orderId()).toBe(ORDER_ID);

    control('Tentar novamente').click();
    await settle();
    expect(textOf('[role=status]')).toBe('Consultando o pedido.');
    answer(quadroOrderJson);
    await settle();
    expect(title()).toBe('Aguardando pagamento via Pix');
  });

  it('trocar de pedido depois de "Tentar novamente" encerra o acompanhamento anterior', async () => {
    await open({ ...quadroOrderJson, status: 'inventado' });
    control('Tentar novamente').click();
    await settle();
    answer(quadroOrderJson);
    await settle();
    const retried = stream;
    expect(retried?.readyState).toBe(FakeEventSource.CONNECTING);

    fixture.componentRef.setInput('id', OTHER_ORDER_ID);
    TestBed.tick();
    http
      .expectOne(`/api/orders/${OTHER_ORDER_ID}`)
      .flush({ ...paidJson, id: OTHER_ORDER_ID, frame_name: 'Dona Neide' });
    await settle();

    expect(retried?.readyState).toBe(FakeEventSource.CLOSED);
    retried?.emitStatus('paid');
    document.dispatchEvent(new Event('visibilitychange'));
    await settle();
    http.expectNone(ORDER_URL);
  });

  it('pedido da lojinha vai para a tela dele, e o voltar do navegador não cai aqui', async () => {
    const shopPage = Promise.withResolvers<typeof Blank>();
    TestBed.inject(Router).resetConfig([
      { path: 'quadro/pedido/:id', component: QuadroOrder },
      { path: 'pedido/:id', loadComponent: () => shopPage.promise },
      { path: '**', component: Blank },
    ]);
    const harness = await RouterTestingHarness.create('/quadro');
    fixture = harness.fixture;
    root = harness.fixture.nativeElement as HTMLElement;
    await harness.navigateByUrl(`/quadro/pedido/${ORDER_ID}`);
    answer({ ...orderJson, status: 'paid', pix: null });
    await settle();
    // Enquanto o código da outra tela não chega, nada da festa do quadro para um pedido da lojinha.
    expect(title()).toBe('Acompanhamento do pedido');

    shopPage.resolve(Blank);
    await settle();
    const location = TestBed.inject(Location);
    expect(location.path()).toBe(`/pedido/${ORDER_ID}`);
    location.back();
    expect(location.path()).toBe('/quadro');
  });

  it('do Pix ao próximo presente, a Mochila e o pedido da lojinha ficam como estavam', async () => {
    const shop = new Map([
      [MOCHILA_STORAGE_KEY, '{"version":"1","lines":[{"item_id":"sofa","amount_cents":500}]}'],
      [ACTIVE_ORDER_STORAGE_KEY, `{"version":"1","order_id":"${OTHER_ORDER_ID}"}`],
    ]);
    for (const [key, value] of shop) {
      localStorage.setItem(key, value);
    }
    const calls = [
      vi.spyOn(Storage.prototype, 'getItem'),
      vi.spyOn(Storage.prototype, 'setItem'),
    ].map(({ mock }) => mock.calls);
    justSent();
    await open(quadroOrderJson);
    stream?.emitStatus('paid');
    await settle();
    answer(paidJson);
    await settle();
    control('Fazer outro presente').click();
    await settle();
    expect(TestBed.inject(Router).url).toBe('/quadro');
    expect(session().draft()).toEqual({ amount: '', frameName: '' });

    const touched = calls.flat().map(([key]) => key);
    expect(touched).toContain(QUADRO_ORDER_KEY);
    expect(touched.filter((key) => shop.has(key))).toEqual([]);
    for (const [key, value] of shop) {
      expect(localStorage.getItem(key)).toBe(value);
    }
  });
});
