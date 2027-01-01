import { expect, type Page, test } from '@playwright/test';

import { PRIVACY_VERSION } from '../src/app/core/legal/legal';
import {
  ORDER_ID,
  orderJson,
  pixAutomaticPlanJson,
  quadroOrderJson,
} from '../src/app/testing/fixtures';
import {
  CARDS,
  chooseItem,
  confirmPayment,
  CPF,
  enter,
  expectHealthy,
  expectNoTrace,
  expectSerious,
  fillPayer,
  followPage,
  openBag,
  orderIdOf,
  PAYER,
  startButton,
} from './support';

const DINNER = 'Jantar Chique com Porção Minúscula';
/** O gateway simulado reserva o valor neste cartão e recusa na hora de cobrar. */
const REFUSED_ON_CAPTURE = '4000000000000028';

/** Cria o pedido pela API, com o cookie deste navegador, e abre a página dele. */
async function openOrder(page: Page, payment: object): Promise<void> {
  const created = await page.request.post('/api/orders', {
    headers: { 'Idempotency-Key': crypto.randomUUID() },
    data: {
      immortal_tier: 'none',
      message: null,
      nickname: null,
      privacy_version: PRIVACY_VERSION,
      lines: [{ item_id: 'jantar-romantico', amount: '50.00' }],
      payer: { full_name: PAYER.name, cpf: CPF, email: PAYER.email, phone: PAYER.phone },
      payment,
    },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { readonly id: string };
  await page.goto(`/pedido/${id}`);
}

function twoCards(first: string, second: string): object {
  const share = (number: string, amount: string): object => ({
    amount,
    installments: 1,
    card: {
      holder_name: 'MARIA C TESTE',
      number,
      expiry_month: '12',
      expiry_year: '2040',
      cvv: '123',
    },
  });
  return {
    method: 'two_cards',
    cards: [share(first, '20.00'), share(second, '30.00')],
    billing: { postal_code: '01310100', address_number: '100' },
  };
}

test('Pix do começo ao fim: Mochila, QR Code, recarregar e Level Up', async ({ page }) => {
  const trail = followPage(page);
  await enter(page, '/lojinha');
  await chooseItem(page, 'Air Fryer Nível 100', '65');
  await openBag(page);
  await expect(page.getByTestId('bag-line')).toHaveCount(1);
  await page.getByRole('button', { name: 'Hoje não' }).click();
  await expect(page.getByTestId('upsell')).toBeHidden();

  await page.getByTestId('pay').click();
  await expect(page.getByTestId('problems')).toBeFocused();
  await expectHealthy(page);

  await fillPayer(page);
  await page.getByTestId('pay').click();
  await expect(page.getByRole('heading', { name: 'Aguardando pagamento via Pix' })).toBeFocused();
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
  await expect(page.getByTestId('pix-code')).not.toHaveValue('');
  await expectSerious(page.getByTestId('order-pending'));
  await expectHealthy(page);

  await page.reload();
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
  await expect(page.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, 1 presente');
  await confirmPayment(page);
  await expect(page.getByRole('heading', { name: /Level Up/ })).toBeVisible();
  await expect(page.locator('app-level-up')).toContainText('O recibo é enviado para o seu e-mail.');
  await expect(page.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, vazia');
  // A chuva de pixels tem o próprio teste, logo abaixo.
  await expect(page.locator('pm-pixel-burst i')).toHaveCount(0);
  await expectHealthy(page);
  await expectNoTrace(page, trail);
});

test('a festa da confirmação não deixa a página rolar para o lado', async ({ page }) => {
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  await expect(page.getByRole('heading', { name: 'Aguardando pagamento via Pix' })).toBeFocused();
  // A chuva dura um segundo: mede a cada quadro e guarda a maior sobra.
  await page.evaluate(() => {
    const root = document.documentElement;
    const measure = (): void => {
      const overflow = root.scrollWidth - root.clientWidth;
      root.dataset['overflow'] = `${Math.max(overflow, Number(root.dataset['overflow'] ?? 0))}`;
      if (document.querySelector('pm-pixel-burst i')) {
        root.dataset['party'] = 'yes';
      }
      requestAnimationFrame(measure);
    };
    measure();
  });
  await confirmPayment(page);
  await expect(page.locator('html')).toHaveAttribute('data-party', 'yes');
  await expect(page.locator('pm-pixel-burst i')).toHaveCount(0);
  await expect(page.locator('html')).toHaveAttribute('data-overflow', '0');
});

test('o código Pix é copiado inteiro com um toque', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  const code = await page.getByTestId('pix-code').inputValue();
  expect(code).not.toBe('');
  await page.getByRole('button', { name: 'Copiar código Pix' }).click();
  await expect(page.getByRole('button', { name: 'Código copiado' })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(code);
});

test('Pix pago com a aba fechada: a Mochila percebe e esvazia', async ({ page, context }) => {
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  await expect(page.getByRole('heading', { name: 'Aguardando pagamento via Pix' })).toBeFocused();
  const orderId = orderIdOf(page);
  await page.close();
  const confirmed = await context.request.post(`/api/dev/orders/${orderId}/confirm`);
  expect(confirmed.status()).toBe(204);

  const later = await context.newPage();
  await later.goto('/mochila');
  await expect(later.getByTestId('paid-notice')).toContainText('Pagamento confirmado!');
  await expect(later.getByText('Só tem vento aqui dentro.')).toBeVisible();
  await expect(later.getByTestId('pay')).toBeHidden();
  await expectHealthy(later);
  await later.getByRole('link', { name: 'Ir para a lojinha' }).click();
  // Aba nova, que entrou direto pela Mochila: a tela de título ainda não tinha aparecido.
  await startButton(later).click();
  await expect(later.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, vazia');
});

test('Pix criado sem código: o QR Code aparece sozinho quando fica pronto', async ({ page }) => {
  let reads = 0;
  await page.route(/\/api\/orders(\/[\da-f-]{36})?$/, async (route) => {
    const response = await route.fetch();
    if (route.request().method() === 'GET') {
      reads += 1;
    }
    if (reads > 2) {
      await route.fulfill({ response });
      return;
    }
    const order = (await response.json()) as object;
    await route.fulfill({ response, json: { ...order, pix: null } });
  });
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  await expect(page.getByText('aparecerá aqui em instantes')).toBeVisible();
  await expectSerious(page.getByTestId('order-pending'));
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible({ timeout: 12_000 });
});

test('boleto: linha digitável, cópia só dos dígitos, código de barras e confirmação', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  // O leitor precisa de barras pretas no branco também para quem usa o tema escuro.
  await page.emulateMedia({ colorScheme: 'dark' });
  await openOrder(page, { method: 'boleto' });
  await expect(page.getByRole('heading', { name: 'Aguardando pagamento do boleto' })).toBeVisible();
  await expect(page.getByText(/^Pague até \d{2}\/\d{2}\/\d{4}/)).toBeVisible();
  await expectSerious(page.getByTestId('order-pending'));
  await expectHealthy(page);

  const barcode = page.getByRole('img', { name: 'Código de barras do boleto' });
  await expect(barcode).toBeVisible();
  await expect(barcode.locator('path')).toHaveCSS('fill', 'rgb(0, 0, 0)');
  await expect(barcode.locator('..')).toHaveCSS('background-color', 'rgb(255, 255, 255)');

  const line = await page.getByTestId('boleto-line').inputValue();
  await page.getByRole('button', { name: 'Copiar linha digitável' }).click();
  await expect(page.getByRole('button', { name: 'Linha digitável copiada' })).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toMatch(/^\d{47}$/);
  expect(copied).toBe(line.replace(/\D/g, ''));

  await confirmPayment(page);
  await expect(page.locator('app-level-up')).toContainText('pago com boleto');
});

test('boleto criado sem a linha digitável: ela aparece sozinha quando fica pronta', async ({
  page,
}) => {
  let reads = 0;
  await page.route(/\/api\/orders\/[\da-f-]{36}$/, async (route) => {
    const response = await route.fetch();
    reads += 1;
    if (reads > 2) {
      await route.fulfill({ response });
      return;
    }
    const order = (await response.json()) as object;
    await route.fulfill({ response, json: { ...order, boleto: null } });
  });
  await openOrder(page, { method: 'boleto' });
  await expect(page.getByText('O boleto está sendo gerado')).toBeVisible();
  await expectSerious(page.getByTestId('order-pending'));
  await expect(page.getByTestId('boleto-line')).toBeVisible({ timeout: 12_000 });
});

test('dois cartões aprovados: a página confirma e diz quanto foi em cada um', async ({ page }) => {
  await openOrder(page, twoCards(CARDS.visa, CARDS.mastercard));
  await expect(page.getByRole('heading', { name: /Pagamento confirmado/ })).toBeVisible({
    timeout: 15_000,
  });
  await expect(page.locator('app-level-up')).toContainText(
    /dois cartões de crédito \(R\$\s20,00 à vista \+ R\$\s30,00 à vista\)/,
  );
});

test('dois cartões, com um recusado na cobrança: nenhum dos dois fica cobrado', async ({
  page,
}) => {
  await openOrder(page, twoCards(CARDS.visa, REFUSED_ON_CAPTURE));
  const ending = page.getByTestId('order-ending');
  await expect(ending).toContainText('nada ficou cobrado em nenhum dos dois', { timeout: 15_000 });
  await expectSerious(ending);
});

test('dois cartões à espera: mostra a divisão e que é tudo ou nada', async ({ page }) => {
  const id = '0198a5b2-1111-7000-8000-000000000001';
  await page.route(`**/api/orders/${id}`, (route) =>
    route.fulfill({
      json: {
        ...orderView(id, 'pending', 'two_cards'),
        cards: [
          { amount: '20.00', installments: 1 },
          { amount: '30.00', installments: 3 },
        ],
      },
    }),
  );
  await page.goto(`/pedido/${id}`);
  await expect(
    page.getByRole('heading', { name: 'Processando pagamento nos dois cartões' }),
  ).toBeVisible();
  await expect(page.getByTestId('card-shares')).toContainText(/R\$\s20,00 à vista/);
  await expect(page.getByTestId('card-shares')).toContainText(/R\$\s30,00 em 3x/);
  await expectSerious(page.getByTestId('order-pending'));
  await expectHealthy(page);
});

test('dois cartões desfeitos com a página aberta: o foco vai para o resultado', async ({
  page,
}) => {
  const id = '0198a5b2-1111-7000-8000-000000000001';
  let status = 'pending';
  await page.route(`**/api/orders/${id}`, (route) =>
    route.fulfill({ json: orderView(id, status, 'two_cards') }),
  );
  await page.goto(`/pedido/${id}`);
  await expect(
    page.getByRole('heading', { name: 'Processando pagamento nos dois cartões' }),
  ).toBeVisible();
  status = 'declined';
  await expect(page.getByRole('heading', { name: 'Pagamento não autorizado' })).toBeFocused({
    timeout: 12_000,
  });
});

function orderView(id: string, status: string, method: string): object {
  return {
    id,
    status,
    origin: 'shop',
    frame_name: null,
    total: '50.00',
    gifts_total: '50.00',
    immortal_total: '0.00',
    method,
    installments: 1,
    lines: [{ item_id: 'jantar-romantico', name: DINNER, amount: '50.00', overkill: false }],
    immortal_tier: 'none',
    pix: null,
    boleto: null,
    pix_automatic: null,
    cards: [],
    created_at: '2027-01-01T12:00:00Z',
    paid_at: null,
    refund: null,
  };
}

for (const [status, method, title] of [
  ['declined', 'credit_card', 'Pagamento não autorizado'],
  ['expired', 'pix', 'Prazo do Pix expirado'],
  ['expired', 'credit_card', 'Pagamento não confirmado'],
  ['declined', 'two_cards', 'Pagamento não autorizado'],
  ['expired', 'boleto', 'Boleto vencido'],
  ['expired', 'pix_automatic', 'Prazo do Pix Automático expirado'],
  ['refunded', 'pix', 'Pagamento estornado'],
  ['refunded', 'pix_automatic', 'Pagamento estornado'],
  ['refunded', 'boleto', 'Pagamento estornado'],
] as const) {
  test(`pedido ${status}, ${method}: texto claro, sem piada, e o próximo passo`, async ({
    page,
  }) => {
    const id = '0198a5b2-1111-7000-8000-000000000001';
    // O gateway simulado só confirma: os outros desfechos chegam pelo webhook do Asaas.
    await page.route(`**/api/orders/${id}`, (route) =>
      route.fulfill({ json: orderView(id, status, method) }),
    );
    await page.goto(`/pedido/${id}`);
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
    await expectSerious(page.getByTestId('order-ending'));
    await expectHealthy(page);
    await expect(
      page.getByTestId('order-ending').getByRole('link', {
        name: status === 'refunded' ? 'Voltar à lojinha' : 'Voltar à Mochila',
      }),
    ).toBeVisible();
  });
}

test('em outro navegador, o pedido de alguém não abre', async ({ page, browser }) => {
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();

  const stranger = await browser.newContext();
  const visit = await stranger.newPage();
  await visit.goto(page.url());
  await expect(visit.getByRole('heading', { name: 'Pedido não encontrado' })).toBeVisible();
  await expect(visit.locator('main')).not.toContainText(DINNER);
  await expectSerious(visit.getByTestId('order-ending'));
  await stranger.close();
});

test('Pix Automático pendente e confirmado: QR da 1ª parcela, cronograma e tabela de parcelas', async ({
  page,
}) => {
  await openOrder(page, { method: 'pix_automatic', installments: 3 });
  await expect(
    page.getByRole('heading', { name: 'Aguardando 1ª parcela do Pix Automático' }),
  ).toBeVisible();
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
  await expect(page.getByTestId('pix-auto-schedule')).toContainText('Parcela 1 de 3 agora');
  await expectSerious(page.getByTestId('order-pending'));
  await expectHealthy(page);

  await confirmPayment(page);
  const plan = page.getByTestId('pix-auto-plan');
  await expect(plan).toBeVisible();
  await expect(plan.getByTestId('pix-auto-progress')).toContainText('1 de 3 parcelas pagas');
  await expect(plan.locator('tbody tr')).toHaveCount(3);
  await expectSerious(plan);
  await expectHealthy(page);
});

test('Pix Automático em tela de 320 px: situação de cada parcela visível, sem rolar de lado', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const plan = pixAutomaticPlanJson({ status: 'refused', next_due_date: null });
  await page.route(`**/api/orders/${ORDER_ID}`, (route) =>
    route.fulfill({
      json: {
        ...orderJson,
        status: 'paid',
        method: 'pix_automatic',
        installments: 3,
        pix: null,
        pix_automatic: plan,
        paid_at: '2027-01-01T00:05:00Z',
      },
    }),
  );
  await page.goto(`/pedido/${ORDER_ID}`);
  const section = page.getByTestId('pix-auto-plan');
  await expect(section).toBeVisible();
  // Em bloco no celular, a tabela continua sendo uma tabela para o leitor de tela.
  await expect(section.getByRole('rowheader')).toHaveCount(3);
  const overflowing = await section.evaluate((element) => {
    const { right } = element.getBoundingClientRect();
    return Array.from(element.querySelectorAll('.badge, .row-status, td'))
      .filter((child) => child.getBoundingClientRect().right > right)
      .map((child) => child.textContent);
  });
  expect(overflowing).toEqual([]);
  await expectHealthy(page);
});

for (const status of ['pending', 'paid'] as const) {
  test(`presente do quadro (${status}) aberto em /pedido vai para a tela dele sem piscar erro`, async ({
    page,
  }) => {
    await page.addInitScript(() => {
      const seen: string[] = [];
      Object.assign(window, { flashedAlerts: seen });
      new MutationObserver(() => {
        for (const alert of document.querySelectorAll('[role="alert"]')) {
          const text = alert.textContent.trim();
          if (text !== '') {
            seen.push(text);
          }
        }
      }).observe(document, { childList: true, subtree: true });
    });
    await page.route(`**/api/orders/${ORDER_ID}`, (route) =>
      route.fulfill({
        json:
          status === 'paid'
            ? { ...quadroOrderJson, status: 'paid', pix: null, paid_at: '2027-01-01T00:05:00Z' }
            : quadroOrderJson,
      }),
    );
    await page.goto(`/pedido/${ORDER_ID}`);
    await expect(page).toHaveURL(new RegExp(`/quadro/pedido/${ORDER_ID}$`));
    await expect(
      status === 'paid'
        ? page.getByRole('heading', { name: /Você está no quadro!/ })
        : page.getByTestId('order-pending'),
    ).toBeVisible();
    await expect(page.getByTestId('pills')).toHaveCount(0);
    expect(await page.evaluate(() => Reflect.get(window, 'flashedAlerts') as string[])).toEqual([]);
  });
}
