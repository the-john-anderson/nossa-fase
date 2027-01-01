import { expect, test } from '@playwright/test';

import { expectHealthy } from './support';

interface CreatedFamilyResponse {
  readonly id: string;
  readonly invite_code: string;
  readonly members: readonly { readonly id: string; readonly full_name: string }[];
}

interface IssuedPinResponse {
  readonly pin: string;
  readonly record: { readonly id: string };
}

interface SummaryResponse {
  readonly checked_in_members: number;
  readonly exceptional_count: number;
  readonly exceptional_entries: readonly { readonly exceptional_name: string | null }[];
}

test('recepção em /checkin: PIN 24h, busca offline, fila IndexedDB e sincronização real', async ({
  context,
  page,
  request,
}) => {
  const suffix = crypto.randomUUID().slice(0, 6);
  const famRes = await request.post('/api/admin/guests/families', {
    data: {
      label: `Família Checkin ${suffix}`,
      list_status: 'invited',
      priority: 1,
      group_name: 'Amigos',
      max_slots: 2,
      members: [
        {
          full_name: `Joana Checkin ${suffix}`,
          phone: '21998765432',
          age_bracket: 'adult',
          is_head: true,
        },
      ],
    },
  });
  expect(famRes.status()).toBe(201);
  const family = (await famRes.json()) as CreatedFamilyResponse;
  const member = family.members[0];
  expect(member).toBeDefined();

  const pinRes = await request.post('/api/admin/checkin/pins', {
    data: { label: `Equipe E2E ${suffix}` },
  });
  expect(pinRes.status()).toBe(201);
  const issued = (await pinRes.json()) as IssuedPinResponse;

  await page.goto('/checkin');
  await expect(page.getByTestId('checkin-pin-form')).toBeVisible();
  await expectHealthy(page);

  await page.getByTestId('checkin-pin-input').fill(issued.pin);
  await page.getByTestId('checkin-pin-submit').click();
  await expect(page.getByTestId('checkin-operator')).toContainText(`Equipe E2E ${suffix}`);
  await expectHealthy(page);

  // Entra em modo offline real no contexto do navegador.
  await context.setOffline(true);
  await page.evaluate(() => {
    window.dispatchEvent(new Event('offline'));
  });
  await expect(page.getByTestId('checkin-connection-status')).toContainText('Offline');

  // Localiza a família offline pelo código de convite e marca chegada.
  await page.getByTestId('checkin-manual-code-input').fill(family.invite_code);
  await page.getByTestId('checkin-manual-code-btn').click();
  await expect(page.getByTestId('checkin-selected-family')).toContainText(
    `Família Checkin ${suffix}`,
  );
  await page.getByTestId(`checkin-toggle-${member?.id ?? ''}`).check();
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('1');

  // Registra uma entrada excepcional offline.
  await page.getByTestId('checkin-open-exceptional').click();
  await page.getByTestId('exceptional-name-input').fill(`Visitante Extra ${suffix}`);
  await page.getByTestId('exceptional-notes-input').fill('Autorizado na portaria');
  await page.getByTestId('exceptional-submit').click();
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('2');
  await expect(page.getByTestId('checkin-exceptional-list')).toContainText(
    `Visitante Extra ${suffix}`,
  );

  // Restaura rede e sincroniza automaticamente com o PostgreSQL.
  await context.setOffline(false);
  await page.evaluate(() => {
    window.dispatchEvent(new Event('online'));
  });
  await expect(page.getByTestId('checkin-connection-status')).toContainText('Online');
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('0');

  // Confirma no resumo do painel que a sincronização gravou no servidor.
  const summaryRes = await request.get('/api/admin/checkin/summary');
  expect(summaryRes.status()).toBe(200);
  const summary = (await summaryRes.json()) as SummaryResponse;
  expect(summary.checked_in_members).toBeGreaterThanOrEqual(1);
  expect(summary.exceptional_count).toBeGreaterThanOrEqual(1);
  expect(
    summary.exceptional_entries.some(
      (entry) => entry.exceptional_name === `Visitante Extra ${suffix}`,
    ),
  ).toBe(true);

  await expectHealthy(page);

  // Limpeza do PIN criado no teste.
  await request.delete(`/api/admin/checkin/pins/${issued.record.id}`);
  await request.delete(`/api/admin/guests/families/${family.id}`);
});

test('/checkin recarrega sem internet pelo service worker, com a fila salva e a câmera liberada', async ({
  context,
  page,
  request,
}) => {
  const suffix = crypto.randomUUID().slice(0, 6);
  const pinRes = await request.post('/api/admin/checkin/pins', {
    data: { label: `Equipe Offline ${suffix}` },
  });
  expect(pinRes.status()).toBe(201);
  const issued = (await pinRes.json()) as IssuedPinResponse;

  await page.goto('/checkin');
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute(
    'href',
    '/manifest.webmanifest',
  );
  await page.getByTestId('checkin-pin-input').fill(issued.pin);
  await page.getByTestId('checkin-pin-submit').click();
  await expect(page.getByTestId('checkin-operator')).toContainText(`Equipe Offline ${suffix}`);

  // Espera o service worker assumir a página e guardar tudo de que /checkin precisa para abrir.
  const manifest = (await (await request.get('/ngsw.json')).json()) as {
    readonly assetGroups: readonly { readonly name: string; readonly urls: readonly string[] }[];
  };
  const shell = manifest.assetGroups.find(({ name }) => name === 'app')?.urls ?? [];
  expect(shell).toContain('/index.csr.html');
  await expect
    .poll(
      () =>
        page.evaluate(async (urls) => {
          if (navigator.serviceWorker.controller === null) {
            return ['sem service worker'];
          }
          const found = await Promise.all(urls.map((url) => caches.match(url)));
          return urls.filter((_, index) => found[index] === undefined);
        }, shell),
      { timeout: 20_000 },
    )
    .toEqual([]);

  await context.setOffline(true);
  await expect(page.getByTestId('checkin-connection-status')).toContainText('Offline');
  await page.getByTestId('checkin-open-exceptional').click();
  await page.getByTestId('exceptional-name-input').fill(`Visitante Offline ${suffix}`);
  await page.getByTestId('exceptional-submit').click();
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('1');

  const reloaded = await page.reload();
  expect(reloaded?.fromServiceWorker()).toBe(true);
  expect(reloaded?.headers()['permissions-policy']).toContain('camera=(self)');
  await expect(page.getByTestId('checkin-operator')).toContainText(`Equipe Offline ${suffix}`);
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('1');
  await expect(page.getByTestId('checkin-exceptional-list')).toContainText(
    `Visitante Offline ${suffix}`,
  );

  await context.setOffline(false);
  await expect(page.getByTestId('checkin-pending-count')).toHaveText('0');

  await request.delete(`/api/admin/checkin/pins/${issued.record.id}`);
});
