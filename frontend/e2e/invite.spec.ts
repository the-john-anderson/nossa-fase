import { expect, test } from '@playwright/test';

import { expectHealthy, unique } from './support';

interface CreatedFamily {
  readonly id: string;
  readonly invite_code: string;
  readonly label: string;
  readonly members: readonly { readonly id: string; readonly full_name: string }[];
}

test('fluxo completo de /convite: portão privado, RSVP com acompanhante, Saiba Mais, QR Code e pílula', async ({
  page,
  request,
}) => {
  const familyLabel = unique('Família E2E');
  const created = await request.post('/api/admin/guests/families', {
    data: {
      label: familyLabel,
      list_status: 'invited',
      priority: 1,
      group_name: 'Amigos',
      max_slots: 3,
      internal_notes: null,
      members: [
        {
          full_name: 'Marina E2E',
          phone: '21999991111',
          age_bracket: 'adult',
          is_head: true,
        },
      ],
    },
  });
  expect(created.status()).toBe(201);
  const family = (await created.json()) as CreatedFamily;
  const headId = family.members[0]?.id ?? '';

  try {
    // 1. Sem sessão: portão limpo, sem endereço nem detalhes do evento.
    await page.goto('/convite');
    await expect(page.getByTestId('invite-gate')).toBeVisible();
    await expect(page.getByTestId('venue-address')).toHaveCount(0);
    await expectHealthy(page);

    // 2. Entrada automática via ?c=CODIGO&m=MEMBER_ID.
    await page.goto(`/convite?c=${family.invite_code}&m=${headId}`);
    await expect(page.getByRole('heading', { level: 1, name: familyLabel })).toBeVisible();
    await expect(page.getByTestId('panel-rsvp')).toBeVisible();
    await expectHealthy(page);

    // 3. Confirma presença e cadastra 1 acompanhante adulto.
    await page.getByTestId(`confirm-${headId}`).click();
    await page.getByTestId('add-companion').click();
    const draft = page.getByTestId('companion-draft').first();
    await draft.getByLabel('Nome completo').fill('Rafael E2E');
    await draft.getByLabel(/WhatsApp com DDD/).fill('21988887777');
    await page.getByTestId('save-rsvp').click();

    await expect(page.getByTestId('rsvp-saved-cta')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Rafael E2E' })).toBeVisible();

    // 4. Redirecionamento /saiba-mais -> /convite#saiba-mais abre o Guia do Aventureiro.
    await page.goto('/saiba-mais');
    await expect(page).toHaveURL(/\/convite#saiba-mais$/);
    await expect(page.getByTestId('panel-saiba-mais')).toBeVisible();
    await expect(page.getByTestId('venue-address')).toBeVisible();
    await expect(page.getByTestId('google-calendar-link')).toHaveAttribute(
      'href',
      /^https:\/\/calendar\.google\.com\/calendar\/render/,
    );
    await expect(page.getByTestId('instagram-card')).toBeVisible();
    await expectHealthy(page);

    // 5. Aba Meu QR Code renderiza imagem PNG válida do servidor.
    await page.getByTestId('tab-qrcode').click();
    await expect(page.getByTestId('panel-qrcode')).toBeVisible();
    const qrResponse = await page.request.get('/api/invite/qr.png');
    expect(qrResponse.status()).toBe(200);
    expect(qrResponse.headers()['content-type']).toContain('image/png');
    await expect(page.getByTestId('download-qr-png')).toHaveAttribute('href', '/api/invite/qr.png');

    // 6. Pílula discreta "Meu Convite & Info" aparece nas demais páginas do site.
    await page.goto('/privacidade');
    await expect(page.getByTestId('invite-pill')).toBeVisible();
    await expect(page.getByTestId('invite-pill')).toHaveAttribute('href', '/convite');
  } finally {
    await request.delete(`/api/admin/guests/families/${family.id}`);
  }
});
