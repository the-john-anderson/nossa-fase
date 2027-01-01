import { expect, type Locator, type Page, test } from '@playwright/test';

import { PRIVACY_VERSION } from '../src/app/core/legal/legal';
import {
  chooseGift,
  chooseItem,
  confirmPayment,
  enter,
  expectHealthy,
  fillPayer,
  openBag,
  openQuadro,
  orderIdOf,
  PAYER,
  payQuadro,
  unique,
  writeMessage,
} from './support';

const ENTRY_ID = '0198a5b2-2222-7000-8000-000000000001';
const ORDER_ID = '0198a5b2-1111-7000-8000-000000000001';

const summary = {
  paid_total: '4820.50',
  received_total: '4820.50',
  gifts_total: '4670.50',
  immortal_total: '150.00',
  paid_orders: 12,
  pending_orders: 2,
  refunded_orders: 1,
  open_refunds: 1,
  items: [
    { item_id: 'sofa-soneca', name: 'Sofá da Soneca Lendária', total: '3200.00', contributions: 7 },
    { item_id: 'air-fryer', name: 'Air Fryer Nível 100', total: '1430.50', contributions: 5 },
    {
      item_id: 'kit-ifood',
      name: 'Kit Emergência Queimei o Jantar',
      total: '40.00',
      contributions: 1,
    },
  ],
};
const order = {
  id: ORDER_ID,
  status: 'paid',
  origin: 'shop',
  frame_name: null,
  nickname: 'Tia do Pavê',
  payer_name: 'Maria Convidada',
  payer_email: 'maria@example.com',
  message: 'Felicidades!',
  immortal_tier: 'gold',
  total: '370.00',
  method: 'credit_card',
  installments: 3,
  lines: [{ item_id: 'sofa-soneca', name: 'Sofá', amount: '320.00', percent: '10.00' }],
  created_at: '2027-01-01T12:00:00Z',
  paid_at: '2027-01-01T12:01:00Z',
  privacy_version: PRIVACY_VERSION,
  privacy_accepted_at: '2027-01-01T12:00:00Z',
  anonymized_at: null,
  cards: [],
  pix_automatic: null,
  charge_ids: ['pay_080225913252'],
  refund: null,
};
const twoCardsOrder = {
  ...order,
  id: '0198a5b2-1111-7000-8000-000000000002',
  nickname: 'Tio do Pavê',
  method: 'two_cards',
  installments: 1,
  cards: [
    { amount: '200.00', installments: 1 },
    { amount: '170.00', installments: 3 },
  ],
  charge_ids: ['pay_080225913253', '2765d086-c7c5-5cca-898a-4262d212587c'],
};
const refundOrder = {
  ...order,
  method: 'pix',
  installments: 1,
  refund: {
    state: 'awaiting_couple',
    requested_at: '2027-01-02T12:00:00Z',
    reason: 'wrong_amount',
    comment: 'Digitei um zero a mais.',
    closed_at: null,
  },
};
const entry = {
  id: ENTRY_ID,
  nickname: 'Tia do Pavê',
  message: 'Felicidades!',
  item_names: ['Sofá da Soneca Lendária'],
  tier: 'common',
  published_at: '2027-01-01T12:01:00Z',
  hidden: false,
  order_id: ORDER_ID,
};

const buyer = {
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

const rsvpRound = {
  id: '01980000-0000-7000-8000-000000000001',
  name: 'Rodada 1',
  sort_order: 1,
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const eventSettings = {
  target_capacity: 150,
  weight_adult: '1.00',
  weight_child: '0.50',
  weight_baby: '0.00',
  age_label_baby: 'Bebê (0 a 5 anos)',
  age_label_child: 'Criança (6 a 10 anos)',
  age_label_adult: 'Adulto (11+ anos)',
  updated_at: '2026-01-01T00:00:00Z',
};

const guestSummary = {
  target_capacity: 150,
  buffet_confirmed_slots: '1.00',
  buffet_pending_slots: '1.00',
  buffet_committed_slots: '2.00',
  buffet_remaining_slots: '148.00',
  physical_confirmed: 1,
  physical_pending: 1,
  physical_declined: 0,
  physical_total: 2,
  adult: { confirmed: 1, pending: 1, declined: 0 },
  child: { confirmed: 0, pending: 0, declined: 0 },
  baby: { confirmed: 0, pending: 0, declined: 0 },
  awaiting_reconfirmation: 0,
  waitlist_families: 0,
  waitlist_people: 0,
  active_round: rsvpRound,
};

const guestFamily = {
  id: ORDER_ID,
  invite_code: 'K7M2P9Q4',
  label: 'Maria Convidada',
  list_status: 'invited',
  priority: 2,
  group_name: 'Geral',
  max_slots: 2,
  internal_notes: null,
  promoted_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  members: [],
};

async function mockAdmin(page: Page, patchStatus = 200): Promise<void> {
  await page.route('**/api/admin/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) {
      await route.fulfill({ json: { email: 'john@example.com', role: 'couple' } });
      return;
    }
    if (path.endsWith('/auth/logout')) {
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    if (request.method() === 'POST' && path.endsWith('/promote')) {
      await route.fulfill({
        status: 201,
        json: { buyer_id: buyer.id, linked_family_id: guestFamily.id, family: guestFamily },
      });
      return;
    }
    if (request.method() === 'POST' && path.endsWith('/whatsapp/dispatch')) {
      await route.fulfill({
        json: {
          template_name: 'convite_inicial',
          trigger_type: 'manual_campaign',
          round_id: rsvpRound.id,
          targeted: 1,
          sent: 1,
          failed: 0,
          skipped_declined: 0,
          skipped_opt_out: 0,
          skipped_no_phone: 0,
        },
      });
      return;
    }
    if (request.method() === 'PATCH') {
      if (path.includes('/buyers/')) {
        const body = request.postDataJSON() as { full_name: string; phone: string };
        await route.fulfill({ json: { ...buyer, ...body } });
        return;
      }
      const { hidden } = request.postDataJSON() as { hidden: boolean };
      await (patchStatus === 200
        ? route.fulfill({ json: { ...entry, hidden } })
        : route.fulfill({
            status: patchStatus,
            contentType: 'application/problem+json',
            json: {
              type: 'urn:nossafase:error:internal',
              title: 'Erro',
              status: patchStatus,
              detail: 'O servidor tropeçou.',
            },
          }));
      return;
    }
    await route.fulfill({
      json: path.endsWith('/whatsapp/messages')
        ? {
            provider: 'mock',
            messages: [
              {
                id: entry.id,
                family_id: guestFamily.id,
                member_id: guestFamily.id,
                round_id: rsvpRound.id,
                family_label: guestFamily.label,
                member_name: 'Maria Convidada',
                template_name: 'convite_inicial',
                phone: '21999998888',
                trigger_type: 'manual_campaign',
                meta_message_id: 'wamid.mock.e2e',
                status: 'sent',
                error_detail: null,
                created_at: '2026-01-01T12:00:00Z',
                updated_at: '2026-01-01T12:00:00Z',
              },
            ],
            next_before: null,
          }
        : path.endsWith('/guests/summary')
          ? guestSummary
          : path.endsWith('/guests/families')
            ? { families: [guestFamily], active_round: rsvpRound, settings: eventSettings }
            : path.endsWith('/rsvp-rounds')
              ? { rounds: [rsvpRound] }
              : path.endsWith('/summary')
                ? summary
                : path.endsWith('/orders')
                  ? { orders: [order], next_before: null }
                  : path.endsWith('/refunds')
                    ? { open: [refundOrder], finished: [] }
                    : path.endsWith('/buyers')
                      ? { buyers: [buyer], next_before: null }
                      : { entries: [entry], next_before: null },
    });
  });
}

test('devoluções: mostra o pedido e pede confirmação para encerrar', async ({ page }) => {
  await mockAdmin(page);
  await page.goto('/admin');
  await page.getByRole('button', { name: /^Devoluções/ }).click();
  const list = page.getByTestId('open-refunds');
  await expect(list).toContainText('Digitei um zero a mais.');
  await expect(list).toContainText('pay_080225913252');
  await expectHealthy(page);
  await page.getByRole('button', { name: 'Encerrar sem devolver' }).click();
  await expect(page.getByRole('dialog')).toContainText('O site não avisa o convidado');
  await expectHealthy(page);
});

test('mostra totais, presentes e contribuições', async ({ page }) => {
  await mockAdmin(page);
  await page.goto('/admin');
  await expect(page.getByText('R$ 4.820,50')).toBeVisible();
  await expect(
    page.getByText('Só os da lojinha. Os do Quadro dos Apoiadores entram nos totais acima.'),
  ).toBeVisible();
  await expect(page.getByRole('row', { name: /Sofá da Soneca Lendária.*R\$/ })).toBeVisible();
  await expectHealthy(page);

  await page.getByRole('button', { name: 'Contribuições' }).click();
  await expect(page.getByRole('rowheader', { name: /Tia do Pavê/ })).toBeVisible();
  await page.getByRole('button', { name: /^Detalhes/ }).click();
  await expect(page.getByText('maria@example.com')).toBeVisible();
  await expect(page.getByText('(10%)')).toBeVisible();
  await expect(page.getByTestId('privacy-acceptance')).toContainText(
    `Versão ${PRIVACY_VERSION}, em`,
  );
  await expectHealthy(page);
});

test('dois cartões: mostra a divisão e os dois códigos do Asaas', async ({ page }) => {
  await mockAdmin(page);
  await page.route('**/api/admin/orders?**', (route) =>
    route.fulfill({ json: { orders: [twoCardsOrder], next_before: null } }),
  );
  await page.goto('/admin');
  await page.getByRole('button', { name: 'Contribuições' }).click();
  await page.getByRole('button', { name: /^Detalhes/ }).click();
  const row = page.locator(`[data-order="${twoCardsOrder.id}"]`);
  await expect(row).toContainText('Dois cartões');
  await expect(row).toContainText(/R\$\s200,00 à vista \+ R\$\s170,00 em 3x/);
  for (const code of twoCardsOrder.charge_ids) {
    await expect(row.getByTestId('charge-ids')).toContainText(code);
  }
  await expectHealthy(page);
});

test('Pix Automático: mostra recebido até agora, progresso e cancela próximas parcelas após confirmação', async ({
  page,
}) => {
  const pixAutoOrder = {
    ...order,
    id: '0198a5b2-1111-7000-8000-000000000003',
    method: 'pix_automatic',
    installments: 3,
    pix_automatic: {
      status: 'active',
      first_amount: '123.34',
      installment_amount: '123.33',
      installments_paid: 1,
      paid_amount: '123.34',
      start_date: '2027-02-01',
      finish_date: '2027-03-11',
      next_due_date: '2027-02-01',
      installments: [
        {
          number: 1,
          amount: '123.34',
          due_date: '2027-01-01',
          status: 'paid',
          paid_at: '2027-01-01T12:01:00Z',
        },
        {
          number: 2,
          amount: '123.33',
          due_date: '2027-02-01',
          status: 'scheduled',
          paid_at: null,
        },
        {
          number: 3,
          amount: '123.33',
          due_date: '2027-03-01',
          status: 'scheduled',
          paid_at: null,
        },
      ],
    },
  };
  await mockAdmin(page);
  await page.route('**/api/admin/summary', (route) =>
    route.fulfill({ json: { ...summary, received_total: '4573.84' } }),
  );
  await page.route('**/api/admin/orders?**', (route) =>
    route.fulfill({ json: { orders: [pixAutoOrder], next_before: null } }),
  );
  let cancelled = false;
  await page.route(`**/api/admin/orders/${pixAutoOrder.id}/pix-automatic`, (route) => {
    expect(route.request().method()).toBe('DELETE');
    cancelled = true;
    return route.fulfill({
      json: {
        ...pixAutoOrder,
        pix_automatic: {
          ...pixAutoOrder.pix_automatic,
          status: 'cancelled',
          next_due_date: null,
        },
      },
    });
  });

  await page.goto('/admin');
  await expect(page.getByTestId('received-total')).toContainText('R$\u00a04.573,84');
  await expectHealthy(page);

  await page.getByRole('button', { name: 'Contribuições' }).click();
  await page.getByRole('button', { name: /^Detalhes/ }).click();
  const row = page.locator(`[data-order="${pixAutoOrder.id}"]`);
  await expect(row).toContainText('Pix Automático em 3x');
  await expect(row.getByTestId('pix-auto-progress')).toContainText(
    /1\/3 parcelas pagas · R\$\s123,34 de R\$\s370,00/,
  );
  await expectHealthy(page);

  await row.getByTestId('cancel-pix-auto').click();
  const dialog = page.getByRole('dialog', { name: 'Cancelar próximas parcelas?' });
  await expect(dialog).toBeVisible();
  await expectHealthy(page);
  await dialog.getByTestId('confirm-cancel-pix-auto').click();
  await expect(dialog).toBeHidden();
  expect(cancelled).toBe(true);
  await expect(row.getByTestId('pix-auto-progress')).toContainText('Débito automático cancelado');
  await expect(row.getByTestId('cancel-pix-auto')).toHaveCount(0);
});

test('o diálogo de apagar dados diz o que some e o que fica, e é acessível', async ({ page }) => {
  await mockAdmin(page);
  await page.goto('/admin');
  await page.getByRole('button', { name: 'Contribuições' }).click();
  await page.getByRole('button', { name: /^Detalhes/ }).click();
  await page.getByRole('button', { name: /^Apagar dados pessoais/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Apagar os dados pessoais?' });
  await expect(dialog).toContainText('Nome completo, e-mail');
  await expect(dialog).toContainText('Presentes, valores, forma de pagamento e datas');
  await expectHealthy(page);
  await dialog.getByRole('button', { name: 'Cancelar' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText('maria@example.com')).toBeVisible();
});

test('oculta um recado depois de confirmar e mostra de novo', async ({ page }) => {
  await mockAdmin(page);
  await page.goto('/admin');
  await page.getByRole('button', { name: 'Mural', exact: true }).click();
  await page.getByRole('button', { name: /^Ocultar o recado/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Ocultar este recado?' });
  await expect(dialog).toContainText('Felicidades!');
  await dialog.getByRole('button', { name: 'Ocultar do mural' }).click();
  await expect(dialog).toBeHidden();
  const restore = page.getByRole('button', { name: /^Mostrar de novo/ });
  await expect(restore).toBeFocused();
  await expectHealthy(page);
  await restore.click();
  await expect(page.getByRole('button', { name: /^Ocultar o recado/ })).toBeVisible();
});

test('desfaz a ocultação quando o servidor recusa', async ({ page }) => {
  await mockAdmin(page, 500);
  await page.goto('/admin');
  await page.getByRole('button', { name: 'Mural', exact: true }).click();
  await page.getByRole('button', { name: /^Ocultar o recado/ }).click();
  await page.getByRole('button', { name: 'Ocultar do mural' }).click();
  await expect(page.locator('main').getByRole('alert')).toContainText('O servidor tropeçou.');
  await expect(page.getByRole('button', { name: /^Ocultar o recado/ })).toBeVisible();
});

test('sem sessão, abre o login por código de 6 dígitos, entra e permite sair', async ({ page }) => {
  let loggedIn = false;
  await page.route('**/api/admin/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/request-code')) {
      await route.fulfill({ status: 202, json: { received: true } });
      return;
    }
    if (path.endsWith('/auth/verify-code')) {
      loggedIn = true;
      await route.fulfill({ json: { email: 'john@example.com', role: 'couple' } });
      return;
    }
    if (path.endsWith('/auth/logout')) {
      loggedIn = false;
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    if (!loggedIn) {
      await route.fulfill({
        status: 401,
        contentType: 'application/problem+json',
        json: {
          type: 'urn:nossafase:error:unauthorized',
          title: 'Não autorizado',
          status: 401,
          detail: 'Entre com a sua conta para continuar.',
        },
      });
      return;
    }
    await route.fulfill({
      json: path.endsWith('/auth/me') ? { email: 'john@example.com', role: 'couple' } : summary,
    });
  });

  await page.goto('/admin');
  await expect(page.getByTestId('admin-login')).toBeVisible();
  await expectHealthy(page);

  await page.getByTestId('admin-email').fill('john@example.com');
  await page.getByTestId('admin-request-code').click();
  await expect(page.getByTestId('admin-code')).toBeFocused();
  await expectHealthy(page);

  await page.getByTestId('admin-code').fill('123456');
  await page.getByTestId('admin-verify-code').click();
  await expect(page.getByText('R$ 4.820,50')).toBeVisible();
  await expect(page.getByTestId('admin-logout')).toBeVisible();

  await page.getByTestId('admin-logout').click();
  await expect(page.getByTestId('admin-login')).toBeVisible();
});

test('compradores: lista, edita contato e é acessível', async ({ page }) => {
  await mockAdmin(page);
  await page.goto('/admin');
  await page.getByRole('button', { name: 'Compradores' }).click();
  await expect(page.getByRole('rowheader').getByText('Maria Convidada')).toBeVisible();
  await expect(page.getByText('(21) 99999-8888')).toBeVisible();
  await expectHealthy(page);

  await page.getByTestId('edit-buyer').click();
  const dialog = page.getByRole('dialog', { name: 'Editar comprador' });
  await expect(dialog).toBeVisible();
  await expectHealthy(page);
  await dialog.getByTestId('edit-buyer-name').fill('Maria Clara');
  await dialog.getByTestId('save-buyer').click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('rowheader').getByText('Maria Clara')).toBeVisible();

  await page.getByTestId('promote-buyer-invited').click();
  await expect(page.getByTestId('buyer-linked-badge')).toBeVisible();

  await page.getByRole('button', { name: 'Convidados' }).click();
  await expect(page.getByTestId('guests-dual-counters')).toContainText('2.00 / 150');
  await expectHealthy(page);

  await page.getByRole('button', { name: 'WhatsApp' }).click();
  await expect(page.getByTestId('wa-history-table')).toContainText('Maria Convidada');
  await page.getByTestId('wa-dispatch-button').click();
  await expect(page.getByTestId('wa-dispatch-summary')).toContainText('1 enviada(s)');
  await expectHealthy(page);
});

/** Sem simulação: o site de teste roda com `admin_auth_mode=dev`. */
test.describe('painel de verdade, com pedido feito no site', () => {
  /** Faz um pedido com recado dourado e devolve o id. */
  async function placeOrder(page: Page, nickname: string, message: string): Promise<string> {
    await enter(page, '/lojinha');
    await chooseItem(page, 'Kit Emergência Queimei o Jantar', '40');
    await openBag(page);
    await writeMessage(page, 'gold', message, nickname);
    await fillPayer(page);
    await page.getByTestId('pay').click();
    await expect(page).toHaveURL(/\/pedido\/[\da-f-]{36}$/);
    return orderIdOf(page);
  }

  /** Abre a lista e carrega páginas até achar o pedido: os outros testes também criam os seus. */
  async function findOrder(page: Page, id: string): Promise<Locator> {
    await page.goto('/admin');
    await page.getByRole('button', { name: 'Contribuições' }).click();
    const row = page.locator(`[data-order="${id}"]`);
    const more = page.getByRole('button', { name: 'Carregar mais contribuições' });
    await expect(async () => {
      if ((await row.count()) === 0) {
        await more.click({ timeout: 1000 });
      }
      await expect(row).toBeVisible({ timeout: 1000 });
    }).toPass({ timeout: 20_000 });
    return row;
  }

  /** De onde veio o pedido e o nome que vai para a parede. */
  async function expectFrame(row: Locator, origin: string, frameName: string): Promise<void> {
    await expect(row.locator('[data-label="Origem"]')).toHaveText(origin);
    await expect(row.locator('[data-label="Nome no quadro"]')).toHaveText(frameName);
  }

  test('o pedido aparece com o aceite, é anonimizado pela tela e some do mural', async ({
    page,
  }) => {
    const startedAt = new Date();
    const nickname = unique('Titular');
    const message = unique('Apague depois, por favor.');
    const orderId = await placeOrder(page, nickname, message);
    await confirmPayment(page);
    expect(await (await page.request.get('/api/mural')).text()).toContain(message);

    let row = await findOrder(page, orderId);
    await expectFrame(row, 'Loja', '—');
    await expect(row).toContainText(nickname);
    await expect(row).toContainText(PAYER.name);
    await expect(row).toContainText('R$\u00a090,00');
    await row.getByRole('button', { name: /^Detalhes/ }).click();
    await expect(row).toContainText(PAYER.email);
    await expect(row).toContainText(message);
    // Data de antes e de depois: o teste pode atravessar a meia-noite.
    const days = [startedAt, new Date()].map((date) =>
      date.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo' }),
    );
    await expect(row.getByTestId('privacy-acceptance')).toHaveText(
      new RegExp(`Versão ${PRIVACY_VERSION}, em (${days.join('|')}), \\d{2}:\\d{2}`),
    );

    await row.getByRole('button', { name: /^Apagar dados pessoais/ }).click();
    const dialog = page.getByRole('dialog', { name: 'Apagar os dados pessoais?' });
    await expect(dialog).toContainText(nickname);
    await expect(dialog).toContainText('Não tem volta.');
    await dialog.getByRole('button', { name: 'Apagar de vez' }).click();
    await expect(dialog).toBeHidden();
    await expect(row.getByTestId('anonymized-at')).toContainText('Apagados em');

    // Vale o que o servidor guardou, não só o que a tela mostra: abre o painel de novo.
    row = await findOrder(page, orderId);
    await row.getByRole('button', { name: /^Detalhes/ }).click();
    await expect(row).toContainText('Dados apagados');
    await expect(row).toContainText('R$\u00a090,00');
    await expect(row.getByTestId('privacy-acceptance')).toContainText(PRIVACY_VERSION);
    for (const personal of [nickname, message, PAYER.name, PAYER.email]) {
      await expect(row).not.toContainText(personal);
    }
    await expect(row.getByTestId('anonymize-order')).toHaveCount(0);
    await expectHealthy(page);

    const mural = await (await page.request.get('/api/mural')).text();
    expect(mural).not.toContain(message);
    expect(mural).not.toContain(nickname);
    await page.goto(`/pedido/${orderId}`);
    await expect(page.getByRole('heading', { name: 'Pedido não encontrado' })).toBeVisible();
  });

  test('o presente do quadro mostra a origem e o nome para a parede, que some ao apagar os dados', async ({
    page,
  }) => {
    const frameName = unique('Padrinhos');
    await openQuadro(page);
    await chooseGift(page, '100', frameName);
    await fillPayer(page);
    await payQuadro(page);
    await confirmPayment(page);
    const orderId = orderIdOf(page);

    let row = await findOrder(page, orderId);
    await expectFrame(row, 'Quadro', frameName);
    await expect(row).toContainText(PAYER.name);
    await expect(row).toContainText('R$\u00a0100,00');
    await row.getByRole('button', { name: /^Detalhes/ }).click();
    await expect(row).toContainText(PAYER.email);
    await expectHealthy(page);

    await row.getByRole('button', { name: /^Apagar dados pessoais/ }).click();
    const dialog = page.getByRole('dialog', { name: 'Apagar os dados pessoais?' });
    await expect(dialog).toContainText('Nome no quadro');
    await dialog.getByRole('button', { name: 'Apagar de vez' }).click();
    await expect(dialog).toBeHidden();
    await expect(row.getByTestId('anonymized-at')).toContainText('Apagados em');
    // Nem o diálogo fechado guarda o nome apagado na tela.
    expect(await page.content()).not.toContain(frameName);

    row = await findOrder(page, orderId);
    await expectFrame(row, 'Quadro', '—');
    await expect(row).toContainText('Dados apagados');
    await page.goto(`/quadro/pedido/${orderId}`);
    await expect(page.getByRole('heading', { name: 'Pedido não encontrado' })).toBeVisible();
    expect(await page.content()).not.toContain(frameName);
  });

  test('pedido que ainda espera pagamento não é apagado, e o painel diz por quê', async ({
    page,
  }) => {
    const nickname = unique('Apressado');
    const orderId = await placeOrder(page, nickname, unique('Ainda não paguei.'));
    const row = await findOrder(page, orderId);
    await row.getByRole('button', { name: /^Detalhes/ }).click();
    await row.getByRole('button', { name: /^Apagar dados pessoais/ }).click();
    await page.getByRole('button', { name: 'Apagar de vez' }).click();
    await expect(row.getByTestId('anonymize-error')).toContainText(
      'Nada foi apagado: este pedido ainda espera pagamento.',
    );
    await expect(row).toContainText(nickname);
    await expect(row).toContainText(PAYER.email);
  });
});
