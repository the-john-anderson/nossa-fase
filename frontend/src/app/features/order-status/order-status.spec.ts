import { Location } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { EVENT_SOURCE_FACTORY, POLL_INTERVAL_MS } from '../../core/api/order-watcher';
import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { cents } from '../../core/money/money';
import { ActiveOrderStore } from '../../core/state/active-order.store';
import { MochilaStore } from '../../core/state/mochila.store';
import { FakeEventSource } from '../../testing/fake-event-source';
import { restoreRealTimers } from '../../testing/fake-timers';
import {
  catalogJson,
  ORDER_ID,
  orderJson,
  pixAutomaticPlanJson,
  problemJson,
  quadroOrderJson,
  WITHOUT_MESSAGE,
} from '../../testing/fixtures';
import { jokesIn } from '../../testing/serious-text';
import { groupDigitableLine, isOverdue } from './boleto-text';
import { LATE_CODE_MS, OrderStatus } from './order-status';
import { pixDeadline } from './pix-deadline';

const ORDER_URL = `/api/orders/${ORDER_ID}`;
// Linha e código de barras do mesmo boleto de exemplo, sem banco por trás.
const DIGITABLE_LINE = '00190500954014481606906809350314337370000000100';
const boletoJson = {
  ...orderJson,
  method: 'boleto',
  pix: null,
  boleto: {
    digitable_line: DIGITABLE_LINE,
    barcode: '00193373700000001000500940144816060680935031',
    due_date: '2099-01-05',
  },
};
const twoCardsJson = {
  ...orderJson,
  method: 'two_cards',
  pix: null,
  cards: [
    { amount: '200.00', installments: 1 },
    { amount: '170.00', installments: 3 },
  ],
};
const pixAutoPendingJson = {
  ...orderJson,
  method: 'pix_automatic',
  installments: 3,
  pix_automatic: pixAutomaticPlanJson({
    status: 'created',
    installments_paid: 0,
    paid_amount: '0.00',
    next_due_date: null,
  }),
};
const pixAutoPaidJson = {
  ...orderJson,
  status: 'paid',
  method: 'pix_automatic',
  installments: 3,
  pix: null,
  paid_at: '2027-01-01T00:05:00Z',
  pix_automatic: pixAutomaticPlanJson(),
};
const NO_MESSAGE = { immortal_tier: 'none', immortal_total: '0.00', total: '320.00' };

@Component({ template: '' })
class Blank {}

describe('tela do pedido', () => {
  let fixture: ComponentFixture<unknown>;
  let root: HTMLElement;
  let http: HttpTestingController;
  let stream: FakeEventSource | null;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
  }

  function button(text: string): HTMLElement {
    const found = Array.from(root.querySelectorAll<HTMLElement>('button, a')).find((element) =>
      element.textContent.includes(text),
    );
    if (!found) {
      throw new Error(`Não achei "${text}"`);
    }
    return found;
  }

  const title = (): string => root.querySelector('h1')?.textContent.trim() ?? '';

  function create(): void {
    const created = TestBed.createComponent(OrderStatus);
    created.componentRef.setInput('id', ORDER_ID);
    fixture = created;
    root = created.nativeElement as HTMLElement;
    document.body.append(root);
    TestBed.tick();
  }

  async function open(order: object, sandbox = true): Promise<void> {
    create();
    http
      .expectOne('/api/catalog')
      .flush({ ...catalogJson, payment: { ...catalogJson.payment, sandbox } });
    http.expectOne(ORDER_URL).flush(order);
    await settle();
  }

  beforeEach(() => {
    localStorage.clear();
    stream = null;
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([], withComponentInputBinding()),
        { provide: AudioService, useExisting: SilentAudio },
        {
          provide: EVENT_SOURCE_FACTORY,
          useValue: (url: string) => (stream = new FakeEventSource(url)),
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    TestBed.inject(MochilaStore).restore();
  });

  afterEach(() => {
    fixture.destroy();
    restoreRealTimers();
    vi.unstubAllGlobals();
  });

  it('Pix: QR Code e, quando é pago, Level Up com os noivos, fanfarra e Mochila vazia', async () => {
    const fanfare = vi.spyOn(TestBed.inject(SilentAudio), 'play');
    TestBed.inject(MochilaStore).put('sofa-soneca', cents(32_000));
    TestBed.inject(ActiveOrderStore).track(ORDER_ID, WITHOUT_MESSAGE);
    await open(orderJson);
    expect(title()).toBe('Aguardando pagamento via Pix');
    expect(jokesIn(root.textContent)).toEqual([]);
    const qr = root.querySelector('.qr img');
    expect(qr?.getAttribute('src')).toBe('data:image/png;base64,iVBORw0KGgo=');
    expect(qr?.getAttribute('alt')).toBe('QR Code do Pix');
    expect(TestBed.inject(MochilaStore).count()).toBe(1);

    stream?.emitStatus('paid');
    await settle();
    http.expectOne(ORDER_URL).flush({ ...orderJson, status: 'paid', pix: null });
    await settle();
    expect(title()).toContain('Pagamento confirmado! Level Up!');
    expect(root.querySelector('pm-couple')).not.toBeNull();
    expect(root.textContent).toContain('Hall da Fama');
    expect(fanfare).toHaveBeenCalledWith('level-up');
    expect(TestBed.inject(MochilaStore).isEmpty()).toBe(true);
  });

  it('copia o código Pix e, sem permissão, deixa o código selecionado', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    await open(orderJson);
    button('Copiar código Pix').click();
    await settle();
    expect(writeText).toHaveBeenCalledWith('000201');
    expect(root.textContent).toContain('Código copiado. Cole em Pix Copia e Cola');

    writeText.mockRejectedValue(new Error('negado'));
    button('Código copiado').click();
    await settle();
    expect(document.activeElement).toBe(root.querySelector('#pix-code'));
    expect(root.textContent).toContain('O código está selecionado');
  });

  it('boleto: valor, vencimento, linha digitável em grupos e código de barras', async () => {
    await open(boletoJson);
    expect(title()).toBe('Aguardando pagamento do boleto');
    expect(root.textContent).toContain('R$\u00a0370,00');
    // Meia-noite em UTC ainda é o dia anterior no Brasil: o dia não pode mudar.
    expect(root.textContent).toContain('Pague até 05/01/2099');
    expect(root.querySelector<HTMLTextAreaElement>('#boleto-line')?.value).toBe(
      '00190.50095 40144.816069 06809.350314 3 37370000000100',
    );
    const barcode = root.querySelector('.barcode svg');
    expect(barcode?.getAttribute('aria-label')).toBe('Código de barras do boleto');
    expect(barcode?.getAttribute('viewBox')).toBe('0 0 425 1');
    expect(root.textContent).toContain('a confirmação leva até 3 dias úteis e chega por e-mail');
    expect(root.textContent).toContain('você pode fechar esta página');
    expect(root.textContent).toContain('A linha digitável normalmente também vai por e-mail');
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it('boleto vencido ainda pendente: não manda pagar', async () => {
    await open({ ...boletoJson, boleto: { ...boletoJson.boleto, due_date: '2020-01-06' } });
    expect(root.textContent).toContain('Este boleto venceu em 06/01/2020');
    expect(root.textContent).toContain('não pague de novo');
    expect(root.textContent).toContain('se ele for pago, o presente vale');
    expect(root.textContent).toContain('Se fizer um novo pedido, não pague este boleto');
    expect(root.textContent).not.toContain('Pague até');
  });

  it('copia só os dígitos do boleto e, sem permissão, deixa a linha selecionada', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    await open(boletoJson);
    button('Copiar linha digitável').click();
    await settle();
    expect(writeText).toHaveBeenCalledWith(DIGITABLE_LINE);
    expect(root.querySelector('.note')?.textContent).toContain('Linha digitável copiada. Cole');

    writeText.mockRejectedValue(new Error('negado'));
    button('Linha digitável copiada').click();
    await settle();
    expect(document.activeElement).toBe(root.querySelector('#boleto-line'));
    expect(root.textContent).toContain('A linha digitável está selecionada');
  });

  it('dois cartões: diz quanto vai em cada um e que é tudo ou nada', async () => {
    await open(twoCardsJson);
    expect(title()).toBe('Processando pagamento nos dois cartões');
    expect(root.textContent).toContain('Ou os dois são cobrados, ou nenhum');
    const shares = Array.from(root.querySelectorAll('[data-testid=card-shares] dd'), (dd) =>
      dd.textContent.replace(/\s/g, ' '),
    );
    expect(shares).toEqual(['R$ 200,00 à vista', 'R$ 170,00 em 3x']);
    expect(root.textContent).toContain('Não é necessário realizar um novo pagamento');
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it.each([
    [boletoJson, 'pago com boleto.'],
    [twoCardsJson, 'pago em dois cartões de crédito (R$ 200,00 à vista + R$ 170,00 em 3x).'],
  ])('confirmado em $method: diz como foi pago', async (order, how) => {
    await open({ ...order, boleto: null, status: 'paid' });
    const receipt = root.querySelector('pm-pixel-frame')?.textContent.replace(/\s+/g, ' ');
    expect(receipt).toContain(how);
  });

  it('pagamento confirmado: valor, forma de pagamento e recibo em texto claro', async () => {
    await open({
      ...orderJson,
      status: 'paid',
      pix: null,
      method: 'credit_card',
      installments: 3,
    });
    const receipt = root.querySelector('pm-pixel-frame')?.textContent.replace(/\s+/g, ' ');
    expect(receipt).toContain('Pagamento confirmado');
    expect(receipt).toContain('R$ 370,00, pago no cartão de crédito em 3x sem juros.');
    expect(receipt).toContain('O recibo é enviado para o seu e-mail.');
    expect(root.textContent).not.toMatch(/nota fiscal/i);
  });

  it('sem recado, a confirmação não fala de mural nem leva a ele', async () => {
    await open({ ...orderJson, ...NO_MESSAGE, status: 'paid', pix: null });
    expect(root.textContent).toContain('R$\u00a0320,00');
    expect(root.textContent).not.toMatch(/mural|recado|hall da fama/i);
    expect(root.querySelector('a[href="/#mural"]')).toBeNull();
  });

  it.each([
    ['common', 'Seu recado já está no mural dos noivos.'],
    ['gold', 'Seu recado já está no Hall da Fama do mural, com destaque dourado.'],
    ['legendary', 'Seu recado já está no Hall da Fama do mural, no Modo Lendário.'],
  ])('com recado %s, a confirmação diz onde ele está', async (tier, note) => {
    await open({ ...orderJson, status: 'paid', pix: null, immortal_tier: tier });
    expect(root.textContent).toContain(note);
    expect(root.querySelector('a[href="/#mural"]')).not.toBeNull();
  });

  it('pedido pago já visto: sem fanfarra e sem mexer na Mochila nova', async () => {
    const fanfare = vi.spyOn(TestBed.inject(SilentAudio), 'play');
    TestBed.inject(MochilaStore).put('sofa-soneca', cents(32_000));
    await open({ ...orderJson, status: 'paid', pix: null });
    expect(root.textContent).toContain('Level Up!');
    expect(fanfare).not.toHaveBeenCalledWith('level-up');
    expect(TestBed.inject(MochilaStore).count()).toBe(1);
  });

  it('vindo do checkout, o foco vai para o título; recarregando, não', async () => {
    await open(orderJson);
    expect(document.activeElement).toBe(document.body);
    fixture.destroy();

    TestBed.inject(Router).navigated = true;
    create();
    http.expectOne(ORDER_URL).flush(orderJson);
    await settle();
    expect(document.activeElement).toBe(root.querySelector('h1'));
    expect(document.activeElement?.textContent).toContain('Aguardando pagamento via Pix');
  });

  it.each([true, false])(
    'dois cartões desfeitos com a tela aberta: o foco vai para o resultado (navegou: %s)',
    async (navigated) => {
      TestBed.inject(Router).navigated = navigated;
      await open(twoCardsJson);
      expect(document.activeElement).toBe(navigated ? root.querySelector('h1') : document.body);

      stream?.emitStatus('declined');
      await settle();
      http.expectOne(ORDER_URL).flush({ ...twoCardsJson, status: 'declined' });
      await settle();
      expect(title()).toBe('Pagamento não autorizado');
      expect(document.activeElement).toBe(root.querySelector('h1'));
    },
  );

  it('quem abre um pedido já encerrado não tem o foco movido', async () => {
    await open({ ...twoCardsJson, status: 'declined' });
    expect(title()).toBe('Pagamento não autorizado');
    expect(document.activeElement).toBe(document.body);
  });

  it.each(['pix', 'pix_automatic', 'boleto'])(
    '%s sem código: depois de um minuto oferece voltar à Mochila',
    async (method) => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
      TestBed.inject(ActiveOrderStore).track(ORDER_ID, WITHOUT_MESSAGE);
      create();
      http.expectOne(ORDER_URL).flush({ ...orderJson, method, pix: null });
      await vi.advanceTimersByTimeAsync(0);
      TestBed.tick();
      stream?.emitStatus('pending');
      expect(root.textContent).toContain('aparecerá aqui em instantes');
      expect(jokesIn(root.textContent)).toEqual([]);

      await vi.advanceTimersByTimeAsync(LATE_CODE_MS);
      TestBed.tick();
      expect(root.textContent).not.toContain('em instantes');
      expect(jokesIn(root.textContent)).toEqual([]);
      button('Voltar à Mochila').click();
      expect(navigate).toHaveBeenCalledWith(['/mochila']);
      expect(TestBed.inject(ActiveOrderStore).id()).toBeNull();
    },
  );

  it('simula o pagamento só no sandbox', async () => {
    await open(orderJson);
    button('Simular pagamento').click();
    http.expectOne(`/api/dev/orders/${ORDER_ID}/confirm`).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await settle();
    http.expectOne(ORDER_URL).flush({ ...orderJson, status: 'paid', pix: null });
    await settle();
    expect(root.textContent).toContain('Level Up!');
  });

  it('se a simulação falha, avisa com texto próprio', async () => {
    await open(orderJson);
    button('Simular pagamento').click();
    http
      .expectOne(`/api/dev/orders/${ORDER_ID}/confirm`)
      .flush(problemJson('internal', 500), { status: 500, statusText: 'Erro' });
    await settle();
    const alert = root.querySelector('[role=alert]')?.textContent;
    expect(alert).toBe('Não foi possível simular o pagamento. Tente novamente.');
  });

  it('fora do sandbox não há botão de simular', async () => {
    await open(orderJson, false);
    expect(root.textContent).not.toContain('Simular');
  });

  it('cartão pendente avisa para não pagar de novo', async () => {
    await open({ ...orderJson, method: 'credit_card', pix: null });
    expect(title()).toBe('Processando pagamento no cartão');
    expect(root.textContent).toContain('Não é necessário realizar um novo pagamento');
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it('consulta que falha: avisa em texto próprio, sem o do servidor, e segue tentando', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const joke = { detail: 'O caixa da lojinha está fora do ar.' };
    create();
    http
      .expectOne(ORDER_URL)
      .flush(problemJson('internal', 500, joke), { status: 500, statusText: 'Erro' });
    await vi.advanceTimersByTimeAsync(0);
    TestBed.tick();
    expect(title()).toBe('Acompanhamento do pedido');
    expect(root.textContent).toContain('Tentaremos novamente em instantes');
    expect(jokesIn(root.textContent)).toEqual([]);

    stream?.fail();
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    http.expectOne(ORDER_URL).flush(orderJson);
    await vi.advanceTimersByTimeAsync(0);
    TestBed.tick();
    expect(title()).toBe('Aguardando pagamento via Pix');
    expect(root.textContent).not.toContain('Tentaremos novamente');
  });

  it('resposta que a tela não entende: não pede outro pagamento e deixa tentar de novo', async () => {
    await open({ ...orderJson, status: 'inventado' });
    expect(root.querySelector('[role=alert]')?.textContent).toContain('não pague novamente');
    button('Tentar novamente').click();
    http.expectOne(ORDER_URL).flush(orderJson);
    await settle();
    expect(title()).toBe('Aguardando pagamento via Pix');
  });

  it.each([
    ['declined', 'credit_card', 'Pagamento não autorizado', '/mochila'],
    ['expired', 'pix', 'Prazo do Pix expirado', '/mochila'],
    ['expired', 'credit_card', 'Pagamento não confirmado', '/mochila'],
    ['declined', 'two_cards', 'Pagamento não autorizado', '/mochila'],
    ['expired', 'two_cards', 'Pagamento não confirmado', '/mochila'],
    ['expired', 'boleto', 'Boleto vencido', '/mochila'],
    ['refunded', 'pix', 'Pagamento estornado', '/#lojinha'],
    ['refunded', 'boleto', 'Pagamento estornado', '/#lojinha'],
    ['refunded', 'two_cards', 'Pagamento estornado', '/#lojinha'],
  ])('%s, %s: explica e mostra a saída', async (status, method, expected, href) => {
    TestBed.inject(ActiveOrderStore).track(ORDER_ID, WITHOUT_MESSAGE);
    await open({ ...orderJson, status, method, pix: null });
    expect(title()).toBe(expected);
    const ending = root.querySelector('[data-testid=order-ending]');
    if (status === 'expired') {
      expect(ending?.textContent.includes('código')).toBe(method === 'pix');
      if (method === 'pix') {
        expect(ending?.textContent).toContain('Não pague mais este código');
        expect(ending?.textContent).toContain('Se você já pagou, não pague de novo');
        expect(ending?.textContent).not.toMatch(/nada foi cobrado/i);
      }
    }
    expect(ending?.querySelector('a')?.getAttribute('href')).toBe(href);
    expect(jokesIn(ending?.textContent ?? '')).toEqual([]);
    expect(TestBed.inject(ActiveOrderStore).id()).toBeNull();
  });

  it.each([
    ['declined', 'two_cards', 'nada ficou cobrado em nenhum dos dois'],
    [
      'declined',
      'two_cards',
      'se aparecer uma reserva no extrato, o banco a desfaz em alguns dias',
    ],
    ['expired', 'boleto', 'Se você já pagou, não pague de novo: a confirmação chega em até 3 dias'],
    ['expired', 'boleto', 'o banco ainda pode aceitar este boleto por alguns dias'],
    ['expired', 'boleto', 'Se fizer um novo pedido, não pague este boleto.'],
    ['refunded', 'boleto', 'O valor foi devolvido para a conta que você informou.'],
    ['refunded', 'two_cards', 'O valor de cada cartão foi devolvido no próprio cartão'],
  ])('%s, %s: %s', async (status, method, text) => {
    await open({ ...orderJson, status, method, pix: null });
    expect(root.querySelector('[data-testid=order-ending]')?.textContent).toContain(text);
  });

  it('pago: leva ao pedido de devolução com o código e, depois de pedir, mostra a situação', async () => {
    const paid = { ...orderJson, status: 'paid', pix: null, paid_at: '2027-01-01T00:01:00Z' };
    await open(paid);
    expect(button('Pedir devolução').getAttribute('href')).toBe(`/devolucao#${ORDER_ID}`);
    fixture.destroy();

    create();
    const refund = { state: 'in_progress', requested_at: '2027-01-02T12:00:00Z' };
    http.expectOne(ORDER_URL).flush({ ...paid, refund });
    await settle();
    expect(root.querySelector('[data-testid=refund-notice]')?.textContent).toContain(
      'Estorno em andamento',
    );
    expect(root.textContent).not.toContain('Pedir devolução');
  });

  it('estorno só fala do recado quando havia um', async () => {
    await open({ ...orderJson, status: 'refunded', pix: null });
    expect(root.textContent).toContain('O recado deste pedido foi removido do mural.');
    fixture.destroy();

    create();
    http.expectOne(ORDER_URL).flush({ ...orderJson, ...NO_MESSAGE, status: 'refunded', pix: null });
    await settle();
    expect(title()).toBe('Pagamento estornado');
    expect(root.textContent).not.toMatch(/recado|mural/i);
  });

  it('pedido de outro navegador: mensagem clara e o marcador some', async () => {
    TestBed.inject(ActiveOrderStore).track(ORDER_ID, WITHOUT_MESSAGE);
    create();
    http
      .expectOne(ORDER_URL)
      .flush(problemJson('not-found', 404), { status: 404, statusText: 'Erro' });
    await settle();
    expect(title()).toBe('Pedido não encontrado');
    expect(jokesIn(root.textContent)).toEqual([]);
    expect(TestBed.inject(ActiveOrderStore).id()).toBeNull();
  });

  it.each(['pending', 'paid'] as const)(
    'pedido do quadro (%s) vai para a tela dele sem erro nem mexer no pedido ativo, e o voltar não cai aqui',
    async (status) => {
      TestBed.inject(MochilaStore).put('sofa-soneca', cents(32_000));
      TestBed.inject(ActiveOrderStore).track(ORDER_ID, WITHOUT_MESSAGE);
      const quadroPage = Promise.withResolvers<typeof Blank>();
      TestBed.inject(Router).resetConfig([
        { path: 'pedido/:id', component: OrderStatus },
        { path: 'quadro/pedido/:id', loadComponent: () => quadroPage.promise },
        { path: '**', component: Blank },
      ]);
      const harness = await RouterTestingHarness.create('/mochila');
      fixture = harness.fixture;
      root = harness.fixture.nativeElement as HTMLElement;
      await harness.navigateByUrl(`/pedido/${ORDER_ID}`);
      http.expectOne('/api/catalog').flush(catalogJson);
      http.expectOne(ORDER_URL).flush({
        ...quadroOrderJson,
        status,
        pix: status === 'paid' ? null : quadroOrderJson.pix,
      });
      await settle();

      // Enquanto a outra tela carrega, não pisca erro nem mostra a tela da lojinha.
      expect(title()).toBe('Acompanhamento do pedido');
      expect(root.querySelector('[role=alert]')).toBeNull();
      expect(root.textContent).not.toContain('Level Up');

      quadroPage.resolve(Blank);
      await settle();
      const location = TestBed.inject(Location);
      expect(location.path()).toBe(`/quadro/pedido/${ORDER_ID}`);
      expect(TestBed.inject(ActiveOrderStore).id()).toBe(ORDER_ID);
      expect(TestBed.inject(MochilaStore).count()).toBe(1);
      location.back();
      expect(location.path()).toBe('/mochila');
    },
  );

  describe('Pix Automático', () => {
    it('pendente: mostra QR Code com valor da 1ª parcela e resumo do plano mensal', async () => {
      await open(pixAutoPendingJson);
      expect(title()).toBe('Aguardando 1ª parcela do Pix Automático');
      expect(root.querySelector('.value-label')?.textContent.trim()).toBe('1ª parcela agora');
      expect(root.querySelector('.value')?.textContent.trim()).toBe('R$\u00a0123,34');
      const schedule = root
        .querySelector('[data-testid=pix-auto-schedule]')
        ?.textContent.replace(/\s+/g, ' ');
      expect(schedule).toContain('Parcela 1 de 3 agora (R$ 123,34)');
      expect(schedule).toContain('2 parcelas mensais de R$ 123,33 até 01/03/2027');
      expect(schedule).toContain('Cancele quando quiser no aplicativo do seu banco');
      expect(jokesIn(root.textContent)).toEqual([]);
    });

    it('pago e ativo: mostra Level Up, progresso, próximo débito e tabela de parcelas', async () => {
      await open(pixAutoPaidJson);
      expect(title()).toContain('Pagamento confirmado! Level Up!');
      expect(root.querySelector('pm-pixel-frame')?.textContent.replace(/\s+/g, ' ')).toContain(
        'em 3x sem juros no Pix Automático.',
      );
      const plan = root.querySelector('[data-testid=pix-auto-plan]');
      expect(plan?.querySelector('[data-testid=pix-auto-status]')?.textContent.trim()).toBe(
        'Débito automático ativo',
      );
      expect(
        plan?.querySelector('[data-testid=pix-auto-progress]')?.textContent.replace(/\s+/g, ' '),
      ).toContain('1 de 3 parcelas pagas (R$ 123,34 de R$ 370,00)');
      expect(plan?.querySelector('[data-testid=pix-auto-next-due]')?.textContent).toContain(
        '01/02/2027',
      );
      expect(plan?.textContent).toContain('cancelar as próximas parcelas a qualquer momento');
      const rows = Array.from(plan?.querySelectorAll('tbody tr') ?? [], (row) =>
        Array.from(row.children, (cell) => cell.textContent.replace(/\s+/g, ' ').trim()),
      );
      expect(rows).toEqual([
        ['1/3', '01/01/2027', 'R$ 123,34', 'Paga'],
        ['2/3', '01/02/2027', 'R$ 123,33', 'Agendada'],
        ['3/3', '01/03/2027', 'R$ 123,33', 'Agendada'],
      ]);
      expect(jokesIn(plan?.textContent ?? '')).toEqual([]);
    });

    it.each([
      ['created', 'Aguardando ativação pelo banco', false],
      ['expired', 'Débito automático encerrado', true],
      ['cancelled', 'Débito automático cancelado', true],
      ['refused', 'Autorização não ativada pelo banco', true],
    ] as const)(
      'pago com autorização %s: mostra "%s" e tranquiliza quando encerrada sem novas cobranças',
      async (status, label, stopped) => {
        await open({
          ...pixAutoPaidJson,
          pix_automatic: pixAutomaticPlanJson({
            status,
            next_due_date: null,
            installments: [
              {
                number: 1,
                amount: '123.34',
                due_date: '2027-01-01',
                status: 'paid',
                paid_at: '2027-01-01T00:05:00Z',
              },
              {
                number: 2,
                amount: '123.33',
                due_date: '2027-02-01',
                status: status === 'expired' ? 'refunded' : 'created',
                paid_at: null,
              },
              {
                number: 3,
                amount: '123.33',
                due_date: '2027-03-01',
                status: status === 'refused' ? 'refused' : 'cancelled',
                paid_at: null,
              },
            ],
          }),
        });
        const plan = root.querySelector('[data-testid=pix-auto-plan]');
        expect(plan?.querySelector('[data-testid=pix-auto-status]')?.textContent.trim()).toBe(
          label,
        );
        expect(plan?.querySelector('[data-testid=pix-auto-stopped]') !== null).toBe(stopped);
        // O acompanhamento termina no pedido pago: a tela não vê a ativação chegar.
        expect(plan?.textContent.includes('Recarregue esta página')).toBe(status === 'created');
        expect(plan?.textContent).toContain(status === 'expired' ? 'Estornada' : 'Em cobrança');
        expect(plan?.textContent).toContain(status === 'refused' ? 'Recusada' : 'Cancelada');
        expect(jokesIn(plan?.textContent ?? '')).toEqual([]);
      },
    );

    it('ativo, mas sem parcela por debitar: não oferece cancelar as próximas', async () => {
      const plan = pixAutomaticPlanJson({ next_due_date: null });
      const [first, second, third] = plan['installments'] as readonly object[];
      await open({
        ...pixAutoPaidJson,
        pix_automatic: {
          ...plan,
          installments: [first, { ...second, status: 'refused' }, { ...third, status: 'refused' }],
        },
      });
      const text = root.querySelector('[data-testid=pix-auto-plan]')?.textContent ?? '';
      expect(text).toContain('Recusada');
      expect(text).not.toContain('cancelar as próximas parcelas');
    });

    it('autorização cancelada antes da 1ª parcela: não diz que o QR Code expirou', async () => {
      await open({
        ...pixAutoPendingJson,
        status: 'expired',
        pix: null,
        pix_automatic: pixAutomaticPlanJson({
          status: 'cancelled',
          installments_paid: 0,
          paid_amount: '0.00',
          next_due_date: null,
        }),
      });
      expect(title()).toBe('Pix Automático cancelado');
      const text = root.querySelector('[data-testid=order-ending]')?.textContent ?? '';
      expect(text).toContain('nenhuma parcela será debitada');
      expect(text).toContain('Se você já pagou, não pague de novo');
      expect(jokesIn(text)).toEqual([]);
    });

    it('expirado e estornado: mensagens claras, sem cobrança indevida e sem humor', async () => {
      await open({ ...pixAutoPendingJson, status: 'expired', pix: null });
      expect(title()).toBe('Prazo do Pix Automático expirado');
      const expired = root.querySelector('[data-testid=order-ending]')?.textContent ?? '';
      expect(expired).toContain('Não recebemos o pagamento da 1ª parcela dentro do prazo');
      // A confirmação pode chegar depois do vencimento, como no Pix comum.
      expect(expired).toContain('Se você já pagou, não pague de novo');
      expect(expired).toContain('nenhuma parcela será debitada');
      expect(expired).toContain('Mochila');
      expect(jokesIn(expired)).toEqual([]);
      fixture.destroy();

      create();
      http.expectOne(ORDER_URL).flush({
        ...pixAutoPaidJson,
        status: 'refunded',
        pix_automatic: pixAutomaticPlanJson({
          status: 'cancelled',
          next_due_date: null,
          installments: [
            {
              number: 1,
              amount: '123.34',
              due_date: '2027-01-01',
              status: 'refunded',
              paid_at: '2027-01-01T00:05:00Z',
            },
          ],
        }),
      });
      await settle();
      expect(title()).toBe('Pagamento estornado');
      expect(root.querySelector('[data-testid=order-ending]')?.textContent).toContain(
        'O valor pago por Pix Automático voltou para a conta que fez o pagamento.',
      );
    });
  });
});

describe('texto do boleto', () => {
  it('fora do tamanho do boleto bancário, a linha digitável fica como veio', () => {
    expect(groupDigitableLine('8'.repeat(48))).toBe('8'.repeat(48));
  });

  it.each([
    ['2027-01-05T02:59:00Z', false],
    ['2027-01-05T03:00:00Z', true],
  ])('vencimento em 04/01, às %s: vencido é %s', (now, expected) => {
    expect(isOverdue('2027-01-04', Date.parse(now))).toBe(expected);
  });
});

describe('pixDeadline', () => {
  const now = Date.parse('2026-12-22T15:00:00Z');

  it.each([
    ['2026-12-23T02:59:00Z', 'hoje, às 23:59'],
    ['2026-12-23T03:00:00Z', 'amanhã (23/12), às 00:00'],
    ['2026-12-30T12:00:00Z', '30/12, às 09:00'],
    ['2026-12-22T15:00:00Z', null],
  ])('%s: %s', (expiresAt, text) => {
    expect(pixDeadline(expiresAt, now)).toBe(text);
  });
});
