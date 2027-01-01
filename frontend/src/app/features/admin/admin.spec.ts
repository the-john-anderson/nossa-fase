import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
  type TestRequest,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideAudio } from '../../core/audio/provide-audio';
import {
  MURAL_ID,
  muralEntryJson,
  ORDER_ID,
  pixAutomaticPlanJson,
  problemJson,
} from '../../testing/fixtures';
import { Admin } from './admin';

const XSS = '<img src=x onerror="window.pwned=1">';
const summaryJson = {
  paid_total: '1370.00',
  received_total: '1370.00',
  gifts_total: '1320.00',
  immortal_total: '50.00',
  paid_orders: 3,
  pending_orders: 1,
  refunded_orders: 0,
  open_refunds: 0,
  items: [
    { item_id: 'kit-ifood', name: 'Kit Emergência', total: '40.00', contributions: 1 },
    { item_id: 'sofa-soneca', name: 'Sofá', total: '1280.00', contributions: 2 },
  ],
};
const adminOrderJson = {
  id: ORDER_ID,
  status: 'paid',
  origin: 'shop',
  frame_name: null,
  nickname: XSS,
  payer_name: 'Maria Convidada',
  payer_email: 'maria@example.com',
  message: XSS,
  immortal_tier: 'gold',
  total: '370.00',
  method: 'credit_card',
  installments: 3,
  lines: [{ item_id: 'sofa-soneca', name: 'Sofá', amount: '320.00', percent: '12.50' }],
  created_at: '2027-01-01T12:00:00Z',
  paid_at: null,
  privacy_version: '2026-12-24',
  privacy_accepted_at: '2027-01-01T12:00:00Z',
  anonymized_at: null,
  cards: [],
  pix_automatic: null,
  charge_ids: ['pay_1'],
  refund: null,
};
const pixAutoOrderJson = {
  ...adminOrderJson,
  method: 'pix_automatic',
  installments: 3,
  pix_automatic: pixAutomaticPlanJson(),
};
const twoCardsOrderJson = {
  ...adminOrderJson,
  method: 'two_cards',
  installments: 1,
  cards: [
    { amount: '200.00', installments: 1 },
    { amount: '170.00', installments: 3 },
  ],
  charge_ids: ['pay_1', 'ins_2'],
};
const erasedOrderJson = {
  ...adminOrderJson,
  nickname: null,
  payer_name: null,
  payer_email: null,
  message: null,
  anonymized_at: '2027-06-01T15:00:00Z',
};
const coupleMeJson = { email: 'john@example.com', role: 'couple' };
const plannerMeJson = { email: 'cerimonialista@example.com', role: 'planner' };
const buyerJson = {
  id: ORDER_ID,
  email: 'maria@example.com',
  full_name: 'Maria Convidada',
  phone: '21999998888',
  has_paid_order: true,
  orders_count: 2,
  last_order_status: 'paid',
  last_order_at: '2027-01-01T12:00:00Z',
  linked_family_id: null,
};
/** Presente do Quadro dos Apoiadores: um valor só, sem itens, recado nem apelido. */
const quadroOrderJson = {
  ...adminOrderJson,
  origin: 'quadro',
  frame_name: 'Tio Carlos e Tia Ana',
  nickname: null,
  message: null,
  immortal_tier: 'none',
  lines: [],
};
const entryJson = { ...muralEntryJson, hidden: false, order_id: ORDER_ID };
const rsvpRoundJson = {
  id: '01980000-0000-7000-8000-000000000001',
  name: 'Rodada 1',
  sort_order: 1,
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};
const eventSettingsJson = {
  target_capacity: 150,
  weight_adult: '1.00',
  weight_child: '0.50',
  weight_baby: '0.00',
  age_label_baby: 'Bebê (0 a 5 anos)',
  age_label_child: 'Criança (6 a 10 anos)',
  age_label_adult: 'Adulto (11+ anos)',
  updated_at: '2026-01-01T00:00:00Z',
};
const guestSummaryJson = {
  target_capacity: 150,
  buffet_confirmed_slots: '2.50',
  buffet_pending_slots: '1.00',
  buffet_committed_slots: '3.50',
  buffet_remaining_slots: '146.50',
  physical_confirmed: 3,
  physical_pending: 1,
  physical_declined: 0,
  physical_total: 4,
  adult: { confirmed: 2, pending: 1, declined: 0 },
  child: { confirmed: 1, pending: 0, declined: 0 },
  baby: { confirmed: 0, pending: 0, declined: 0 },
  awaiting_reconfirmation: 0,
  waitlist_families: 1,
  waitlist_people: 2,
  active_round: rsvpRoundJson,
};
const guestFamilyJson = {
  id: ORDER_ID,
  invite_code: 'K7M2P9Q4',
  label: 'Família Silva',
  list_status: 'invited',
  priority: 1,
  group_name: 'Amigos',
  max_slots: 3,
  internal_notes: null,
  promoted_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  members: [
    {
      id: MURAL_ID,
      family_id: ORDER_ID,
      full_name: 'Ana Silva',
      phone: '21999991111',
      age_bracket: 'adult',
      is_head: true,
      added_by: 'admin',
      rsvp_status: 'confirmed',
      last_confirmed_round_id: rsvpRoundJson.id,
      last_responded_at: '2026-12-01T12:00:00Z',
      dietary_restrictions: null,
      whatsapp_opt_out: false,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    },
  ],
};

describe('Admin', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<Admin>;
  let root: HTMLElement;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  async function flush(url: string, body: object, status = 200): Promise<void> {
    const request: TestRequest = http.expectOne(url);
    request.flush(body, { status, statusText: String(status) });
    await settle();
  }

  async function enterAsCouple(): Promise<void> {
    await flush('/api/admin/auth/me', coupleMeJson);
  }

  async function click(text: string): Promise<void> {
    const found = Array.from(root.querySelectorAll('button')).find((element) =>
      element.textContent.includes(text),
    );
    if (!found) {
      throw new Error(`Não achei "${text}"`);
    }
    found.click();
    await fixture.whenStable();
  }

  async function type(selector: string, value: string): Promise<void> {
    const input = root.querySelector<HTMLInputElement>(selector);
    if (!input) {
      throw new Error(`Não achei "${selector}"`);
    }
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await fixture.whenStable();
  }

  async function openView(label: string, url: string, body: object): Promise<void> {
    await enterAsCouple();
    await flush('/api/admin/summary', summaryJson);
    await click(label);
    await flush(url, body);
  }

  const muralUrl = '/api/admin/mural?limit=25';
  const isHidden = (): boolean => root.querySelector('[data-entry].hidden-entry') !== null;
  /** O que a lista de contribuições mostra em uma coluna, de cima para baixo. */
  const column = (label: string): readonly string[] =>
    Array.from(root.querySelectorAll(`.summary [data-label="${label}"]`), (cell) =>
      cell.textContent.trim(),
    );

  beforeEach(async () => {
    HTMLDialogElement.prototype.showModal = function (): void {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function (): void {
      this.open = false;
      this.dispatchEvent(new Event('close'));
    };
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting(), provideAudio()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Admin);
    root = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  afterEach(() => {
    http.verify();
  });

  it('mostra os totais e os presentes do maior para o menor', async () => {
    await enterAsCouple();
    await flush('/api/admin/summary', summaryJson);
    expect(root.textContent).toContain('R$\u00a01.370,00');
    expect(root.querySelector('[data-testid=received-total]')).toBeNull();
    const rows = Array.from(root.querySelectorAll('tbody tr'), (row) => row.textContent);
    expect(rows[0]).toContain('Sofá');
    expect(rows[0]).toContain('R$\u00a01.280,00');
    expect(rows[1]).toContain('Kit Emergência');
    expect(root.querySelector<HTMLElement>('.bar')?.style.width).toBe('100%');
    expect(root.querySelector('[data-testid=admin-session-bar]')?.textContent).toContain(
      'john@example.com',
    );
    expect(root.querySelector('[data-testid=admin-logout]')?.textContent).toContain('Sair');
  });

  it('mostra "Recebido até agora" quando há parcelas futuras do Pix Automático', async () => {
    await enterAsCouple();
    await flush('/api/admin/summary', { ...summaryJson, received_total: '1123.34' });
    const received = root.querySelector('[data-testid=received-total]')?.textContent ?? '';
    expect(received).toContain('Recebido até agora');
    expect(received).toContain('R$\u00a01.123,34');
    expect(received).toContain('Pix Automático');
  });

  it('só com presentes do quadro, os totais contam e a tabela diz que é só da lojinha', async () => {
    await flush('/api/admin/auth/me', coupleMeJson);
    await flush('/api/admin/summary', {
      ...summaryJson,
      paid_total: '100.00',
      received_total: '100.00',
      gifts_total: '100.00',
      immortal_total: '0.00',
      paid_orders: 1,
      items: [],
    });
    expect(root.textContent).toContain('R$\u00a0100,00');
    expect(root.querySelector('table')).toBeNull();
    const items = root.querySelector('[aria-labelledby="itens-titulo"]')?.textContent;
    expect(items).toContain('Os do Quadro dos Apoiadores entram nos totais acima.');
    expect(items).toContain('Nenhum presente da lojinha confirmado ainda.');
  });

  it('sem sessão, pede e-mail e código de 6 dígitos e deixa sair depois', async () => {
    await flush('/api/admin/auth/me', problemJson('unauthorized', 401), 401);
    expect(root.querySelector('[data-testid=admin-login]')).not.toBeNull();
    http.expectNone('/api/admin/summary');

    await type('[data-testid=admin-email]', 'john@example.com');
    await click('Enviar código');
    const asked = http.expectOne({ method: 'POST', url: '/api/admin/auth/request-code' });
    expect(asked.request.body).toEqual({ email: 'john@example.com' });
    asked.flush({ received: true }, { status: 202, statusText: 'Accepted' });
    await settle();

    expect(root.querySelector('[data-testid=admin-login-status]')?.textContent).toContain(
      'código de 6 dígitos',
    );
    const codeField = root.querySelector<HTMLInputElement>('[data-testid=admin-code]');
    expect(codeField?.getAttribute('autocomplete')).toBe('one-time-code');
    expect(codeField?.getAttribute('inputmode')).toBe('numeric');

    await type('[data-testid=admin-code]', '123456');
    await click('Entrar');
    const verified = http.expectOne({ method: 'POST', url: '/api/admin/auth/verify-code' });
    expect(verified.request.body).toEqual({ email: 'john@example.com', code: '123456' });
    verified.flush(coupleMeJson);
    await settle();
    await flush('/api/admin/summary', summaryJson);
    expect(root.textContent).toContain('R$\u00a01.370,00');

    await click('Sair');
    http
      .expectOne({ method: 'POST', url: '/api/admin/auth/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(root.querySelector('[data-testid=admin-login]')).not.toBeNull();
  });

  it('se a saída falha, mantém a sessão, avisa e deixa tentar de novo', async () => {
    await enterAsCouple();
    await flush('/api/admin/summary', summaryJson);
    const alert = (): Element | null => root.querySelector('[data-testid=admin-logout-error]');

    await click('Sair');
    http.expectOne('/api/admin/auth/logout').error(new ProgressEvent('error'));
    await settle();
    expect(alert()?.getAttribute('role')).toBe('alert');
    expect(alert()?.textContent).toContain('Você ainda não saiu');
    expect(alert()?.textContent).toContain('Sem resposta do servidor');
    expect(root.querySelector('[data-testid=admin-login]')).toBeNull();
    expect(root.querySelector('[data-testid=admin-session-bar]')).not.toBeNull();

    await click('Sair');
    expect(alert()).toBeNull();
    await flush('/api/admin/auth/logout', problemJson('rate-limited', 429), 429);
    expect(alert()?.textContent).toContain('Detalhe de rate-limited.');
    expect(root.querySelector('[data-testid=admin-login]')).toBeNull();

    await click('Sair');
    http.expectOne('/api/admin/auth/logout').flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(alert()).toBeNull();
    expect(root.querySelector('[data-testid=admin-login]')).not.toBeNull();
  });

  it('cerimonialista entra direto em Convidados sem carregar dados financeiros nem abas dos noivos', async () => {
    await flush('/api/admin/auth/me', plannerMeJson);
    http.expectNone('/api/admin/summary');
    http.expectOne('/api/admin/guests/summary').flush(guestSummaryJson);
    http.expectOne('/api/admin/guests/families?list_status=invited').flush({
      families: [guestFamilyJson],
      active_round: rsvpRoundJson,
      settings: eventSettingsJson,
    });
    http.expectOne('/api/admin/rsvp-rounds').flush({ rounds: [rsvpRoundJson] });
    await settle();

    expect(root.querySelector('h1')?.textContent).toContain('Painel da cerimonialista');
    expect(root.querySelector('[data-testid=admin-guests]')).not.toBeNull();
    expect(root.querySelector('[data-testid=guests-dual-counters]')?.textContent).toContain(
      '3.50 / 150',
    );
    expect(root.querySelector('[data-testid=admin-session-bar]')?.textContent).toContain(
      'Cerimonialista',
    );
    expect(root.querySelector('[data-testid=admin-logout]')).not.toBeNull();
    expect(root.querySelector('nav')?.textContent).not.toContain('Resumo');
    expect(root.querySelector('nav')?.textContent).not.toContain('Compradores');
    expect(root.querySelector('nav')?.textContent).toContain('WhatsApp');
    expect(root.querySelector('nav')?.textContent).toContain('Check-in');
  });

  it('sessão expirada no resumo oferece recarregar para entrar de novo', async () => {
    await enterAsCouple();
    await flush('/api/admin/summary', problemJson('unauthorized', 401), 401);
    const alert = root.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('código de 6 dígitos');
    expect(alert?.textContent).toContain('Detalhe de unauthorized.');
    const link = alert?.querySelector('a');
    expect(link?.getAttribute('href')).toBe('/admin');
  });

  it('em outra falha, tenta de novo sem sair da página', async () => {
    await enterAsCouple();
    await flush('/api/admin/summary', problemJson('internal', 500), 500);
    expect(root.textContent).toContain('req-1');
    await click('Tentar de novo');
    await flush('/api/admin/summary', summaryJson);
    expect(root.querySelector('[role="alert"]')).toBeNull();
  });

  it('lista as contribuições, abre os detalhes como texto e pagina', async () => {
    await openView('Contribuições', '/api/admin/orders?limit=25', {
      orders: [adminOrderJson],
      next_before: ORDER_ID,
    });
    expect(root.textContent).toContain('Cartão em 3x');
    expect(root.textContent).not.toContain('maria@example.com');
    await click('Detalhes');
    expect(root.querySelector('[aria-expanded="true"]')).not.toBeNull();
    expect(root.textContent).toContain('maria@example.com');
    expect(root.textContent).toContain('12,5%');
    expect(root.querySelector('.message')?.textContent).toBe(XSS);
    expect(root.querySelector('img[src="x"]')).toBeNull();
    await click('Fechar');
    expect(root.textContent).not.toContain('maria@example.com');

    await click('Carregar mais');
    await flush(`/api/admin/orders?before=${ORDER_ID}&limit=25`, {
      orders: [
        {
          ...adminOrderJson,
          id: MURAL_ID,
          nickname: 'Zé',
          method: 'pix',
          installments: 1,
          message: null,
        },
      ],
      next_before: null,
    });
    expect(root.querySelectorAll('tr.summary')).toHaveLength(2);
    expect(root.textContent).toContain('Pix');
    expect(root.textContent).not.toContain('Carregar mais');
  });

  it('mostra as novas formas de pagamento, a divisão dos cartões e os códigos', async () => {
    await openView('Contribuições', '/api/admin/orders?limit=25', {
      orders: [
        twoCardsOrderJson,
        { ...adminOrderJson, id: MURAL_ID, method: 'boleto', installments: 1, charge_ids: [] },
      ],
      next_before: null,
    });
    const labels = Array.from(root.querySelectorAll('[data-label=Pagamento]'), (cell) =>
      cell.textContent.trim(),
    );
    expect(labels).toEqual(['Dois cartões', 'Boleto']);

    await click('Detalhes');
    const details = root.querySelector('tr.details');
    expect(details?.textContent.replace(/\s+/g, ' ')).toContain(
      'R$ 200,00 à vista + R$ 170,00 em 3x',
    );
    expect(details?.textContent).toContain('Cobranças no Asaas');
    const codes = Array.from(
      details?.querySelectorAll('[data-testid=charge-ids] span') ?? [],
      (span) => span.textContent,
    );
    expect(codes).toEqual(['pay_1', 'ins_2']);

    await click('Fechar');
    root.querySelector<HTMLButtonElement>(`[data-order="${MURAL_ID}"] .toggle button`)?.click();
    await fixture.whenStable();
    expect(root.querySelector('tr.details')?.textContent).not.toMatch(/Asaas|cada cartão/);
  });

  it('mostra o aceite e os pedidos sem recado, sem apelido e com os dados já apagados', async () => {
    const [noMessageId, noNicknameId, erasedId] = ['a', 'b', 'c'].map(
      (digit) => `0198c5e2-0000-7000-8000-${digit.repeat(12)}`,
    );
    await openView('Contribuições', '/api/admin/orders?limit=25', {
      orders: [
        {
          ...adminOrderJson,
          id: noMessageId,
          nickname: null,
          message: null,
          immortal_tier: 'none',
          payer_name: 'Carlos Sem Recado',
          privacy_version: null,
          privacy_accepted_at: null,
        },
        {
          ...adminOrderJson,
          id: noNicknameId,
          nickname: null,
          payer_name: 'Ana Sem Apelido',
          immortal_tier: 'common',
        },
        { ...erasedOrderJson, id: erasedId },
      ],
      next_before: null,
    });
    const open = async (id: string | undefined): Promise<Element | null> => {
      const row = root.querySelector(`[data-order="${id ?? ''}"]`);
      row?.querySelector<HTMLButtonElement>('.toggle button')?.click();
      await fixture.whenStable();
      return row;
    };
    const acceptance = (row: Element | null): string | undefined =>
      row?.querySelector('[data-testid="privacy-acceptance"]')?.textContent.trim();

    const noMessage = await open(noMessageId);
    expect(noMessage?.querySelector('th')?.textContent).toContain('Carlos Sem Recado');
    expect(noMessage?.querySelector('th')?.textContent).toContain('Sem recado');
    expect(acceptance(noMessage)).toBe('Pedido anterior ao registro do aceite');

    const noNickname = await open(noNicknameId);
    expect(noNickname?.querySelector('th')?.textContent).toContain('Ana Sem Apelido');
    expect(noNickname?.querySelector('th')?.textContent).toContain('Recado como Anônimo');
    expect(noNickname?.textContent).toContain('Recado Comum');
    expect(acceptance(noNickname)).toMatch(/^Versão 2026-12-24, em 01\/01\/2027/);

    const erased = await open(erasedId);
    expect(erased?.querySelector('th')?.textContent).toContain('Dados apagados');
    expect(erased?.querySelector('th')?.textContent).toContain('Pedido cccccccccccc');
    expect(erased?.textContent).toContain('R$\u00a0370,00');
    expect(erased?.querySelector('[data-testid="anonymized-at"]')?.textContent).toContain(
      'Apagados em 01/06/2027',
    );
    expect(erased?.textContent).not.toContain('E-mail');
    expect(erased?.textContent).not.toContain('null');
    expect(erased?.querySelector('[data-testid="anonymize-order"]')).toBeNull();
  });

  describe('Quadro dos Apoiadores nas contribuições', () => {
    async function openOrders(...orders: readonly object[]): Promise<void> {
      await openView('Contribuições', '/api/admin/orders?limit=25', { orders, next_before: null });
    }

    it('diz de onde veio cada presente e mostra só o nome que o convidado escreveu', async () => {
      await openOrders(
        quadroOrderJson,
        { ...quadroOrderJson, id: MURAL_ID, frame_name: null },
        { ...adminOrderJson, id: '0198c5e2-0000-7000-8000-aaaaaaaaaaaa' },
      );
      expect(column('Origem')).toEqual(['Quadro', 'Quadro', 'Loja']);
      expect(column('Nome no quadro')).toEqual(['Tio Carlos e Tia Ana', '—', '—']);
    });

    it('mantém cada célula na ordem do cabeçalho, com o mesmo nome no celular', async () => {
      await openOrders(quadroOrderJson);
      const titles = Array.from(root.querySelectorAll('thead th'), (th) => th.textContent.trim());
      expect(titles).toEqual([
        'Quem',
        'Origem',
        'Nome no quadro',
        'Quando',
        'Situação',
        'Pagamento',
        'Total',
        'Detalhes',
      ]);
      const labels = Array.from(root.querySelectorAll('tr.summary > *'), (cell) =>
        cell.getAttribute('data-label'),
      );
      // No celular o cabeçalho some, mas o nome de quem deu e o botão se explicam sozinhos.
      expect(labels).toEqual([null, ...titles.slice(1, -1), null]);
    });

    it('abre os detalhes na largura da tabela, sem uma lista de presentes vazia', async () => {
      await openOrders(quadroOrderJson);
      await click('Detalhes');
      const details = root.querySelector<HTMLTableRowElement>('tr.details');
      expect(details?.textContent).toContain('maria@example.com');
      expect(details?.querySelector('ul')).toBeNull();
      expect(details?.cells).toHaveLength(1);
      expect(details?.cells[0]?.colSpan).toBe(root.querySelectorAll('thead th').length);
    });

    it('mostra como texto um nome com HTML', async () => {
      await openOrders({ ...quadroOrderJson, frame_name: XSS });
      expect(column('Nome no quadro')).toEqual([XSS]);
      expect(root.querySelector('img[src="x"]')).toBeNull();
    });
  });

  describe('apagar os dados pessoais de um pedido', () => {
    const eraseUrl = `/api/admin/orders/${ORDER_ID}/personal-data`;

    async function openOrder(overrides: object = {}): Promise<void> {
      await openView('Contribuições', '/api/admin/orders?limit=25', {
        orders: [{ ...adminOrderJson, ...overrides }],
        next_before: null,
      });
      await click('Detalhes');
    }

    async function confirmErasure(): Promise<void> {
      await click('Apagar dados pessoais');
      await click('Apagar de vez');
    }

    const problem = (): HTMLElement | null =>
      root.querySelector<HTMLElement>('[data-testid="anonymize-error"]');

    it('explica o que some, o que fica e o que não alcança antes de pedir ao servidor', async () => {
      await openOrder();
      await click('Apagar dados pessoais');
      http.expectNone(eraseUrl);

      const dialog = root.querySelector('dialog');
      expect(dialog?.open).toBe(true);
      expect(dialog?.textContent).toContain(XSS);
      expect(dialog?.querySelector('img')).toBeNull();
      expect(dialog?.textContent).toContain('Não tem volta.');
      const headings = Array.from(dialog?.querySelectorAll('h3') ?? [], (h3) => h3.textContent);
      expect(headings).toEqual([
        'Será apagado do site',
        'Continua no site, sem o nome',
        'Este botão não alcança',
      ]);
      expect(dialog?.textContent).toContain('somem sozinhas em 30 dias');

      await click('Cancelar');
      expect(dialog?.open).toBe(false);
      http.expectNone(eraseUrl);
      expect(root.textContent).toContain('maria@example.com');
    });

    it('avisa que o nome no quadro some do site, mas não da lista que vocês já tiraram', async () => {
      await openOrder(quadroOrderJson);
      await click('Apagar dados pessoais');
      const listUnder = (title: string): string | undefined =>
        Array.from(root.querySelectorAll('dialog h3')).find((h3) => h3.textContent === title)
          ?.nextElementSibling?.textContent;
      expect(listUnder('Será apagado do site')).toContain('Nome no quadro');
      expect(listUnder('Este botão não alcança')).toContain(
        'A lista de nomes para o quadro, se vocês já a tiraram do site: apaguem o nome dela',
      );
    });

    it('só muda a tela quando o servidor confirma, anuncia e mantém o foco no pedido', async () => {
      await openOrder();
      root.querySelector<HTMLElement>('[data-testid="anonymize-order"]')?.focus();
      await confirmErasure();
      expect(root.textContent).toContain('maria@example.com');
      const button = root.querySelector('[data-testid="anonymize-order"]');
      expect(button?.getAttribute('aria-busy')).toBe('true');

      const request = http.expectOne(eraseUrl);
      expect(request.request.method).toBe('DELETE');
      request.flush(erasedOrderJson);
      await settle();

      expect(root.textContent).not.toContain('maria@example.com');
      expect(root.textContent).not.toContain('Maria Convidada');
      expect(root.querySelector('[data-order] th')?.textContent).toContain('Dados apagados');
      expect(root.querySelector('[data-testid="anonymize-order"]')).toBeNull();
      expect(root.querySelector('app-admin-orders [role="status"]')?.textContent).toMatch(
        /^Dados pessoais apagados do pedido [\da-f]{12}\.$/,
      );
      expect(document.activeElement).toBe(root.querySelector('.toggle button'));
    });

    it('no presente do quadro, apaga também o nome e diz que ele não volta', async () => {
      await openOrder(quadroOrderJson);
      expect(column('Nome no quadro')).toEqual(['Tio Carlos e Tia Ana']);
      await confirmErasure();
      await flush(eraseUrl, { ...erasedOrderJson, origin: 'quadro', lines: [] });

      expect(root.textContent).not.toContain('Tio Carlos e Tia Ana');
      // Sem apelido, o diálogo diz o nome de quem pagou: fechado, ele também precisa esquecer.
      expect(root.textContent).not.toContain('Maria Convidada');
      expect(column('Nome no quadro')).toEqual(['—']);
      expect(column('Origem')).toEqual(['Quadro']);
      const notice = root.querySelector('[data-testid="anonymized-at"]')?.textContent;
      expect(notice?.replace(/\s+/g, ' ')).toContain(
        'Nome, e-mail, apelido, recado e nome no quadro não podem ser recuperados.',
      );
    });

    it('explica que um pedido à espera de pagamento ainda não pode ser apagado', async () => {
      await openOrder({ status: 'pending' });
      expect(root.querySelector('.erase')?.textContent).toContain('ainda espera pagamento');
      await confirmErasure();
      await flush(eraseUrl, problemJson('order-pending', 409), 409);

      expect(problem()?.textContent).toContain('Nada foi apagado');
      expect(problem()?.querySelector('a')).toBeNull();
      expect(root.textContent).toContain('maria@example.com');
    });

    it('em outra falha, diz que não houve confirmação e deixa tentar de novo', async () => {
      await openOrder();
      await confirmErasure();
      await flush(eraseUrl, problemJson('unauthorized', 401), 401);
      expect(problem()?.textContent).toContain('A exclusão não foi confirmada.');
      expect(problem()?.textContent).toContain('Detalhe de unauthorized.');
      expect(problem()?.querySelector('a')?.getAttribute('href')).toBe('/admin');
      expect(root.textContent).toContain('maria@example.com');

      await confirmErasure();
      expect(problem()).toBeNull();
      await flush(eraseUrl, erasedOrderJson);
      expect(problem()).toBeNull();
      expect(root.querySelector('[data-order] th')?.textContent).toContain('Dados apagados');
    });
  });

  describe('Pix Automático nas contribuições', () => {
    const cancelUrl = `/api/admin/orders/${ORDER_ID}/pix-automatic`;

    async function openPixAutoOrder(overrides: object = {}): Promise<void> {
      await openView('Contribuições', '/api/admin/orders?limit=25', {
        orders: [{ ...pixAutoOrderJson, ...overrides }],
        next_before: null,
      });
      await click('Detalhes');
    }

    it('exibe progresso, situação e cancela próximas parcelas após confirmação', async () => {
      await openPixAutoOrder();
      expect(root.querySelector('[data-label=Pagamento]')?.textContent.trim()).toBe(
        'Pix Automático em 3x',
      );
      const progress = root
        .querySelector('[data-testid=pix-auto-progress]')
        ?.textContent.replace(/\s+/g, ' ');
      expect(progress).toContain('1/3 parcelas pagas · R$ 123,34 de R$ 370,00');
      expect(progress).toContain('Débito automático ativo');
      expect(progress).toContain('01/02/2027');

      await click('Cancelar próximas parcelas');
      http.expectNone(cancelUrl);
      const dialog = root.querySelector<HTMLDialogElement>(
        '[data-testid=cancel-pix-auto-dialog] dialog',
      );
      expect(dialog?.open).toBe(true);
      await click('Manter parcelas');
      expect(dialog?.open).toBe(false);
      http.expectNone(cancelUrl);

      await click('Cancelar próximas parcelas');
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-cancel-pix-auto]')?.click();
      await fixture.whenStable();
      const request = http.expectOne(cancelUrl);
      expect(request.request.method).toBe('DELETE');
      request.flush({
        ...pixAutoOrderJson,
        pix_automatic: pixAutomaticPlanJson({ status: 'cancelled', next_due_date: null }),
      });
      await settle();

      expect(root.querySelector('[data-testid=pix-auto-progress]')?.textContent).toContain(
        'Débito automático cancelado',
      );
      expect(root.querySelector('[data-testid=cancel-pix-auto]')).toBeNull();
      expect(root.querySelector('app-admin-orders [role="status"]')?.textContent).toContain(
        'Próximas parcelas do Pix Automático canceladas',
      );
    });

    it('em falha no cancelamento, mostra alerta e permite tentar de novo', async () => {
      await openPixAutoOrder({
        pix_automatic: pixAutomaticPlanJson({ status: 'created' }),
      });
      expect(root.querySelector('[data-testid=pix-auto-progress]')?.textContent).toContain(
        'Aguardando ativação pelo banco',
      );
      await click('Cancelar próximas parcelas');
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-cancel-pix-auto]')?.click();
      await fixture.whenStable();
      await flush(cancelUrl, problemJson('unauthorized', 401), 401);
      const alert = root.querySelector('[data-testid=cancel-pix-auto-error]');
      expect(alert?.textContent).toContain('O cancelamento não foi confirmado.');
      expect(alert?.querySelector('a')?.getAttribute('href')).toBe('/admin');
    });

    it.each([
      ['pix-automatic-unavailable', 409, 'Atualize a lista', false],
      ['not-found', 404, 'Atualize a lista', false],
      ['payment-unavailable', 503, 'Tentar de novo é seguro', true],
    ])('cancelamento com %s: diz o que fazer', async (slug, status, advice, retry) => {
      await openPixAutoOrder();
      await click('Cancelar próximas parcelas');
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-cancel-pix-auto]')?.click();
      await fixture.whenStable();
      await flush(cancelUrl, problemJson(slug, status), status);
      const alert = root.querySelector('[data-testid=cancel-pix-auto-error]')?.textContent ?? '';
      expect(alert.replace(/\s+/g, ' ')).toContain(advice);
      expect(alert.includes('Tentar de novo é seguro')).toBe(retry);
      expect(alert).toContain('req-1');
    });

    it('pedido ainda não pago: avisa que ele será encerrado e atualiza os totais', async () => {
      const pending = pixAutomaticPlanJson({
        status: 'created',
        installments_paid: 0,
        paid_amount: '0.00',
        next_due_date: null,
      });
      await openPixAutoOrder({ status: 'pending', paid_at: null, pix_automatic: pending });
      await click('Cancelar próximas parcelas');
      const dialog = root.querySelector('[data-testid=cancel-pix-auto-dialog] dialog');
      expect(dialog?.textContent.replace(/\s+/g, ' ')).toContain('o pedido será encerrado');
      expect(dialog?.textContent).not.toContain('já pagas');
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-cancel-pix-auto]')?.click();
      await fixture.whenStable();
      await flush(cancelUrl, {
        ...pixAutoOrderJson,
        status: 'expired',
        paid_at: null,
        pix_automatic: { ...pending, status: 'cancelled' },
      });
      await flush('/api/admin/summary', { ...summaryJson, pending_orders: 0 });
      expect(root.querySelector('.status')?.textContent).toBe('Expirado');
    });

    it('mostra a parcela recusada e a que o convidado cancelou no banco', async () => {
      const plan = pixAutomaticPlanJson({ next_due_date: null });
      const [first, second, third] = plan['installments'] as readonly object[];
      await openPixAutoOrder({
        pix_automatic: {
          ...plan,
          installments: [
            first,
            { ...second, status: 'refused' },
            { ...third, status: 'cancelled' },
          ],
        },
      });
      const issues = root.querySelector('[data-testid=pix-auto-issues]')?.textContent ?? '';
      expect(issues).toContain('Parcela 2/3, de 01/02/2027: recusada');
      expect(issues).toContain('Parcela 3/3, de 01/03/2027: cancelada');
    });

    it('depois da devolução, diz quanto foi devolvido', async () => {
      const plan = pixAutomaticPlanJson({
        status: 'cancelled',
        installments_paid: 0,
        paid_amount: '0.00',
        next_due_date: null,
      });
      const [first, second, third] = plan['installments'] as readonly object[];
      await openPixAutoOrder({
        status: 'refunded',
        pix_automatic: {
          ...plan,
          installments: [
            { ...first, status: 'refunded' },
            { ...second, status: 'cancelled' },
            { ...third, status: 'cancelled' },
          ],
        },
      });
      expect(root.querySelector('[data-testid=pix-auto-progress]')?.textContent).toContain(
        '1 estornada (R$\u00a0123,34)',
      );
      // Com a autorização encerrada, as canceladas são o esperado, não um problema.
      expect(root.querySelector('[data-testid=pix-auto-issues]')).toBeNull();
    });

    it.each([
      ['a autorização já terminou', { status: 'expired', next_due_date: null }],
      ['todas as parcelas foram pagas', { installments_paid: 3, next_due_date: null }],
    ])('não mostra botão de cancelar quando %s', async (_when, plan) => {
      await openPixAutoOrder({ pix_automatic: pixAutomaticPlanJson(plan) });
      expect(root.querySelector('[data-testid=cancel-pix-auto]')).toBeNull();
    });
  });

  it('oculta só depois de confirmar, já mudando a tela', async () => {
    await openView('Mural', muralUrl, { entries: [entryJson], next_before: null });
    await click('Ocultar');
    http.expectNone(`/api/admin/mural/${MURAL_ID}`);
    expect(root.querySelector('dialog')?.open).toBe(true);
    await click('Deixar no mural');
    expect(isHidden()).toBe(false);

    await click('Ocultar');
    await click('Ocultar do mural');
    expect(isHidden()).toBe(true);
    const request = http.expectOne(`/api/admin/mural/${MURAL_ID}`);
    expect(request.request.method).toBe('PATCH');
    expect(request.request.body).toEqual({ hidden: true });
    request.flush({ ...entryJson, hidden: true });
    await settle();
    expect(isHidden()).toBe(true);
    expect(root.textContent).toContain('oculto do mural');

    await click('Mostrar de novo');
    expect(isHidden()).toBe(false);
    await flush(`/api/admin/mural/${MURAL_ID}`, entryJson);
    expect(isHidden()).toBe(false);
  });

  it('desfaz a mudança e explica quando o servidor recusa', async () => {
    await openView('Mural', muralUrl, {
      entries: [{ ...entryJson, tier: 'legendary' }],
      next_before: null,
    });
    await click('Ocultar');
    expect(root.querySelector('dialog')?.textContent).toContain('Recado Imortal');
    await click('Ocultar do mural');
    expect(isHidden()).toBe(true);
    await flush(`/api/admin/mural/${MURAL_ID}`, problemJson('unauthorized', 401), 401);
    expect(isHidden()).toBe(false);
    const alert = root.querySelector('[data-entry] [role="alert"]');
    expect(alert?.textContent).toContain('Detalhe de unauthorized.');
    expect(alert?.querySelector('a')?.getAttribute('href')).toBe('/admin');
  });

  describe('devoluções', () => {
    const URL = '/api/admin/refunds';
    const refund = {
      state: 'awaiting_couple',
      requested_at: new Date().toISOString(),
      reason: 'wrong_amount',
      comment: XSS,
      closed_at: null,
    };
    const waiting = { ...adminOrderJson, method: 'pix', installments: 1, refund };
    const closed = { ...waiting, refund: { ...refund, state: 'closed' } };
    const card = (): string => root.querySelector('[data-refund]')?.textContent ?? '';

    async function openRefunds(...open: object[]): Promise<void> {
      await enterAsCouple();
      await flush('/api/admin/summary', { ...summaryJson, open_refunds: 1 });
      expect(root.querySelector('nav')?.textContent).toMatch(/Devoluções\s*\(1 esperando vocês\)/);
      await click('Devoluções');
      await flush(URL, { open, finished: [] });
    }

    it('mostra o que é preciso para decidir, sem interpretar HTML', async () => {
      await openRefunds(waiting);
      for (const text of ['Maria Convidada', 'Valor digitado errado', 'pay_1', ORDER_ID, XSS]) {
        expect(card()).toContain(text);
      }
      expect(card()).toContain('Respondam até');
      expect(root.querySelector('[data-refund] img')).toBeNull();
      expect(root.querySelector('[data-refund] a')?.getAttribute('href')).toContain(
        'mailto:maria@example.com?subject=',
      );
    });

    it('avisa do prazo vencido, do cartão que falhou e do que está em andamento', async () => {
      const late = { ...refund, requested_at: '2026-01-01T12:00:00Z' };
      await openRefunds(
        { ...adminOrderJson, refund: late },
        { ...adminOrderJson, id: MURAL_ID, refund: { ...refund, state: 'in_progress' } },
      );
      const cards = Array.from(root.querySelectorAll('[data-refund]'), (li) => li.textContent);
      expect(cards[0]).toContain('O prazo de resposta venceu em');
      expect(cards[0]).toContain('O estorno automático não foi concluído');
      expect(cards[0]).toContain('Encerrar sem devolver');
      expect(cards[1]).toContain('Vocês não precisam fazer nada');
      expect(cards[1]).not.toContain('Encerrar sem devolver');
    });

    it('dois cartões: o estorno que falhou aponta as duas cobranças; no boleto, não há falha', async () => {
      await openRefunds(
        { ...twoCardsOrderJson, refund },
        { ...waiting, id: MURAL_ID, method: 'boleto' },
      );
      const cards = Array.from(root.querySelectorAll('[data-refund]'), (li) =>
        li.textContent.replace(/\s+/g, ' '),
      );
      expect(cards[0]).toContain('confiram as duas cobranças no Asaas.');
      expect(cards[0]).toContain('R$ 200,00 à vista + R$ 170,00 em 3x');
      expect(cards[0]).toContain('ins_2');
      expect(cards[1]).toContain('Boleto');
      expect(cards[1]).not.toContain('O estorno automático');
      expect(root.textContent).toContain('No Pix e no boleto, a decisão é de vocês');
      expect(root.textContent).toContain('confiram se ele recebeu o link e, se não, mandem vocês');
    });

    it('Pix Automático na devolução: orienta cancelar a autorização e estornar as parcelas pagas', async () => {
      await openRefunds({ ...pixAutoOrderJson, refund });
      const text = card().replace(/\s+/g, ' ');
      expect(text).toContain('Pix Automático em 3x');
      expect(text).toContain('1/3 (R$ 123,34 de R$ 370,00)');
      expect(text).toContain(
        'cancelem a autorização (se ainda estiver ativa) e estornem as parcelas Pix já pagas no painel do Asaas, confirmando com o código',
      );
    });

    it('com os dados apagados, continua na lista sem nome nem e-mail', async () => {
      await openRefunds({
        ...erasedOrderJson,
        refund: { ...refund, reason: null, comment: null },
      });
      expect(card()).toContain('Dados apagados');
      expect(card()).toContain('Apagado com os dados pessoais');
      expect(root.querySelector('[data-refund] a')).toBeNull();
    });

    it('encerra só depois de confirmar, e dá para reabrir', async () => {
      await openRefunds(waiting);
      await click('Encerrar sem devolver');
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-close-refund]')?.click();
      await fixture.whenStable();
      const patch = http.expectOne({ method: 'PATCH', url: `${URL}/${ORDER_ID}` });
      expect(patch.request.body).toEqual({ closed: true });
      patch.flush(closed);
      await settle();
      http.expectOne(URL).flush({ open: [], finished: [closed] });
      await flush('/api/admin/summary', summaryJson);
      expect(root.textContent).toContain('Nenhum pedido de devolução em aberto.');
      expect(root.querySelector('[data-testid=finished-refunds]')?.textContent).toContain(
        'Encerrada sem devolver',
      );
      expect(root.querySelector('nav')?.textContent).not.toContain('esperando');
      expect(root.querySelector('[role=status]')?.textContent).toContain('encerrada sem devolver');

      await click('Reabrir');
      const again = http.expectOne({ method: 'PATCH', url: `${URL}/${ORDER_ID}` });
      expect(again.request.body).toEqual({ closed: false });
      again.flush(problemJson('refund-unavailable', 409), { status: 409, statusText: 'x' });
      await settle();
      expect(card()).toContain('Nada mudou. Detalhe de refund-unavailable.');
    });

    it('erro ao carregar deixa tentar de novo', async () => {
      await enterAsCouple();
      await flush('/api/admin/summary', summaryJson);
      await click('Devoluções');
      await flush(URL, problemJson('internal', 500), 500);
      await click('Tentar de novo');
      await flush(URL, {
        open: [],
        finished: [{ ...waiting, status: 'refunded', refund: { ...refund, state: 'done' } }],
      });
      expect(card()).toContain('Valor devolvido.');
    });
  });

  describe('compradores', () => {
    const URL = '/api/admin/buyers?limit=25';

    it('lista, filtra, busca, edita e exclui compradores', async () => {
      await openView('Compradores', URL, { buyers: [buyerJson], next_before: null });
      expect(root.textContent).toContain('Maria Convidada');
      expect(root.textContent).toContain('(21) 99999-8888');
      expect(root.querySelector('a[href="https://wa.me/5521999998888"]')).not.toBeNull();

      await click('Não concluiu');
      await flush('/api/admin/buyers?limit=25&status=unpaid', {
        buyers: [
          { ...buyerJson, id: MURAL_ID, has_paid_order: false, last_order_status: 'pending' },
        ],
        next_before: null,
      });
      expect(root.textContent).toContain('Não concluiu');

      await type('[data-testid=buyers-search]', 'maria');
      root.querySelector<HTMLButtonElement>('[data-testid=buyers-search-submit]')?.click();
      await fixture.whenStable();
      await flush('/api/admin/buyers?limit=25&q=maria&status=unpaid', {
        buyers: [buyerJson],
        next_before: null,
      });

      root.querySelector<HTMLButtonElement>('[data-testid=edit-buyer]')?.click();
      await fixture.whenStable();
      await type('[data-testid=edit-buyer-name]', 'Maria Clara');
      await type('[data-testid=edit-buyer-phone]', '11988887777');
      root
        .querySelector<HTMLFormElement>('#edit-buyer-form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await fixture.whenStable();
      const patch = http.expectOne({ method: 'PATCH', url: `/api/admin/buyers/${ORDER_ID}` });
      expect(patch.request.body).toEqual({ full_name: 'Maria Clara', phone: '11988887777' });
      patch.flush({ ...buyerJson, full_name: 'Maria Clara', phone: '11988887777' });
      await settle();
      expect(root.textContent).toContain('Maria Clara');
      expect(root.textContent).toContain('(11) 98888-7777');

      root.querySelector<HTMLButtonElement>('[data-testid=delete-buyer]')?.click();
      await fixture.whenStable();
      root.querySelector<HTMLButtonElement>('[data-testid=confirm-delete-buyer]')?.click();
      await fixture.whenStable();
      http
        .expectOne({ method: 'DELETE', url: `/api/admin/buyers/${ORDER_ID}` })
        .flush(null, { status: 204, statusText: 'No Content' });
      await settle();
      await flush('/api/admin/buyers?limit=25&q=maria&status=unpaid', {
        buyers: [],
        next_before: null,
      });
      expect(root.textContent).toContain('Nenhum comprador encontrado');
    });

    it('promove comprador para convidado em 1 clique e mostra selo Na lista', async () => {
      await openView('Compradores', URL, { buyers: [buyerJson], next_before: null });
      root.querySelector<HTMLButtonElement>('[data-testid=promote-buyer-invited]')?.click();
      await fixture.whenStable();
      const post = http.expectOne({
        method: 'POST',
        url: `/api/admin/buyers/${ORDER_ID}/promote`,
      });
      expect(post.request.body).toEqual({
        list_status: 'invited',
        priority: 2,
        group_name: 'Geral',
        max_slots: 2,
      });
      post.flush({
        buyer_id: ORDER_ID,
        linked_family_id: ORDER_ID,
        family: guestFamilyJson,
      });
      await settle();
      expect(root.querySelector('[data-testid=buyer-linked-badge]')?.textContent).toContain(
        'Na lista',
      );
      expect(root.querySelector('[data-testid=promote-buyer-invited]')).toBeNull();
    });
  });

  describe('convidados', () => {
    it('mostra contadores duplos, promove família da espera e alterna rodadas e planilha', async () => {
      await enterAsCouple();
      await flush('/api/admin/summary', summaryJson);
      await click('Convidados');
      http.expectOne('/api/admin/guests/summary').flush(guestSummaryJson);
      http.expectOne('/api/admin/guests/families?list_status=invited').flush({
        families: [guestFamilyJson],
        active_round: rsvpRoundJson,
        settings: eventSettingsJson,
      });
      http.expectOne('/api/admin/rsvp-rounds').flush({ rounds: [rsvpRoundJson] });
      await settle();

      expect(root.textContent).toContain('Vagas (regra do buffet)');
      expect(root.textContent).toContain('Total físico de pessoas');
      expect(root.textContent).toContain('Família Silva');

      // Troca para Lista de espera e promove família
      root.querySelector<HTMLButtonElement>('[data-testid="filter-list-waitlist"]')?.click();
      await fixture.whenStable();
      http.expectOne('/api/admin/guests/summary').flush(guestSummaryJson);
      http.expectOne('/api/admin/guests/families?list_status=waitlist').flush({
        families: [{ ...guestFamilyJson, list_status: 'waitlist' }],
        active_round: rsvpRoundJson,
        settings: eventSettingsJson,
      });
      await settle();

      root.querySelector<HTMLButtonElement>('[data-testid="promote-family"]')?.click();
      await fixture.whenStable();
      http
        .expectOne({ method: 'POST', url: `/api/admin/guests/families/${ORDER_ID}/promote` })
        .flush(guestFamilyJson);
      await settle();
      http.expectOne('/api/admin/guests/summary').flush(guestSummaryJson);
      http.expectOne('/api/admin/guests/families?list_status=waitlist').flush({
        families: [],
        active_round: rsvpRoundJson,
        settings: eventSettingsJson,
      });
      await settle();

      // Abre sub-aba Rodadas & Regras e cria nova rodada
      root.querySelector<HTMLButtonElement>('[data-testid="guests-subtab-settings"]')?.click();
      await fixture.whenStable();
      await type('[data-testid="new-round-name"]', 'Rodada 2');
      root.querySelector<HTMLButtonElement>('[data-testid="create-round-btn"]')?.click();
      await fixture.whenStable();
      const roundPost = http.expectOne({ method: 'POST', url: '/api/admin/rsvp-rounds' });
      expect(roundPost.request.body).toEqual({ name: 'Rodada 2', activate: true });
      roundPost.flush({ ...rsvpRoundJson, id: MURAL_ID, name: 'Rodada 2', sort_order: 2 });
      await settle();
      http.expectOne('/api/admin/guests/summary').flush(guestSummaryJson);
      http
        .expectOne('/api/admin/guests/families?list_status=waitlist')
        .flush({ families: [], active_round: rsvpRoundJson, settings: eventSettingsJson });
      http.expectOne('/api/admin/rsvp-rounds').flush({ rounds: [rsvpRoundJson] });
      await settle();
    });
  });

  describe('whatsapp', () => {
    const waMessageJson = {
      id: MURAL_ID,
      family_id: ORDER_ID,
      member_id: ORDER_ID,
      round_id: ORDER_ID,
      family_label: 'Família Silva',
      member_name: 'Maria Silva',
      template_name: 'convite_inicial',
      phone: '21999998888',
      trigger_type: 'manual_campaign',
      meta_message_id: 'wamid.mock.1',
      status: 'delivered',
      error_detail: null,
      created_at: '2026-01-01T12:00:00Z',
      updated_at: '2026-01-01T12:05:00Z',
    };

    it('dispara campanha manual, exibe resumo e filtra histórico de mensagens', async () => {
      await openView('WhatsApp', '/api/admin/whatsapp/messages?limit=25', {
        provider: 'mock',
        messages: [waMessageJson],
        next_before: null,
      });

      expect(root.querySelector('[data-testid=whatsapp-provider-badge]')?.textContent).toContain(
        'Modo simulado',
      );
      expect(root.textContent).toContain('Maria Silva');
      expect(root.textContent).toContain('Entregue');

      const templateSelect = root.querySelector<HTMLSelectElement>(
        '[data-testid=wa-template-select]',
      );
      if (templateSelect) {
        templateSelect.value = 'vespera_qrcode';
        templateSelect.dispatchEvent(new Event('change'));
      }
      await settle();
      expect(root.textContent).toContain('imagem PNG do QR Code');

      root.querySelector<HTMLButtonElement>('[data-testid=wa-dispatch-button]')?.click();
      await fixture.whenStable();
      const post = http.expectOne({ method: 'POST', url: '/api/admin/whatsapp/dispatch' });
      expect(post.request.body).toEqual({
        template_name: 'vespera_qrcode',
        recipient_filter: 'confirmed',
        include_qr_image_header: false,
      });
      post.flush({
        template_name: 'vespera_qrcode',
        trigger_type: 'eve_qr_code',
        round_id: ORDER_ID,
        targeted: 2,
        sent: 2,
        failed: 0,
        skipped_declined: 1,
        skipped_opt_out: 0,
        skipped_no_phone: 0,
      });
      await settle();
      await flush('/api/admin/whatsapp/messages?limit=25', {
        provider: 'meta',
        messages: [waMessageJson],
        next_before: null,
      });

      expect(root.querySelector('[data-testid=wa-dispatch-summary]')?.textContent).toContain(
        '2 enviada(s) de 2 elegível(is)',
      );
      expect(root.querySelector('[data-testid=whatsapp-provider-badge]')?.textContent).toContain(
        'Meta Cloud API ativa',
      );
    });
  });

  describe('check-in', () => {
    it('gera PIN temporário de 24h, exibe uma vez e permite revogar', async () => {
      await enterAsCouple();
      await flush('/api/admin/summary', summaryJson);
      await click('Check-in');
      http.expectOne('/api/admin/checkin/pins').flush({ pins: [] });
      http.expectOne('/api/admin/checkin/summary').flush({
        checked_in_members: 4,
        expected_confirmed_members: 10,
        total_invited_members: 12,
        exceptional_count: 1,
        exceptional_entries: [
          {
            event_id: MURAL_ID,
            family_id: null,
            member_id: null,
            action: 'exceptional_entry',
            exceptional_name: 'Tio Carlos',
            exceptional_notes: 'Autorizado na porta',
            device_id: 'tablet-1',
            operator_label: 'Entrada',
            occurred_at: '2027-05-29T18:10:00Z',
            synced_at: '2027-05-29T18:10:05Z',
          },
        ],
        recent_events: [],
      });
      await settle();

      expect(root.querySelector('[data-testid=admin-checkin-summary]')?.textContent).toContain('4');
      expect(
        root.querySelector('[data-testid=admin-checkin-exceptional-table]')?.textContent,
      ).toContain('Tio Carlos');

      const labelInput = root.querySelector<HTMLInputElement>(
        '[data-testid=admin-checkin-pin-label]',
      );
      if (labelInput) {
        labelInput.value = 'Equipe Entrada';
        labelInput.dispatchEvent(new Event('input'));
      }
      root
        .querySelector<HTMLFormElement>('[data-testid=admin-checkin-pin-form]')
        ?.dispatchEvent(new Event('submit'));
      await fixture.whenStable();

      const createReq = http.expectOne({ method: 'POST', url: '/api/admin/checkin/pins' });
      expect(createReq.request.body).toEqual({ label: 'Equipe Entrada' });
      createReq.flush({
        pin: '87654321',
        record: {
          id: ORDER_ID,
          label: 'Equipe Entrada',
          created_by_email: 'john@example.com',
          created_at: '2027-05-29T12:00:00Z',
          expires_at: '2099-05-30T12:00:00Z',
          revoked_at: null,
        },
      });
      await settle();

      expect(root.querySelector('[data-testid=admin-checkin-pin-value]')?.textContent).toContain(
        '8765-4321',
      );
      expect(root.querySelector('[data-testid=admin-checkin-pins-table]')?.textContent).toContain(
        'Ativo',
      );

      root
        .querySelector<HTMLButtonElement>(`[data-testid="admin-revoke-pin-${ORDER_ID}"]`)
        ?.click();
      await fixture.whenStable();
      http
        .expectOne({ method: 'DELETE', url: `/api/admin/checkin/pins/${ORDER_ID}` })
        .flush(null, { status: 204, statusText: 'No Content' });
      await settle();

      expect(root.querySelector('[data-testid=admin-checkin-pins-table]')?.textContent).toContain(
        'Revogado',
      );
      expect(root.querySelector('[data-testid=admin-checkin-issued-pin]')).toBeNull();
    });
  });
});
