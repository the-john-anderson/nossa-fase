import { expect, test } from '@playwright/test';

import {
  chooseItem,
  confirmPayment,
  enter,
  expectHealthy,
  fillPayer,
  openBag,
  PAYER,
} from './support';

const DINNER = 'Jantar Chique com Porção Minúscula';

test('do pedido pago ao pedido de devolução, e de volta', async ({ page }) => {
  await enter(page, '/lojinha');
  await chooseItem(page, DINNER, '50');
  await openBag(page);
  await fillPayer(page);
  await page.getByTestId('pay').click();
  await confirmPayment(page);
  const orderUrl = page.url();
  const id = orderUrl.split('/').at(-1) ?? '';

  // O código vai no endereço depois do "#" e já aparece preenchido.
  await page.getByRole('link', { name: 'Pedir devolução' }).click();
  await expect(page).toHaveURL(`/devolucao#${id}`);
  await expect(page.getByLabel('Código do pedido')).toHaveValue(id);
  await expectHealthy(page);

  await page.getByLabel('E-mail usado no pagamento').fill('outra@example.com');
  await page.getByLabel('Digitei o valor errado').check();
  await page.getByLabel('Comentário (opcional)').fill('Um zero a mais.');
  const send = page.getByRole('button', { name: 'Pedir devolução' });
  await send.click();
  await expect(page.getByTestId('refund-problem')).toContainText('Não encontramos um pedido');
  await expectHealthy(page);

  await page.getByLabel('E-mail usado no pagamento').fill(PAYER.email.toUpperCase());
  await send.click();
  await expect(page.getByRole('heading', { name: 'Pedido de devolução recebido' })).toBeFocused();
  await expect(page.getByTestId('refund-answer')).toContainText('respondem por e-mail até');
  await expectHealthy(page);

  await page.goto(orderUrl);
  await expect(page.getByTestId('refund-notice')).toContainText('Pedido de devolução recebido');
  await expect(page.getByRole('link', { name: 'Pedir devolução' })).toHaveCount(0);
});

test('antes do envio, diz como cada forma de pagamento é devolvida', async ({ page }) => {
  await page.goto('/devolucao');
  const how = page.locator('dl.how');
  await expect(how).toContainText('cada um recebe de volta o seu valor');
  await expect(how).toContainText('Pagou com Pix?');
  await expect(how).toContainText('Pagou com Pix Automático?');
  await expect(how).toContainText('a conta em que quer receber em uma página do Asaas');
  await expectHealthy(page);
});

test('os Termos levam ao formulário, que mostra o que falta', async ({ page }) => {
  await page.goto('/termos#estorno');
  await page.getByRole('link', { name: 'Pedir devolução' }).click();
  await expect(page.getByRole('heading', { name: 'Pedir devolução' })).toBeVisible();
  await page.getByRole('button', { name: 'Pedir devolução' }).click();
  await expect(page.getByLabel('Código do pedido')).toBeFocused();
  await expect(page.getByText('Escolha o motivo da devolução.')).toBeVisible();
  await expectHealthy(page);
});
