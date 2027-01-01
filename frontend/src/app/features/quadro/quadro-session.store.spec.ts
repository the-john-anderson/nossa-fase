import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { type QuadroOrderRequest } from '../../core/api/models';
import { cents } from '../../core/money/money';
import { ActiveOrderStore } from '../../core/state/active-order.store';
import { MochilaStore } from '../../core/state/mochila.store';
import { OrderDraftStore } from '../../core/state/order-draft.store';
import { PaymentAttemptStore } from '../../core/state/payment-attempt.store';
import { ORDER_ID, problemJson, quadroOrderJson, WITHOUT_MESSAGE } from '../../testing/fixtures';
import {
  QUADRO_ATTEMPT_KEY,
  QUADRO_ORDER_KEY,
  QuadroAttemptStore,
  type QuadroDraft,
  QuadroSessionStore,
} from './quadro-session.store';

const OTHER_ID = '0198a5b2-3333-7000-8000-000000000003';
const GIFT: QuadroDraft = { amount: '150,00', frameName: 'Tio Carlos e Tia Ana' };
const BLANK: QuadroDraft = { amount: '', frameName: '' };
const request: QuadroOrderRequest = {
  amount: cents(15_000),
  frame_name: GIFT.frameName,
  privacy_version: '2027-01-01',
  payer: {
    full_name: 'Maria Teste',
    cpf: '52998224725',
    email: 'maria@example.com',
    phone: '11999998888',
  },
  payment: { method: 'pix' },
};

const savedOrder = (id: string): string => JSON.stringify({ version: '1', order_id: id });
/** Tudo o que está no armazenamento do navegador. */
const stored = (): Readonly<Record<string, string>> =>
  Object.fromEntries(Object.entries<string>(localStorage));

/** As três formas de dar um pedido por encerrado. */
const ENDINGS = [
  {
    ending: 'o desfecho',
    end: (store: QuadroSessionStore): void => {
      store.settle({ id: ORDER_ID, status: 'expired' });
    },
  },
  {
    ending: 'desistir do pedido',
    end: (store: QuadroSessionStore): void => {
      store.discard(ORDER_ID);
    },
  },
  {
    ending: 'pedir para fazer outro presente',
    end: (store: QuadroSessionStore): void => {
      store.startOver(ORDER_ID);
    },
  },
];

describe('QuadroSessionStore', () => {
  let http: HttpTestingController;

  /** Abre a página, ou recarrega: memória nova, armazenamento igual. */
  function open(): QuadroSessionStore {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    return TestBed.inject(QuadroSessionStore);
  }

  function write(store: QuadroSessionStore, { amount, frameName }: QuadroDraft): void {
    store.amount.set(amount);
    store.frameName.set(frameName);
  }

  /** O presente preenchido e aceito pelo servidor. */
  function send(store: QuadroSessionStore, id = ORDER_ID): void {
    write(store, GIFT);
    store.track(id, store.draft());
  }

  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    http.verify();
    vi.restoreAllMocks();
  });

  describe('o que fica no navegador', () => {
    it('só o id: ao recarregar o pedido continua, mas o valor e o nome não', () => {
      send(open());
      const reloaded = open();
      expect(reloaded.orderId()).toBe(ORDER_ID);
      expect(reloaded.draft()).toEqual(BLANK);
    });

    it('do envio ao desfecho, nada além do id e da chave aleatória é gravado', () => {
      const setItem = vi.spyOn(Storage.prototype, 'setItem');
      const store = open();
      const attempts = TestBed.inject(QuadroAttemptStore);
      const { key } = attempts.begin(request);
      attempts.unanswered(attempts.begin(request));
      attempts.accepted(attempts.begin(request));
      send(store);
      store.settle({ id: ORDER_ID, status: 'paid' });
      expect(new Set(setItem.mock.calls.map(([name, value]) => `${name}=${value}`))).toEqual(
        new Set([
          `${QUADRO_ATTEMPT_KEY}={"version":"1","key":"${key}"}`,
          `${QUADRO_ATTEMPT_KEY}=`,
          `${QUADRO_ORDER_KEY}=${savedOrder(ORDER_ID)}`,
          `${QUADRO_ORDER_KEY}=`,
        ]),
      );
    });

    it.each([
      'não é json',
      'null',
      '{}',
      `{"version":"2","order_id":"${ORDER_ID}"}`,
      '{"version":"1","order_id":"../admin"}',
      '{"version":"1","order_id":7}',
    ])('conteúdo adulterado é ignorado, não vira consulta nem atrapalha: %s', async (text) => {
      localStorage.setItem(QUADRO_ORDER_KEY, text);
      const store = open();
      expect(store.orderId()).toBeNull();
      await expect(store.check()).resolves.toBeNull();
      http.verify();
      send(store);
      expect(open().orderId()).toBe(ORDER_ID);
    });

    it('com o armazenamento bloqueado, o pedido vale enquanto a aba estiver aberta', () => {
      for (const method of ['getItem', 'setItem'] as const) {
        vi.spyOn(Storage.prototype, method).mockImplementation(() => {
          throw new DOMException('Bloqueado', 'SecurityError');
        });
      }
      const store = open();
      send(store);
      expect(store.orderId()).toBe(ORDER_ID);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect([store.orderId(), store.draft()]).toEqual([null, BLANK]);
    });
  });

  describe('desfecho do pedido', () => {
    it('pago: esquece o pedido e deixa os campos em branco, uma vez só', () => {
      const store = open();
      send(store);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect([store.orderId(), store.draft()]).toEqual([null, BLANK]);

      write(store, GIFT);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(false);
      expect(store.draft()).toEqual(GIFT);
      expect(open().orderId()).toBeNull();
    });

    it.each([
      { field: 'o valor', next: { ...GIFT, amount: '200,00' } },
      { field: 'o nome', next: { ...GIFT, frameName: 'Primo Beto' } },
    ])('pago, com $field já trocado: os campos são do próximo presente e ficam', ({ next }) => {
      const store = open();
      send(store);
      write(store, next);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect([store.orderId(), store.draft()]).toEqual([null, next]);
    });

    it('pago depois de recarregar a página: o que foi escrito de novo fica', () => {
      send(open());
      const store = open();
      write(store, GIFT);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
    });

    it.each(['declined', 'expired', 'refunded'] as const)(
      '%s: esquece o pedido e mantém o valor e o nome, para tentar de novo',
      (status) => {
        const store = open();
        send(store);
        expect(store.settle({ id: ORDER_ID, status })).toBe(true);
        expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
      },
    );

    it('pendente, ou de outro pedido, não muda nada', () => {
      const store = open();
      send(store);
      expect(store.settle({ id: ORDER_ID, status: 'pending' })).toBe(false);
      expect(store.settle({ id: OTHER_ID, status: 'paid' })).toBe(false);
      expect([store.orderId(), store.draft()]).toEqual([ORDER_ID, GIFT]);
    });

    it('esquecer ou desistir só vale para o pedido guardado, e o que está escrito fica', () => {
      const store = open();
      send(store);
      store.forget(OTHER_ID);
      store.discard(OTHER_ID);
      expect(store.orderId()).toBe(ORDER_ID);
      store.forget(ORDER_ID);
      expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
      send(store);
      store.discard(ORDER_ID);
      expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
      expect(open().orderId()).toBeNull();
    });

    it('fazer outro presente limpa tudo, até o que já tinha sido trocado', () => {
      const store = open();
      send(store);
      write(store, { amount: '200,00', frameName: 'Primo Beto' });
      store.startOver(ORDER_ID);
      expect([store.orderId(), store.draft()]).toEqual([null, BLANK]);
      expect(open().orderId()).toBeNull();
    });

    it('fazer outro presente em um pedido antigo não esquece o que está em aberto', () => {
      const store = open();
      send(store, OTHER_ID);
      store.startOver(ORDER_ID);
      expect([store.orderId(), store.draft()]).toEqual([OTHER_ID, BLANK]);
    });
  });

  describe('próximo envio', () => {
    it.each(ENDINGS)('$ending: o mesmo presente, enviado de novo, é outro pedido', ({ end }) => {
      const store = open();
      const attempts = TestBed.inject(QuadroAttemptStore);
      const first = attempts.begin(request);
      attempts.accepted(first);
      send(store);
      // Até ali, repetir o envio devolve o mesmo pedido.
      const again = attempts.begin(request);
      expect(again.key).toBe(first.key);
      attempts.accepted(again);
      end(store);
      expect(attempts.begin(request).key).not.toBe(first.key);
    });

    it.each(ENDINGS)('$ending: uma tentativa sem resposta continua em aberto', ({ end }) => {
      const store = open();
      const attempts = TestBed.inject(QuadroAttemptStore);
      send(store);
      const lost = attempts.begin(request);
      attempts.unanswered(lost);
      end(store);
      expect(attempts.unresolved()).toBe(true);
      expect(attempts.begin(request).key).toBe(lost.key);
    });
  });

  describe('consulta ao servidor', () => {
    const url = `/api/orders/${ORDER_ID}`;
    const paidJson = { ...quadroOrderJson, status: 'paid', pix: null };

    it('pago com a aba fechada: encerra e devolve o pedido, para a tela explicar', async () => {
      const store = open();
      send(store);
      const checking = store.check();
      http.expectOne(url).flush(paidJson);
      await expect(checking).resolves.toMatchObject({ id: ORDER_ID, status: 'paid' });
      expect([store.orderId(), store.draft()]).toEqual([null, BLANK]);
      // Já encerrado: nada mais a perguntar.
      await expect(store.check()).resolves.toBeNull();
    });

    it('ainda pendente: continua guardado', async () => {
      const store = open();
      send(store);
      const checking = store.check();
      http.expectOne(url).flush(quadroOrderJson);
      await expect(checking).resolves.toBeNull();
      expect([store.orderId(), store.draft()]).toEqual([ORDER_ID, GIFT]);
    });

    it.each([
      ['rate-limited', 429],
      ['internal', 500],
    ])('%s ou sem rede: a dúvida não apaga o pedido', async (slug, status) => {
      const store = open();
      send(store);
      const refused = store.check();
      http.expectOne(url).flush(problemJson(slug, status), { status, statusText: 'Erro' });
      await expect(refused).resolves.toBeNull();
      const offline = store.check();
      http.expectOne(url).error(new ProgressEvent('error'));
      await expect(offline).resolves.toBeNull();
      expect([store.orderId(), store.draft()]).toEqual([ORDER_ID, GIFT]);
      expect(open().orderId()).toBe(ORDER_ID);
    });

    it('pedido que não existe mais some, e o que está escrito fica', async () => {
      const store = open();
      send(store);
      const checking = store.check();
      http
        .expectOne(url)
        .flush(problemJson('not-found', 404), { status: 404, statusText: 'Não achei' });
      await expect(checking).resolves.toBeNull();
      expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
      expect(open().orderId()).toBeNull();
    });

    it('a resposta atrasada de um pedido antigo não mexe no novo', async () => {
      const store = open();
      send(store);
      const [paid, missing] = [store.check(), store.check()];
      const [first, second] = http.match(url);
      send(store, OTHER_ID);
      first?.flush(paidJson);
      second?.flush(problemJson('not-found', 404), { status: 404, statusText: 'Não achei' });
      await expect(Promise.all([paid, missing])).resolves.toEqual([null, null]);
      expect([store.orderId(), store.draft()]).toEqual([OTHER_ID, GIFT]);
    });
  });

  describe('outra aba', () => {
    /** `null` é o armazenamento inteiro apagado. */
    function fromAnotherTab(key: string | null, value = ''): void {
      if (key === null) {
        localStorage.clear();
      } else {
        localStorage.setItem(key, value);
      }
      window.dispatchEvent(new StorageEvent('storage', { key }));
    }

    it('um pedido feito, encerrado ou apagado nela vale nesta também', () => {
      const store = open();
      fromAnotherTab(QUADRO_ORDER_KEY, savedOrder(ORDER_ID));
      expect(store.orderId()).toBe(ORDER_ID);
      fromAnotherTab(QUADRO_ORDER_KEY);
      expect(store.orderId()).toBeNull();
      fromAnotherTab(QUADRO_ORDER_KEY, savedOrder(OTHER_ID));
      expect(store.orderId()).toBe(OTHER_ID);
      fromAnotherTab(null);
      expect(store.orderId()).toBeNull();
    });

    it('o pedido dela, quando é pago, não apaga o que está escrito nesta', () => {
      const store = open();
      send(store);
      fromAnotherTab(QUADRO_ORDER_KEY, savedOrder(OTHER_ID));
      expect(store.settle({ id: OTHER_ID, status: 'paid' })).toBe(true);
      expect([store.orderId(), store.draft()]).toEqual([null, GIFT]);
    });

    it('o que ela muda no resto do site não mexe no pedido desta', () => {
      const store = open();
      send(store);
      fromAnotherTab('nossafase.pedido', savedOrder(OTHER_ID));
      expect(store.orderId()).toBe(ORDER_ID);
      expect(store.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect(store.draft()).toEqual(BLANK);
    });
  });

  it('a Mochila, o recado, o pedido e a tentativa da lojinha ficam como estavam', async () => {
    const store = open();
    const mochila = TestBed.inject(MochilaStore);
    const message = TestBed.inject(OrderDraftStore);
    const shopOrder = TestBed.inject(ActiveOrderStore);
    const shopAttempts = TestBed.inject(PaymentAttemptStore);
    mochila.restore();
    mochila.put('sofa-soneca', cents(32_000));
    message.wantsMessage.set(true);
    message.message.set('Felicidades');
    shopOrder.track(OTHER_ID, WITHOUT_MESSAGE);
    const lost = shopAttempts.begin(request);
    shopAttempts.unanswered(lost);
    const before = stored();

    const attempts = TestBed.inject(QuadroAttemptStore);
    for (const { end } of ENDINGS) {
      attempts.accepted(attempts.begin(request));
      send(store);
      end(store);
    }
    send(store);
    const checking = store.check();
    http
      .expectOne(`/api/orders/${ORDER_ID}`)
      .flush({ ...quadroOrderJson, status: 'paid', pix: null });
    await checking;

    expect(mochila.lines()).toEqual([{ itemId: 'sofa-soneca', amount: 32_000 }]);
    expect([message.wantsMessage(), message.message()]).toEqual([true, 'Felicidades']);
    expect(shopOrder.id()).toBe(OTHER_ID);
    expect(shopAttempts.begin(request).key).toBe(lost.key);
    expect(stored()).toEqual({
      ...before,
      [QUADRO_ORDER_KEY]: '',
      [QUADRO_ATTEMPT_KEY]: '',
    });
  });

  it('o pedido da lojinha, quando é pago, não mexe no presente do quadro', () => {
    const store = open();
    const shopOrder = TestBed.inject(ActiveOrderStore);
    TestBed.inject(MochilaStore).restore();
    send(store);
    shopOrder.track(OTHER_ID, WITHOUT_MESSAGE);
    expect(shopOrder.settle({ id: OTHER_ID, status: 'paid', lines: [] })).toBe(true);
    expect([store.orderId(), store.draft()]).toEqual([ORDER_ID, GIFT]);
  });
});
