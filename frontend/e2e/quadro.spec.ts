import { readFile } from 'node:fs/promises';

import { expect, type Locator, type Page, test } from '@playwright/test';

import { PRIVACY_VERSION } from '../src/app/core/legal/legal';
import { ORDER_ID, orderJson, quadroOrderJson } from '../src/app/testing/fixtures';
import {
  CARDS,
  chooseCard,
  chooseGift,
  chooseItem,
  collectErrors,
  confirmPayment,
  CPF,
  enter,
  expectHealthy,
  expectNoSideScroll,
  expectNoTrace,
  expectSerious,
  fillCard,
  fillPayer,
  followPage,
  gate,
  openQuadro,
  orderIdOf,
  PAYER,
  payQuadro,
  startButton,
  unique,
} from './support';

const INVITE = 'SEU NOME GIGANTE AQUI';
const GENERIC_NAME = 'APOIADOR(A) OFICIAL';
const PIX_TITLE = 'Aguardando pagamento via Pix';

function amountField(page: Page): Locator {
  return page.getByLabel('Quanto você quer dar?');
}

function nameField(page: Page): Locator {
  return page.getByLabel('Nome(s) para o quadro (opcional)');
}

function preview(page: Page): Locator {
  return page.getByTestId('quadro-preview');
}

function mute(page: Page): Locator {
  return page.getByRole('button', { name: 'Mudo' });
}

function storyLink(page: Page): Locator {
  return page.getByRole('link', { name: /^Não conhece nossa história\?/ });
}

/** As linhas do nome gigante, emendadas. */
async function wallName(page: Page): Promise<string> {
  return (await page.getByTestId('giant-name').locator('.line').allTextContents()).join(' ');
}

/** O nome está na parede e no texto que o leitor de tela lê no lugar do desenho. */
async function expectOnWall(page: Page, name: string): Promise<void> {
  await expect.poll(() => wallName(page)).toBe(name);
  await expect(page.getByText(`e em letras gigantes: ${name}.`)).toBeAttached();
}

/** O quadro à espera de alguém, como na primeira visita. */
async function expectBlank(page: Page): Promise<void> {
  await expect(amountField(page)).toHaveValue('');
  await expect(nameField(page)).toHaveValue('');
  await expect.poll(() => wallName(page)).toBe(INVITE);
  await expect(preview(page)).not.toHaveAttribute('data-tier');
  await expect(page.getByTestId('continue')).toBeDisabled();
}

/** Do valor ao código Pix, pela tela. */
async function giveByPix(page: Page, amount: string, name: string): Promise<void> {
  await chooseGift(page, amount, name);
  await fillPayer(page);
  await payQuadro(page);
  await expect(page.getByRole('heading', { name: PIX_TITLE })).toBeFocused();
  await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
}

/** Cria o presente pela API, com o cookie deste navegador, e abre a página dele. */
async function openGift(page: Page, amount: string, frameName: string | null): Promise<string> {
  const created = await page.request.post('/api/orders/quadro', {
    headers: { 'Idempotency-Key': crypto.randomUUID() },
    data: {
      amount,
      frame_name: frameName,
      privacy_version: PRIVACY_VERSION,
      payer: { full_name: PAYER.name, cpf: CPF, email: PAYER.email, phone: PAYER.phone },
      payment: { method: 'pix' },
    },
  });
  expect(created.status()).toBe(201);
  const { id } = (await created.json()) as { readonly id: string };
  await page.goto(`/quadro/pedido/${id}`);
  await expect(page.getByRole('heading', { name: PIX_TITLE })).toBeVisible();
  return id;
}

/** O pagamento cai no banco, sem ninguém tocar na página. */
async function confirmOutside(page: Page, orderId: string): Promise<void> {
  const confirmed = await page.context().request.post(`/api/dev/orders/${orderId}/confirm`);
  expect(confirmed.status()).toBe(204);
}

/** O que o convidado ouve: a situação de cada AudioContext e se alguma nota já começou. */
interface Sound {
  readonly states: readonly string[];
  readonly playing: boolean;
}
const SILENCE: Sound = { states: [], playing: false };
const MUSIC: Sound = { states: ['running'], playing: true };

/** Anota cada AudioContext criado e cada nota que começa a soar. Chame antes de abrir a página. */
async function watchSound(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const contexts: AudioContext[] = [];
    const notes = { started: 0 };
    Object.assign(window, { sound: { contexts, notes } });
    window.AudioContext = new Proxy(AudioContext, {
      construct(target, args, newTarget) {
        const context = Reflect.construct(target, args, newTarget) as AudioContext;
        contexts.push(context);
        return context;
      },
    });
    const prototype = AudioScheduledSourceNode.prototype;
    prototype.start = new Proxy(prototype.start, {
      apply(target, node, args) {
        notes.started += 1;
        Reflect.apply(target, node, args);
      },
    });
  });
}

async function sound(page: Page): Promise<Sound> {
  return page.evaluate(() => {
    const { contexts, notes } = Reflect.get(window, 'sound') as {
      contexts: AudioContext[];
      notes: { started: number };
    };
    return { states: contexts.map(({ state }) => state), playing: notes.started > 0 };
  });
}

async function saveSouvenir(page: Page): Promise<{ readonly name: string; readonly file: Buffer }> {
  const saved = page.waitForEvent('download');
  await page.getByTestId('save-souvenir').click();
  const download = await saved;
  return { name: download.suggestedFilename(), file: await readFile(await download.path()) };
}

test.describe('entrada e som', () => {
  test('/quadro abre direto: sem PRESS START, pílulas nem Mochila, mudo e acessível', async ({
    page,
  }) => {
    const errors = collectErrors(page);
    await openQuadro(page);
    await expect(page).toHaveTitle(/^Quadro dos Apoiadores/);
    const title = page.getByRole('heading', { level: 1 });
    await expect(title).toHaveText('Quadro dos Apoiadores');
    await expect(title).toBeInViewport({ ratio: 1 });
    await expect(gate(page)).toHaveCount(0);
    await expect(page.getByTestId('pills')).toHaveCount(0);
    await expect(page.getByRole('link', { name: /Mochila|Voltar ao site/ })).toHaveCount(0);
    await expectBlank(page);

    await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');
    const controls = page.getByRole('region', { name: 'Som' }).getByRole('button');
    await expect(controls).toHaveCount(2);
    for (const control of await controls.all()) {
      await expect(control).toBeInViewport({ ratio: 1 });
      const box = await control.boundingBox();
      expect(box?.width).toBeGreaterThanOrEqual(44);
      expect(box?.height).toBeGreaterThanOrEqual(44);
    }
    await expectHealthy(page);
    expect(errors).toEqual([]);
  });

  test('em tela de 320 px, o título não parte palavras no meio', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 568 });
    await openQuadro(page);
    await page.evaluate(() => document.fonts.ready);
    const rows = await page.getByRole('heading', { level: 1 }).evaluate((heading) => {
      const node = heading.firstChild;
      if (!(node instanceof Text)) {
        return [];
      }
      const range = document.createRange();
      const lines: string[] = [];
      let current = '';
      let lastTop: number | null = null;
      for (let index = 0; index < node.length; index += 1) {
        range.setStart(node, index);
        range.setEnd(node, index + 1);
        const { top } = range.getBoundingClientRect();
        if (lastTop !== null && Math.abs(top - lastTop) > 4) {
          lines.push(current.trim());
          current = '';
        }
        lastTop = top;
        current += node.data[index] ?? '';
      }
      if (current.trim() !== '') {
        lines.push(current.trim());
      }
      return lines.filter(Boolean);
    });
    expect(rows.join(' ')).toBe('Quadro dos Apoiadores');
    await expectNoSideScroll(page);
  });

  test('o som do quadro só toca depois de ligado no botão', async ({ page }) => {
    await watchSound(page);
    await openQuadro(page);
    // O primeiro toque libera o áudio do navegador, e a faixa do valor teria a moedinha dela.
    await amountField(page).click();
    await amountField(page).fill('1000');
    await expect(page.getByTestId('reaction')).toContainText('Lendário!');
    await expect(page.getByRole('button', { name: 'Música' })).toBeDisabled();
    expect(await sound(page)).toEqual(SILENCE);

    await mute(page).click();
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'false');
    await expect(page.getByRole('button', { name: 'Música' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect.poll(() => sound(page)).toEqual(MUSIC);
  });

  test('"Não conhece nossa história?" leva ao site principal, que volta ao normal', async ({
    page,
  }) => {
    const errors = collectErrors(page);
    const robots = page.locator('meta[name="robots"]');
    await watchSound(page);
    await openQuadro(page);
    await expect(robots).toHaveAttribute('content', 'index, follow');
    await storyLink(page).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(startButton(page)).toBeFocused();
    await expect(robots).toHaveAttribute('content', 'noindex, nofollow');
    expect(await sound(page)).toEqual(SILENCE);

    await startButton(page).click();
    await expect(gate(page)).toHaveCount(0);
    await expect(page.getByTestId('pills')).toBeVisible();
    await expect(page.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, vazia');
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'false');
    await expect.poll(() => sound(page)).toEqual(MUSIC);
    expect(errors).toEqual([]);
  });

  test('quem já usava o site reencontra nele o som e a Mochila que deixou', async ({ page }) => {
    await enter(page, '/lojinha');
    await chooseItem(page, 'Kit Emergência Queimei o Jantar', '40');
    await mute(page).click();
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');

    await openQuadro(page);
    await mute(page).click();
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'false');
    await storyLink(page).click();
    await startButton(page).click();
    await expect(gate(page)).toHaveCount(0);
    // Ligado no quadro, o som vale só no quadro.
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, 1 presente');
  });

  test('o rodapé da página inicial leva ao quadro, que cala a música', async ({ page }) => {
    await watchSound(page);
    await enter(page);
    await expect.poll(() => sound(page)).toEqual(MUSIC);
    const link = page.getByRole('contentinfo').getByRole('link', { name: 'Quadro dos Apoiadores' });
    await link.scrollIntoViewIfNeeded();
    expect((await link.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await link.click();
    await expect(page).toHaveURL(/\/quadro$/);
    const title = page.getByRole('heading', { level: 1 });
    await expect(title).toHaveText('Quadro dos Apoiadores');
    await expect(title).toBeInViewport({ ratio: 1 });
    await expect(page.getByTestId('pills')).toHaveCount(0);
    await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');
    await expect.poll(async () => (await sound(page)).states).toEqual(['suspended']);
    // Quem já está na página não precisa do link para ela.
    await expect(link).toHaveCount(0);
  });

  for (const [label, path] of [
    ['Política de Privacidade', '/privacidade'],
    ['Termos de Uso', '/termos'],
  ] as const) {
    test(`sair do quadro para ${path} continua mudo no primeiro toque`, async ({ page }) => {
      await watchSound(page);
      await openQuadro(page);
      await page.getByRole('contentinfo').getByRole('link', { name: label }).click();
      await expect(page).toHaveURL(new RegExp(`${path}$`));
      await expect(page.getByRole('heading', { level: 1, name: label })).toBeVisible();
      await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');
      // O primeiro toque na página legal também não pode acordar a música no salão.
      await page.getByRole('navigation', { name: 'Índice' }).getByRole('link').first().click();
      await expect(mute(page)).toHaveAttribute('aria-pressed', 'true');
      expect(await sound(page)).toEqual(SILENCE);
    });
  }
});

test.describe('valor e nome', () => {
  test('R$ 2,00 rende zoeira e trava o avanço, e acima do teto também não passa', async ({
    page,
  }) => {
    await openQuadro(page);
    const next = page.getByTestId('continue');
    await amountField(page).fill('2');
    await expect(page.getByTestId('reaction')).toHaveText(
      'Por nós, até R$ 1 já entrava no quadro — mas o site de pagamento faz bico abaixo de R$ 5,00!',
    );
    await expect(page.getByText('O valor mínimo é R$ 5,00.')).toBeVisible();
    await expect(next).toBeDisabled();
    await expect(next).toHaveAccessibleDescription(
      'Para continuar, informe um valor a partir de R$ 5,00.',
    );
    // O "Ir" do teclado do celular também envia o formulário.
    await amountField(page).press('Enter');
    await nameField(page).press('Enter');
    await expect(page).toHaveURL(/\/quadro$/);
    await expect(page.getByTestId('payment-section')).toHaveCount(0);
    await expectHealthy(page);

    await amountField(page).fill('4,99');
    await expect(next).toBeDisabled();
    await amountField(page).fill('9999999');
    await expect(page.getByText(/^Haja amor! O máximo por pedido é R\$\s/)).toBeVisible();
    await expect(preview(page)).not.toHaveAttribute('data-tier');
    await expect(next).toBeDisabled();
    await expect(next).toHaveAccessibleDescription(/^Para continuar, informe um valor até R\$\s/);

    await amountField(page).fill('5');
    await expect(page.getByTestId('reaction')).toContainText('Presente raiz!');
    await expect(next).toBeEnabled();
    await amountField(page).press('Enter');
    await expect(page.getByTestId('payment-section')).toBeVisible();
  });

  for (const [kind, name] of [
    ['letras largas', 'W'.repeat(60)],
    ['emojis', '👑'.repeat(30)],
    ['acentos e cedilha', 'Família Conceição, Ágata ÇÁÃÊÕ, João & Gigi Prado (Apoiador)'],
  ] as const) {
    test(`o campo cheio de ${kind} cabe na faixa do nome, na prévia e na confirmação`, async ({
      page,
    }) => {
      /** Quantas linhas o nome tem e o que passa da faixa, do lugar dela ou da tela. */
      const measure = async (): Promise<{ lines: number; outside: string[] }> =>
        page.getByTestId('giant-name').evaluate((band) => {
          const leaks = (inner: DOMRect, outer: DOMRect): boolean =>
            inner.left < outer.left - 0.5 ||
            inner.right > outer.right + 0.5 ||
            inner.top < outer.top - 0.5 ||
            inner.bottom > outer.bottom + 0.5;
          const place = band.getBoundingClientRect();
          const lines = [...band.querySelectorAll('.line')];
          const outside: string[] = [];
          for (const ribbon of band.querySelectorAll('.ribbon')) {
            const box = ribbon.getBoundingClientRect();
            if (leaks(box, place) || box.left < 0 || box.right > innerWidth) {
              outside.push('a faixa');
            }
            for (const line of lines) {
              if (leaks(line.getBoundingClientRect(), box)) {
                outside.push(line.textContent);
              }
            }
          }
          return { lines: lines.length, outside };
        });
      await openQuadro(page);
      await nameField(page).fill(name);
      await expect
        .poll(async () => (await wallName(page)).replaceAll(' ', ''))
        .toBe(name.replaceAll(' ', ''));
      // Cheio, o campo não aceita mais nada (só confere nos casos de 60 caracteres reais).
      if (Array.from(name).length === 60) {
        await nameField(page).press('End');
        await nameField(page).pressSequentially('W');
        await expect(nameField(page)).toHaveValue(name);
      }
      const written = await measure();
      expect(written.lines).toBeGreaterThan(1);
      expect(written.outside).toEqual([]);
      await expectNoSideScroll(page);

      await openGift(page, '100.00', name);
      await confirmPayment(page);
      expect(await measure()).toEqual(written);
      await expectNoSideScroll(page);
    });
  }

  test('o nome é gigante, e do mesmo tamanho para qualquer valor', async ({ page }) => {
    await openQuadro(page);
    await nameField(page).fill('João e Maria');
    await expectOnWall(page, 'João e Maria');
    const measure = async (): Promise<{ text: string; font: number; box: number[] }[]> =>
      page
        .getByTestId('giant-name')
        .locator('.ribbon, .line')
        .evaluateAll((parts) =>
          parts.map((part) => {
            const { width, height } = part.getBoundingClientRect();
            const font = Number.parseFloat(getComputedStyle(part).fontSize);
            return { text: part.textContent, font, box: [width, height] };
          }),
        );
    const size = await measure();
    const titleFont = await page
      .getByRole('heading', { level: 1 })
      .evaluate((title) => Number.parseFloat(getComputedStyle(title).fontSize));
    expect(size.at(-1)?.font).toBeGreaterThan(titleFont);

    for (const [amount, tier] of [
      ['2', 'below'],
      ['5', 'roots'],
      ['50', 'hearts'],
      ['150', 'party'],
      ['500', 'boss'],
      ['1000', 'legendary'],
    ] as const) {
      await amountField(page).fill(amount);
      await expect(preview(page)).toHaveAttribute('data-tier', tier);
      expect(await measure()).toEqual(size);
    }
    await expectHealthy(page);
  });

  test('nome com marcação HTML aparece como texto', async ({ page }) => {
    const name = '<img src=x onerror=alert(1)>';
    await openQuadro(page);
    await nameField(page).fill(name);
    await expectOnWall(page, name);
    await openGift(page, '50.00', name);
    await expect(page.getByTestId('quadro-resume')).toContainText(name);
    await confirmPayment(page);
    await expectOnWall(page, name);
    await expect(page.locator('img[src="x"]')).toHaveCount(0);
  });

  test('o que se digita antes de a página responder não se perde', async ({ page }) => {
    let release = (): void => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route('**/*.js', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto('/quadro', { waitUntil: 'commit' });
    await amountField(page).fill('150');
    await nameField(page).fill('Tio Carlos');
    await expect(page.getByTestId('continue')).toBeDisabled();
    release();
    await expect(page.getByTestId('reaction')).toContainText('Festa na mesa!');
    await expect(amountField(page)).toHaveValue(/^150(,00)?$/);
    await expect(nameField(page)).toHaveValue('Tio Carlos');
    await expectOnWall(page, 'Tio Carlos');
    await expect(page.getByTestId('continue')).toBeEnabled();
  });
});

test.describe('pagamento', () => {
  test('R$ 100,00 com nome: do valor ao Pix pago, com a lembrança em PNG e tudo zerado no fim', async ({
    page,
  }) => {
    const trail = followPage(page);
    const name = unique('Família');
    await openQuadro(page);
    await amountField(page).fill('100');
    await nameField(page).fill(name);
    await expectOnWall(page, name);
    await expect(page.getByTestId('reaction')).toContainText('Golpe crítico de carinho!');

    await page.getByTestId('continue').click();
    await expect(page).toHaveURL(/\/quadro#pagamento$/);
    await fillPayer(page);
    expect(await payQuadro(page)).toMatchObject({
      amount: '100.00',
      frame_name: name,
      privacy_version: PRIVACY_VERSION,
      payment: { method: 'pix' },
    });
    await expect(page.getByRole('heading', { name: PIX_TITLE })).toBeFocused();
    await expect(page).toHaveURL(/\/quadro\/pedido\/[\da-f-]{36}$/);
    await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
    await expect(page.getByTestId('pix-code')).not.toHaveValue('');

    await confirmPayment(page);
    await expect(page.getByRole('heading', { name: /Você está no quadro!/ })).toBeFocused();
    await expectOnWall(page, name);
    await expect(page.getByTestId('seal')).toHaveText('Confirmado');
    await expect(page.getByRole('main')).toContainText(/Valor: R\$\s100,00, pago com Pix\./);
    expect(await (await page.request.get('/api/mural')).text()).not.toContain(name);

    const { name: fileName, file } = await saveSouvenir(page);
    expect(fileName).toBe('quadro-john-e-laila.png');
    expect(file.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
    // O primeiro bloco de um PNG é o IHDR, que começa pela largura e pela altura.
    expect(file.toString('latin1', 12, 16)).toBe('IHDR');
    expect([file.readUInt32BE(16), file.readUInt32BE(20)]).toEqual([1080, 1350]);

    await page.getByTestId('start-over').click();
    await expect(page).toHaveURL(/\/quadro$/);
    await expectBlank(page);
    await expect(page.getByTestId('pending-notice')).toHaveCount(0);
    await expect(page.getByTestId('paid-notice')).toHaveCount(0);
    // Outra pessoa pode estar com o mesmo celular na mão.
    await chooseGift(page, '100');
    for (const label of ['Nome completo do pagador', 'CPF', 'E-mail para o recibo']) {
      await expect(page.getByLabel(label)).toHaveValue('');
    }
    await expect(page.getByTestId('accept-terms')).not.toBeChecked();
    await expectNoTrace(page, trail);
  });

  test('a lembrança em PNG leva o nome de cada presente', async ({ page }) => {
    const images = new Set<string>();
    // O mesmo nome duas vezes: a imagem só pode mudar por causa dele.
    for (const name of ['Tio Carlos', 'Tio Carlos', 'Tia Ana', null]) {
      await openGift(page, '50.00', name);
      await confirmPayment(page);
      images.add((await saveSouvenir(page)).file.toString('base64'));
    }
    expect(images.size).toBe(3);
  });

  test('o pagamento e o Pix em aberto falam sério e são acessíveis', async ({ page }) => {
    const name = unique('Família');
    await openQuadro(page);
    await chooseGift(page, '100', name);
    const payment = page.getByTestId('payment-section');
    await expect(payment.getByTestId('quadro-resume')).toContainText(/Valor\s*R\$\s100,00/);
    await expect(payment.getByTestId('quadro-resume')).toContainText(name);
    await expectSerious(payment);
    await expectHealthy(page);

    await chooseCard(page);
    await page.getByTestId('pay').click();
    await expect(page.getByTestId('problems')).toBeFocused();
    await expectSerious(payment);
    await expectHealthy(page);

    await page.getByRole('radio', { name: /^Pix/ }).check();
    await fillPayer(page);
    await payQuadro(page);
    const pending = page.getByTestId('order-pending');
    await expect(pending.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
    await expect(pending).toContainText(name);
    await expectSerious(pending);
    await expectHealthy(page);
  });

  test('cartão aprovado em parcelas: confirma e diz como foi pago', async ({ page }) => {
    const trail = followPage(page);
    const name = unique('Tia');
    await openQuadro(page);
    await chooseGift(page, '300', name);
    await fillPayer(page);
    await chooseCard(page);
    await fillCard(page, CARDS.visa);
    await page.getByLabel('Parcelas').selectOption('3');
    await expect(page.getByTestId('payment-section')).toContainText(
      /Cartão de crédito, 3x de R\$\s100,00 sem juros/,
    );
    await expect(page.getByTestId('pay')).toHaveText(/^\s*Pagar R\$\s300,00\s*$/);
    await expectNoTrace(page, trail);
    expect(await payQuadro(page)).toMatchObject({
      amount: '300.00',
      frame_name: name,
      payment: { method: 'credit_card', installments: 3 },
    });
    await expect(
      page.getByRole('heading', { name: 'Processando pagamento no cartão' }),
    ).toBeFocused();
    await expectSerious(page.getByTestId('order-pending'));

    await confirmPayment(page);
    await expectOnWall(page, name);
    await expect(page.getByRole('main')).toContainText(
      /Valor: R\$\s300,00, pago no cartão de crédito em 3x sem juros\./,
    );
    await expectHealthy(page);
    await expectNoTrace(page, trail);
  });

  test('cartão recusado: nada se perde e dá para trocar por Pix', async ({ page }) => {
    const name = unique('Tio');
    await openQuadro(page);
    await chooseGift(page, '50', name);
    await fillPayer(page);
    await chooseCard(page);
    await fillCard(page, CARDS.declined);
    await payQuadro(page);
    const problems = page.getByTestId('problems');
    await expect(problems).toContainText('Pagamento não autorizado');
    await expect(problems).toContainText(
      'Nada foi cobrado. O valor e o nome para o quadro continuam preenchidos nesta página.',
    );
    await expect(problems).toBeFocused();
    await expect(problems).toBeInViewport();
    await expect(page.getByLabel('Número do cartão')).toHaveValue('');
    await expect(page.getByLabel('Código CVV')).toHaveValue('');
    await expectSerious(page.getByTestId('payment-section'));
    await expectHealthy(page);

    await page.getByRole('button', { name: 'Trocar para Pix' }).click();
    await expect(page.getByRole('radio', { name: /^Pix/ })).toBeFocused();
    await expect(page.getByRole('radio', { name: /^Pix/ })).toBeChecked();
    await expect(problems).toHaveCount(0);
    await expect(page.getByLabel('Número do cartão')).toHaveCount(0);
    await expect(page.getByLabel('Nome completo do pagador')).toHaveValue(PAYER.name);
    expect(await payQuadro(page)).toMatchObject({
      amount: '50.00',
      frame_name: name,
      payment: { method: 'pix' },
    });
    await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
  });

  test(`sem nome, o quadro diz ${GENERIC_NAME} e não conta quem pagou`, async ({ page }) => {
    const trail = followPage(page);
    const civilName = /Maria Civil|maria\.civil/i;
    /** Nem à vista, nem escondido no HTML, nem na resposta do servidor, nem guardado no navegador. */
    const expectNoCivilName = async (): Promise<void> => {
      expect(await page.content()).not.toMatch(civilName);
      const answer = await page.request.get(`/api/orders/${orderIdOf(page)}`);
      expect(answer.status()).toBe(200);
      expect(await answer.text()).not.toMatch(civilName);
      await expectNoTrace(page, trail);
    };
    await openQuadro(page);
    await chooseGift(page, '50');
    await expect(page.getByTestId('quadro-resume')).toContainText('Sem nome personalizado');
    await expect(page.getByTestId('payment-section')).toContainText(
      'John e Laila também podem usar o nome do pagador no quadro da casa deles.',
    );
    await fillPayer(page);
    expect(await payQuadro(page)).toMatchObject({ amount: '50.00', frame_name: null });
    await expect(page.getByRole('heading', { name: PIX_TITLE })).toBeFocused();
    await expect(page.getByTestId('quadro-resume')).toContainText('Sem nome personalizado');
    await expectNoCivilName();

    await confirmPayment(page);
    await expectOnWall(page, GENERIC_NAME);
    await expect(page.getByRole('main')).toContainText(
      'O seu lugar na parede da nossa casa está garantido.',
    );
    await expectNoCivilName();

    await page.reload();
    await expectOnWall(page, GENERIC_NAME);
    await expectNoCivilName();
  });

  for (const [way, goBack] of [
    [
      'botão',
      async (page: Page): Promise<void> => {
        await page.getByRole('button', { name: 'Voltar e alterar valor/nome' }).click();
      },
    ],
    [
      'navegador',
      async (page: Page): Promise<void> => {
        await page.goBack();
      },
    ],
  ] as const) {
    test(`voltar do pagamento pelo ${way} mantém o que foi digitado, o foco e o topo`, async ({
      page,
    }) => {
      const name = unique('Casal');
      const title = page.getByRole('heading', { level: 1, name: 'Quadro dos Apoiadores' });
      const paymentTitle = page.getByRole('heading', { name: 'Pagamento e Dados do Pagador' });
      await openQuadro(page);
      await chooseGift(page, '100', name);
      await expect(page).toHaveURL(/\/quadro#pagamento$/);
      await fillPayer(page);
      await goBack(page);
      await expect(page).toHaveURL(/\/quadro$/);
      await expect(page.getByTestId('payment-section')).toBeHidden();
      await expect(title).toBeFocused();
      await expect(title).toBeInViewport({ ratio: 1 });
      await expect
        .poll(async () => (await title.boundingBox())?.y ?? Infinity)
        .toBeLessThanOrEqual(48);
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBeLessThanOrEqual(32);
      // O teclado segue pelo formulário do passo 1, e não pula direto para o fim da página.
      await page.keyboard.press('Tab');
      await expect(amountField(page)).toBeFocused();
      await expect(amountField(page)).toHaveValue('100,00');
      await expect(nameField(page)).toHaveValue(name);
      await expectOnWall(page, name);

      if (way === 'navegador') {
        await page.goForward();
        await expect(page).toHaveURL(/\/quadro#pagamento$/);
        await expect(paymentTitle).toBeFocused();
        await expect(page.getByLabel('Nome completo do pagador')).toHaveValue(PAYER.name);
        await page.goBack();
        await expect(title).toBeFocused();
      }

      // Corrigir o nome não custa redigitar o CPF.
      const fixed = unique('Casal');
      await nameField(page).fill(fixed);
      await page.getByTestId('continue').click();
      await expect(paymentTitle).toBeFocused();
      await expect(page.getByTestId('quadro-resume')).toContainText(fixed);
      await expect(page.getByLabel('Nome completo do pagador')).toHaveValue(PAYER.name);
      await expect(page.getByLabel('CPF')).toHaveValue('529.982.247-25');
      await expect(page.getByLabel('E-mail para o recibo')).toHaveValue(PAYER.email);
      await expect(page.getByTestId('accept-terms')).toBeChecked();
      expect(await payQuadro(page)).toMatchObject({ amount: '100.00', frame_name: fixed });
    });
  }

  test('voltar do Pix em aberto leva ao passo 1 com o aviso de pedido em andamento', async ({
    page,
  }) => {
    await openQuadro(page);
    await giveByPix(page, '100', unique('Tia'));
    await page.goBack();
    await expect(page).toHaveURL(/\/quadro$/);
    await expect(page.getByTestId('payment-section')).toHaveCount(0);
    const notice = page.getByTestId('pending-notice');
    await expect(notice).toBeVisible();
    await notice.getByRole('link', { name: 'Voltar ao pedido' }).click();
    await expect(page).toHaveURL(/\/quadro\/pedido\/[\da-f-]{36}$/);
    await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
  });

  test('recarregar no pagamento volta ao valor, em branco', async ({ page }) => {
    await openQuadro(page);
    await chooseGift(page, '100', unique('Casal'));
    await fillPayer(page);
    await page.reload();
    await expect(page).toHaveURL(/\/quadro$/);
    await expect(page.getByTestId('payment-section')).toHaveCount(0);
    await expectBlank(page);
  });

  test('dois cliques no botão de pagar mandam um pedido só', async ({ page }) => {
    const orders: string[] = [];
    page.on('request', (request) => {
      if (request.method() === 'POST') {
        orders.push(new URL(request.url()).pathname);
      }
    });
    await openQuadro(page);
    await chooseGift(page, '50', unique('Prima'));
    await fillPayer(page);
    await page.getByTestId('pay').dblclick();
    await expect(page.getByRole('img', { name: 'QR Code do Pix' })).toBeVisible();
    expect(orders).toEqual(['/api/orders/quadro']);
  });

  test('resposta perdida, página recarregada e os mesmos dados: um pedido só', async ({ page }) => {
    const sent: { readonly key: string | undefined; readonly id: string }[] = [];
    await page.route('**/api/orders/quadro', async (route) => {
      const response = await route.fetch();
      const { id } = (await response.json()) as { readonly id: string };
      sent.push({ key: route.request().headers()['idempotency-key'], id });
      await (sent.length === 1 ? route.abort() : route.fulfill({ response }));
    });
    const name = unique('Compadre');
    await openQuadro(page);
    await chooseGift(page, '100', name);
    await fillPayer(page);
    await payQuadro(page);
    await expect(page.getByTestId('problems')).toContainText('não cobra duas vezes');
    await expectSerious(page.getByTestId('payment-section'));

    await page.reload();
    await expect(page).toHaveURL(/\/quadro$/);
    await chooseGift(page, '100', name);
    await expect(page.getByTestId('unresolved')).toContainText('Ela pode ter sido cobrada');
    await expectSerious(page.getByTestId('payment-section'));
    await fillPayer(page);
    await payQuadro(page);
    await expect(page.getByRole('heading', { name: PIX_TITLE })).toBeFocused();
    expect(sent).toHaveLength(2);
    expect(sent[1]).toEqual(sent[0]);
    expect(orderIdOf(page)).toBe(sent[0]?.id);
  });
});

test.describe('pedido do quadro', () => {
  test('em aberto: a outra aba avisa, e quem fecha e reabre volta ao mesmo Pix', async ({
    page,
    context,
  }) => {
    const name = unique('Primo');
    const other = await context.newPage();
    await openQuadro(other);
    await expect(other.getByTestId('pending-notice')).toHaveCount(0);
    await openQuadro(page);
    await giveByPix(page, '100', name);
    // Sem o aviso, o convidado pagaria de novo na aba que ficou esquecida.
    await expect(other.getByTestId('pending-notice')).toBeVisible();
    const url = page.url();
    const code = await page.getByTestId('pix-code').inputValue();
    await Promise.all([page.close(), other.close()]);

    const later = await context.newPage();
    await openQuadro(later);
    const notice = later.getByTestId('pending-notice');
    await expect(notice).toContainText(
      'Você já possui um presente em andamento. Caso já tenha pago, não realize um novo pagamento.',
    );
    // Só o código do pedido fica guardado: o valor e o nome, não.
    await expectBlank(later);
    await expectHealthy(later);
    await notice.getByRole('link', { name: 'Voltar ao pedido' }).click();
    await expect(later).toHaveURL(url);
    await expect(later.getByTestId('pix-code')).toHaveValue(code);
    await confirmPayment(later);
    await expectOnWall(later, name);
  });

  test('pago com a aba fechada: o quadro percebe, e o mesmo presente de novo é outro pedido', async ({
    page,
    context,
  }) => {
    const name = unique('Madrinha');
    await openQuadro(page);
    await giveByPix(page, '100', name);
    const orderId = orderIdOf(page);
    await page.close();
    await confirmOutside(page, orderId);

    const later = await context.newPage();
    await openQuadro(later);
    const notice = later.getByTestId('paid-notice');
    await expect(notice).toContainText(
      'Pagamento confirmado. O seu lugar no quadro já está garantido.',
    );
    await expect(later.getByTestId('pending-notice')).toHaveCount(0);
    await expectHealthy(later);
    await notice.getByRole('link', { name: 'Ver o pedido' }).click();
    await expect(later.getByRole('heading', { name: /Você está no quadro!/ })).toBeFocused();
    await expectOnWall(later, name);

    await later.getByTestId('start-over').click();
    await giveByPix(later, '100', name);
    expect(orderIdOf(later)).not.toBe(orderId);
  });

  test('o Pix cai sozinho na tela, com festa que não faz a página rolar para o lado', async ({
    page,
  }) => {
    const orderId = await openGift(page, '1000.00', unique('Família'));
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
    await confirmOutside(page, orderId);
    await expect(page.getByRole('heading', { name: /Você está no quadro!/ })).toBeFocused({
      timeout: 12_000,
    });
    await expect(page.locator('html')).toHaveAttribute('data-party', 'yes');
    await expect(page.locator('pm-pixel-burst i')).toHaveCount(0);
    await expect(page.locator('html')).toHaveAttribute('data-overflow', '0');
  });

  test('um presente no quadro não mexe na Mochila', async ({ page }) => {
    await enter(page, '/lojinha');
    await chooseItem(page, 'Air Fryer Nível 100', '65');
    await chooseItem(page, 'Kit Emergência Queimei o Jantar', '40');
    await expect(page.getByTestId('bag-pill')).toHaveAccessibleName('Mochila, 2 presentes');
    const bag = async (): Promise<(string | null)[]> =>
      page.evaluate(() =>
        ['nossafase.mochila', 'nossafase.pedido', 'nossafase.tentativa'].map((key) =>
          localStorage.getItem(key),
        ),
      );
    const before = await bag();
    expect(before[0]).toContain('air-fryer');

    await openQuadro(page);
    await giveByPix(page, '100', unique('Vizinhos'));
    await confirmPayment(page);
    await expect(page.getByTestId('seal')).toBeVisible();
    expect(await bag()).toEqual(before);
    await page.getByTestId('start-over').click();
    await expectBlank(page);
    expect(await bag()).toEqual(before);

    await page.goto('/mochila');
    await expect(page.getByTestId('bag-line')).toHaveCount(2);
    await expect(page.getByTestId('bag-line').first()).toContainText('Air Fryer Nível 100');
    // O aviso de pedido em aberto da Mochila é só para os pedidos dela.
    await expect(page.getByTestId('pending-notice')).toHaveCount(0);
    await expect(page.getByTestId('paid-notice')).toHaveCount(0);
  });

  test('em outro navegador, o presente de alguém não abre', async ({ page, browser }) => {
    const name = unique('Afilhada');
    await openGift(page, '50.00', name);
    await expect(page.getByTestId('order-pending')).toContainText(name);

    const stranger = await browser.newContext();
    const visit = await stranger.newPage();
    await visit.goto(page.url());
    await expect(visit.getByRole('heading', { name: 'Pedido não encontrado' })).toBeVisible();
    const ending = visit.getByTestId('order-ending');
    await expect(ending).toContainText('só pode ser consultado no navegador em que foi feito');
    expect(await visit.content()).not.toContain(name);
    await expectSerious(ending);
    await expectHealthy(visit);
    await ending.getByRole('link', { name: 'Voltar ao quadro' }).click();
    await expect(visit).toHaveURL(/\/quadro$/);
    await expectBlank(visit);
    await expect(visit.getByTestId('pending-notice')).toHaveCount(0);
    await stranger.close();
  });

  for (const [status, method, title] of [
    ['expired', 'pix', 'Prazo do Pix expirado'],
    ['declined', 'credit_card', 'Pagamento não autorizado'],
    ['expired', 'credit_card', 'Pagamento não confirmado'],
    ['refunded', 'pix', 'Pagamento estornado'],
  ] as const) {
    test(`${status}, ${method}: texto claro, sem piada, e a volta ao quadro`, async ({ page }) => {
      // O gateway simulado só confirma: os outros desfechos chegam pelo webhook do Asaas.
      await page.route(`**/api/orders/${ORDER_ID}`, (route) =>
        route.fulfill({ json: { ...quadroOrderJson, status, method, pix: null } }),
      );
      await page.goto(`/quadro/pedido/${ORDER_ID}`);
      const ending = page.getByTestId('order-ending');
      await expect(ending.getByRole('heading', { name: title })).toBeVisible();
      await expectSerious(ending);
      await expectHealthy(page);
      await expect(ending.getByRole('link', { name: 'Voltar ao quadro' })).toHaveAttribute(
        'href',
        '/quadro',
      );
    });
  }

  test('o da lojinha, aberto pelo endereço do quadro, vai para a tela dele', async ({ page }) => {
    await page.route(`**/api/orders/${ORDER_ID}`, (route) => route.fulfill({ json: orderJson }));
    await page.goto(`/quadro/pedido/${ORDER_ID}`);
    await expect(page).toHaveURL(new RegExp(`/pedido/${ORDER_ID}$`));
    await expect(page).not.toHaveURL(/quadro/);
    await expect(page.getByTestId('order-pending')).toContainText('Sofá');
    await expect(page.getByTestId('pills')).toBeVisible();
  });

  test('o presente do quadro também pode ser devolvido', async ({ page }) => {
    const orderId = await openGift(page, '50.00', unique('Cunhado'));
    await confirmPayment(page);
    await page.getByRole('link', { name: 'Pedir devolução' }).click();
    await expect(page).toHaveURL(`/devolucao#${orderId}`);
    await expect(page.getByLabel('Código do pedido')).toHaveValue(orderId);
    await page.getByLabel('E-mail usado no pagamento').fill(PAYER.email);
    await page.getByLabel('Digitei o valor errado').check();
    await page.getByRole('button', { name: 'Pedir devolução' }).click();
    await expect(page.getByRole('heading', { name: 'Pedido de devolução recebido' })).toBeFocused();

    await page.goto(`/quadro/pedido/${orderId}`);
    await expect(page.getByTestId('refund-notice')).toContainText('Pedido de devolução recebido');
    await expect(page.getByRole('link', { name: 'Pedir devolução' })).toHaveCount(0);
  });
});
