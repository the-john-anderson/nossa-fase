import { readFileSync } from 'node:fs';

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import {
  adminOrderJson,
  catalogJson,
  MURAL_ID,
  muralEntryJson,
  ORDER_ID,
  orderJson,
  pixAutomaticPlanJson,
  problemJson,
  quadroOrderJson,
} from '../../testing/fixtures';
import { cents } from '../money/money';
import { ApiClient } from './api-client';
import { ApiError } from './api-error';
import { catalogDecoder, type OrderRequest, type QuadroOrderRequest } from './models';

const orderRequest: OrderRequest = {
  immortal_tier: 'none',
  message: null,
  nickname: null,
  privacy_version: '2026-12-24',
  expected_total: cents(32_000),
  lines: [{ item_id: 'sofa-soneca', amount: cents(32_000) }],
  payer: {
    full_name: 'Fulana de Tal',
    cpf: '00000000000',
    email: 'fulana@example.com',
    phone: '11999998888',
  },
  payment: { method: 'pix' },
};

const quadroRequest: QuadroOrderRequest = {
  amount: cents(10_000),
  frame_name: null,
  privacy_version: '2026-12-24',
  payer: orderRequest.payer,
  payment: { method: 'pix' },
};

const boletoJson = {
  digitable_line: '1'.repeat(47),
  barcode: '1'.repeat(44),
  due_date: '2027-01-04',
};

async function captureError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) {
      return error;
    }
    throw error;
  }
  throw new Error('A promessa deveria ter rejeitado.');
}

describe('ApiClient', () => {
  let api: ApiClient;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(ApiClient);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
  });

  it('valida o catálogo e converte dinheiro para centavos', async () => {
    const promise = api.getCatalog();
    http.expectOne('/api/catalog').flush({ ...catalogJson, campo_novo: 1 });
    const catalog = await promise;
    expect(catalog.items[0]?.price).toBe(320_000);
    expect(catalog.payment.min_charge).toBe(500);
    expect(catalog).not.toHaveProperty('campo_novo');
  });

  it('aceita o catálogo versionado do backend', () => {
    const file: unknown = JSON.parse(readFileSync('../backend/data/catalog.json', 'utf8'));
    const { limits, payment } = catalogJson;
    const catalog = catalogDecoder({ ...Object(file), limits, payment }, '');
    expect(catalog.items.length).toBeGreaterThanOrEqual(12);
  });

  it.each([
    ['dinheiro como número', { ...orderJson, total: 370 }],
    ['status desconhecido', { ...orderJson, status: 'maybe' }],
    ['pedido sem origem', { ...orderJson, origin: undefined }],
    ['nome do quadro que não é texto', { ...quadroOrderJson, frame_name: ['Tio Carlos'] }],
    ['campo ausente', { ...orderJson, lines: undefined }],
    ['data inválida', { ...orderJson, created_at: 'ontem' }],
    [
      'vencimento com hora',
      { ...orderJson, boleto: { ...boletoJson, due_date: '2027-01-04T00:00Z' } },
    ],
    ['código de barras curto', { ...orderJson, boleto: { ...boletoJson, barcode: '123' } }],
    ['corpo que não é objeto', 'oi'],
  ])('rejeita resposta fora do contrato: %s', async (_name, body) => {
    const error = captureError(api.getOrder(ORDER_ID));
    http.expectOne(`/api/orders/${ORDER_ID}`).flush(body);
    expect((await error).kind).toBe('contract');
  });

  it('cria o pedido com Idempotency-Key e valores em string decimal', async () => {
    const promise = api.createOrder(orderRequest, 'chave-1');
    const pending = http.expectOne({ method: 'POST', url: '/api/orders' });
    expect(pending.request.headers.get('Idempotency-Key')).toBe('chave-1');
    expect(pending.request.body).toEqual({
      ...orderRequest,
      expected_total: '320.00',
      lines: [{ item_id: 'sofa-soneca', amount: '320.00' }],
    });
    pending.flush(orderJson, { status: 201, statusText: 'Created' });
    expect((await promise).pix?.copy_paste).toBe('000201');
  });

  it('dois cartões: o valor de cada um também vai em string decimal', async () => {
    const card = {
      holder_name: 'FULANA',
      number: '4111111111111111',
      expiry_month: '12',
      expiry_year: '2040',
      cvv: '123',
    };
    const billing = { postal_code: '01310100', address_number: '100', phone: '11999998888' };
    const promise = api.createOrder(
      {
        ...orderRequest,
        payment: {
          method: 'two_cards',
          cards: [
            { amount: cents(20_000), installments: 1, card },
            { amount: cents(12_000), installments: 3, card },
          ],
          billing,
        },
      },
      'chave-1',
    );
    const pending = http.expectOne('/api/orders');
    expect((pending.request.body as Record<string, unknown>)['payment']).toEqual({
      method: 'two_cards',
      cards: [
        { amount: '200.00', installments: 1, card },
        { amount: '120.00', installments: 3, card },
      ],
      billing,
    });
    pending.flush({
      ...orderJson,
      method: 'two_cards',
      pix: null,
      cards: [
        { amount: '200.00', installments: 1 },
        { amount: '120.00', installments: 3 },
      ],
    });
    expect((await promise).cards).toEqual([
      { amount: 20_000, installments: 1 },
      { amount: 12_000, installments: 3 },
    ]);
  });

  it.each<[string, Partial<QuadroOrderRequest>]>([
    ['por Pix e sem nome', {}],
    [
      'no cartão e com nome',
      {
        frame_name: 'Tio Carlos e Tia Ana',
        payment: {
          method: 'credit_card',
          installments: 3,
          card: {
            holder_name: 'FULANA',
            number: '4111111111111111',
            expiry_month: '12',
            expiry_year: '2040',
            cvv: '123',
          },
          billing: { postal_code: '01310100', address_number: '100' },
        },
      },
    ],
  ])('presente do quadro %s: rota própria, chave e valor decimal', async (_name, changes) => {
    const gift = { ...quadroRequest, ...changes };
    const promise = api.createQuadroOrder(gift, 'chave-2');
    const pending = http.expectOne({ method: 'POST', url: '/api/orders/quadro' });
    expect(pending.request.headers.get('Idempotency-Key')).toBe('chave-2');
    expect(pending.request.body).toEqual({ ...gift, amount: '100.00' });
    // Desistir antes dos 95 s do nginx deixaria uma cobrança sem resposta.
    expect(pending.request.timeout).toBeGreaterThan(95_000);
    pending.flush(
      { ...quadroOrderJson, method: gift.payment.method, frame_name: gift.frame_name },
      { status: 201, statusText: 'Created' },
    );
    expect(await promise).toMatchObject({
      origin: 'quadro',
      frame_name: gift.frame_name,
      total: 10_000,
      lines: [],
    });
  });

  it('presente do quadro: recusa a resposta com origem desconhecida', async () => {
    const error = captureError(api.createQuadroOrder(quadroRequest, 'chave-2'));
    http
      .expectOne('/api/orders/quadro')
      .flush({ ...quadroOrderJson, origin: 'feira' }, { status: 201, statusText: 'Created' });
    expect((await error).kind).toBe('contract');
  });

  it('Pix Automático: envia método e parcelas e decodifica o plano retornado', async () => {
    const promise = api.createOrder(
      { ...orderRequest, payment: { method: 'pix_automatic', installments: 3 } },
      'chave-auto',
    );
    const pending = http.expectOne({ method: 'POST', url: '/api/orders' });
    expect((pending.request.body as Record<string, unknown>)['payment']).toEqual({
      method: 'pix_automatic',
      installments: 3,
    });
    pending.flush({
      ...orderJson,
      method: 'pix_automatic',
      installments: 3,
      pix_automatic: pixAutomaticPlanJson({
        status: 'created',
        installments_paid: 0,
        paid_amount: '0.00',
      }),
    });
    const created = await promise;
    expect(created.method).toBe('pix_automatic');
    expect(created.pix_automatic?.first_amount).toBe(12_334);
    expect(created.pix_automatic?.installment_amount).toBe(12_333);
    expect(created.pix_automatic?.installments).toHaveLength(3);
  });

  it('mapeia problem+json, com erros por campo', async () => {
    const error = captureError(api.createOrder(orderRequest, 'chave-1'));
    http.expectOne('/api/orders').flush(
      problemJson('validation', 422, {
        errors: [{ field: 'payer.cpf', message: 'CPF inválido.' }],
      }),
      { status: 422, statusText: 'Unprocessable', headers: { 'X-Request-ID': 'req-9' } },
    );
    const result = await error;
    expect(result.kind).toBe('validation');
    expect(result.status).toBe(422);
    expect(result.message).toBe('Detalhe de validation.');
    expect(result.requestId).toBe('req-9');
    expect(result.fieldMessage('payer.cpf')).toBe('CPF inválido.');
    expect(result.fieldMessage('payer.email')).toBeNull();
  });

  it('lê Retry-After no 429', async () => {
    const error = captureError(api.getMural());
    http.expectOne('/api/mural').flush(problemJson('rate-limited', 429), {
      status: 429,
      statusText: 'Too Many Requests',
      headers: { 'Retry-After': '30' },
    });
    expect(await error).toMatchObject({ kind: 'rate-limited', retryAfterSeconds: 30 });
  });

  it.each([
    ['true', { not_charged: true }, true],
    ['false', { not_charged: false }, false],
    ['ausente', {}, false],
    ['texto', { not_charged: 'true' }, false],
    ['número', { not_charged: 1 }, false],
    ['true fora de um problem+json', { not_charged: true, type: undefined }, false],
  ])('not_charged %s', async (_name, extra, expected) => {
    const error = captureError(api.createOrder(orderRequest, 'chave-1'));
    http
      .expectOne('/api/orders')
      .flush(problemJson('payment-unavailable', 503, extra), { status: 503, statusText: 'Erro' });
    expect((await error).notCharged).toBe(expected);
  });

  it('usa mensagem própria quando o erro não é problem+json', async () => {
    const error = captureError(api.getCatalog());
    http.expectOne('/api/catalog').flush('<html>502</html>', {
      status: 502,
      statusText: 'Bad Gateway',
    });
    const result = await error;
    expect(result.kind).toBe('unknown');
    expect(result.message).not.toContain('html');
  });

  it('trata queda de rede como network', async () => {
    const error = captureError(api.getCatalog());
    http.expectOne('/api/catalog').error(new ProgressEvent('error'));
    expect((await error).kind).toBe('network');
  });

  it('pagina o mural', async () => {
    const promise = api.getMural({ before: MURAL_ID, limit: 10 });
    http
      .expectOne(`/api/mural?before=${MURAL_ID}&limit=10`)
      .flush({ hall_of_fame: [], entries: [muralEntryJson], next_before: null });
    expect((await promise).entries[0]?.nickname).toBe('Tia do Pavê');
  });

  it('cobre as rotas do admin', async () => {
    const summary = api.getAdminSummary();
    http.expectOne('/api/admin/summary').flush({
      paid_total: '10.00',
      received_total: '10.00',
      gifts_total: '10.00',
      immortal_total: '0.00',
      paid_orders: 1,
      pending_orders: 0,
      refunded_orders: 0,
      open_refunds: 0,
      items: [{ item_id: 'kit-ifood', name: 'Kit', total: '10.00', contributions: 1 }],
    });
    expect((await summary).paid_total).toBe(1000);

    const orders = api.getAdminOrders({ limit: 5 });
    http.expectOne('/api/admin/orders?limit=5').flush({
      orders: [
        {
          id: ORDER_ID,
          status: 'paid',
          origin: 'shop',
          frame_name: null,
          nickname: 'Tia',
          payer_name: 'Fulana',
          payer_email: 'fulana@example.com',
          message: null,
          immortal_tier: 'none',
          total: '10.00',
          method: 'pix',
          installments: 1,
          lines: [{ item_id: 'kit-ifood', name: 'Kit', amount: '10.00', percent: '25.00' }],
          created_at: '2027-01-01T00:00:00Z',
          paid_at: '2027-01-01T00:01:00Z',
          privacy_version: null,
          privacy_accepted_at: null,
          anonymized_at: null,
          cards: [],
          pix_automatic: null,
          charge_ids: [],
          refund: null,
        },
        { ...adminOrderJson, origin: 'quadro', frame_name: 'Tio Carlos e Tia Ana', lines: [] },
      ],
      next_before: null,
    });
    const [gift, framed] = (await orders).orders;
    expect(gift?.lines[0]?.percent).toBe('25.00');
    expect([gift?.origin, gift?.frame_name]).toEqual(['shop', null]);
    expect([framed?.origin, framed?.frame_name]).toEqual(['quadro', 'Tio Carlos e Tia Ana']);

    const cancelled = api.cancelPixAutomatic(ORDER_ID);
    const cancelRequest = http.expectOne({
      method: 'DELETE',
      url: `/api/admin/orders/${ORDER_ID}/pix-automatic`,
    });
    // O servidor pode fazer duas chamadas de 15 s ao Asaas antes de responder.
    expect(cancelRequest.request.timeout).toBeGreaterThan(30_000);
    cancelRequest.flush({
      ...adminOrderJson,
      method: 'pix_automatic',
      installments: 3,
      pix_automatic: pixAutomaticPlanJson({ status: 'cancelled', next_due_date: null }),
    });
    expect((await cancelled).pix_automatic?.status).toBe('cancelled');

    const adminEntry = { ...muralEntryJson, hidden: false, order_id: ORDER_ID };
    const mural = api.getAdminMural();
    http.expectOne('/api/admin/mural').flush({ entries: [adminEntry], next_before: null });
    expect((await mural).entries[0]?.hidden).toBe(false);

    const patch = api.setMuralHidden(MURAL_ID, true);
    const request = http.expectOne({ method: 'PATCH', url: `/api/admin/mural/${MURAL_ID}` });
    expect(request.request.body).toEqual({ hidden: true });
    request.flush({ ...adminEntry, hidden: true });
    expect((await patch).hidden).toBe(true);

    const me = api.getAdminMe();
    http.expectOne('/api/admin/auth/me').flush({ email: 'john@example.com', role: 'couple' });
    expect(await me).toEqual({ email: 'john@example.com', role: 'couple' });

    const reqCode = api.requestAdminCode('john@example.com');
    const codeReq = http.expectOne({ method: 'POST', url: '/api/admin/auth/request-code' });
    expect(codeReq.request.body).toEqual({ email: 'john@example.com' });
    codeReq.flush({ received: true }, { status: 202, statusText: 'Accepted' });
    await expect(reqCode).resolves.toBeUndefined();

    const verified = api.verifyAdminCode('john@example.com', '123456');
    const verifyReq = http.expectOne({ method: 'POST', url: '/api/admin/auth/verify-code' });
    expect(verifyReq.request.body).toEqual({ email: 'john@example.com', code: '123456' });
    verifyReq.flush({ email: 'john@example.com', role: 'couple' });
    expect((await verified).role).toBe('couple');

    const logout = api.logoutAdmin();
    http
      .expectOne({ method: 'POST', url: '/api/admin/auth/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await expect(logout).resolves.toBeUndefined();

    const buyerJson = {
      id: ORDER_ID,
      email: 'maria@example.com',
      full_name: 'Maria da Silva',
      phone: '21999998888',
      has_paid_order: true,
      orders_count: 2,
      last_order_status: 'paid',
      last_order_at: '2027-01-01T12:00:00Z',
      linked_family_id: null,
    };
    const buyers = api.getAdminBuyers({ q: 'maria', status: 'paid', limit: 25 });
    http
      .expectOne('/api/admin/buyers?limit=25&q=maria&status=paid')
      .flush({ buyers: [buyerJson], next_before: null });
    expect((await buyers).buyers[0]?.phone).toBe('21999998888');

    const updatedBuyer = api.updateAdminBuyer(ORDER_ID, {
      full_name: 'Maria Clara',
      phone: '11988887777',
    });
    const updateReq = http.expectOne({ method: 'PATCH', url: `/api/admin/buyers/${ORDER_ID}` });
    expect(updateReq.request.body).toEqual({ full_name: 'Maria Clara', phone: '11988887777' });
    updateReq.flush({ ...buyerJson, full_name: 'Maria Clara', phone: '11988887777' });
    expect((await updatedBuyer).full_name).toBe('Maria Clara');

    const deletedBuyer = api.deleteAdminBuyer(ORDER_ID);
    http
      .expectOne({ method: 'DELETE', url: `/api/admin/buyers/${ORDER_ID}` })
      .flush(null, { status: 204, statusText: 'No Content' });
    await expect(deletedBuyer).resolves.toBeUndefined();

    const roundJson = {
      id: ORDER_ID,
      name: 'Rodada 1',
      sort_order: 1,
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
    };
    const settingsJson = {
      target_capacity: 150,
      weight_adult: '1.00',
      weight_child: '0.50',
      weight_baby: '0.00',
      age_label_baby: 'Bebê (0 a 5 anos)',
      age_label_child: 'Criança (6 a 10 anos)',
      age_label_adult: 'Adulto (11+ anos)',
      updated_at: '2026-01-01T00:00:00Z',
    };
    const familyJson = {
      id: ORDER_ID,
      invite_code: 'K7M2P9Q4',
      label: 'Família Silva',
      list_status: 'invited',
      priority: 1,
      group_name: 'Amigos',
      max_slots: 2,
      internal_notes: null,
      promoted_at: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      members: [],
    };

    const promoted = api.promoteAdminBuyer(ORDER_ID, {
      list_status: 'invited',
      priority: 2,
      group_name: 'Geral',
      max_slots: 2,
    });
    http.expectOne({ method: 'POST', url: `/api/admin/buyers/${ORDER_ID}/promote` }).flush({
      buyer_id: ORDER_ID,
      linked_family_id: ORDER_ID,
      family: familyJson,
    });
    expect((await promoted).linked_family_id).toBe(ORDER_ID);

    const rounds = api.getAdminRsvpRounds();
    http.expectOne('/api/admin/rsvp-rounds').flush({ rounds: [roundJson] });
    expect((await rounds).rounds[0]?.name).toBe('Rodada 1');

    const guests = api.getAdminGuestFamilies({
      list_status: 'invited',
      priority: 1,
      q: 'Silva',
      needs_reconfirmation: true,
    });
    http
      .expectOne(
        '/api/admin/guests/families?list_status=invited&priority=1&q=Silva&needs_reconfirmation=true',
      )
      .flush({ families: [familyJson], active_round: roundJson, settings: settingsJson });
    expect((await guests).families[0]?.invite_code).toBe('K7M2P9Q4');

    const preview = api.previewGuestsImport(new Blob(['a,b'], { type: 'text/csv' }), 'lista.csv');
    http.expectOne('/api/admin/guests/import/preview?filename=lista.csv').flush({
      rows_checked: 1,
      new_families: 1,
      updated_families: 0,
      new_members: 1,
      updated_members: 0,
      errors: [],
    });
    expect((await preview).new_families).toBe(1);

    expect(api.guestExportUrl({ format: 'csv', list_status: 'waitlist', group: 'Amigos' })).toBe(
      '/api/admin/guests/export?format=csv&list_status=waitlist&group=Amigos',
    );

    const dispatched = api.dispatchAdminWhatsApp({
      template_name: 'convite_inicial',
      recipient_filter: 'all_invited',
      include_qr_image_header: false,
    });
    const dispatchReq = http.expectOne({ method: 'POST', url: '/api/admin/whatsapp/dispatch' });
    expect(dispatchReq.request.body).toEqual({
      template_name: 'convite_inicial',
      recipient_filter: 'all_invited',
      include_qr_image_header: false,
    });
    dispatchReq.flush({
      template_name: 'convite_inicial',
      trigger_type: 'manual_campaign',
      round_id: ORDER_ID,
      targeted: 1,
      sent: 1,
      failed: 0,
      skipped_declined: 0,
      skipped_opt_out: 0,
      skipped_no_phone: 0,
    });
    expect((await dispatched).sent).toBe(1);

    const waMessages = api.getAdminWhatsAppMessages({
      limit: 25,
      family_id: ORDER_ID,
      status: 'sent',
    });
    http
      .expectOne(`/api/admin/whatsapp/messages?limit=25&family_id=${ORDER_ID}&status=sent`)
      .flush({
        provider: 'mock',
        messages: [
          {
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
            status: 'sent',
            error_detail: null,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
        next_before: null,
      });
    expect((await waMessages).messages[0]?.status).toBe('sent');

    const pinRecord = {
      id: ORDER_ID,
      label: 'Equipe Recepção',
      created_by_email: 'john@example.com',
      created_at: '2027-05-29T12:00:00Z',
      expires_at: '2027-05-30T12:00:00Z',
      revoked_at: null,
    };
    const issuedPin = api.createAdminCheckinPin({ label: 'Equipe Recepção' });
    const pinPost = http.expectOne({ method: 'POST', url: '/api/admin/checkin/pins' });
    expect(pinPost.request.body).toEqual({ label: 'Equipe Recepção' });
    pinPost.flush({ pin: '12345678', record: pinRecord });
    expect((await issuedPin).pin).toBe('12345678');

    const listedPins = api.getAdminCheckinPins();
    http.expectOne('/api/admin/checkin/pins').flush({ pins: [pinRecord] });
    expect((await listedPins).pins).toHaveLength(1);

    const revokedPin = api.revokeAdminCheckinPin(ORDER_ID);
    http
      .expectOne({ method: 'DELETE', url: `/api/admin/checkin/pins/${ORDER_ID}` })
      .flush(null, { status: 204, statusText: 'No Content' });
    await expect(revokedPin).resolves.toBeUndefined();

    const ckSummary = api.getAdminCheckinSummary();
    http.expectOne('/api/admin/checkin/summary').flush({
      checked_in_members: 1,
      expected_confirmed_members: 2,
      total_invited_members: 3,
      exceptional_count: 0,
      exceptional_entries: [],
      recent_events: [],
    });
    expect((await ckSummary).checked_in_members).toBe(1);

    const ckAuth = api.authCheckin('12345678');
    const ckAuthReq = http.expectOne({ method: 'POST', url: '/api/checkin/auth' });
    expect(ckAuthReq.request.body).toEqual({ pin: '12345678' });
    ckAuthReq.flush({
      pin_id: ORDER_ID,
      operator_label: 'Equipe Recepção',
      expires_at: '2027-05-30T12:00:00Z',
    });
    expect((await ckAuth).operator_label).toBe('Equipe Recepção');

    const ckSnap = api.getCheckinSnapshot();
    http.expectOne('/api/checkin/snapshot').flush({
      server_time: '2027-05-29T18:00:00Z',
      operator_label: 'Equipe Recepção',
      families: [],
      exceptional_entries: [],
    });
    expect((await ckSnap).families).toEqual([]);

    const ckSync = api.syncCheckin({ events: [], since: null });
    http.expectOne({ method: 'POST', url: '/api/checkin/sync' }).flush({
      accepted_ids: [],
      delta_events: [],
      delta_truncated: false,
      server_time: '2027-05-29T18:01:00Z',
    });
    expect((await ckSync).accepted_ids).toEqual([]);

    const ckLogout = api.logoutCheckin();
    http
      .expectOne({ method: 'POST', url: '/api/checkin/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await expect(ckLogout).resolves.toBeUndefined();
  });

  it('simula o pagamento e consulta a saúde', async () => {
    const confirm = api.simulatePayment(ORDER_ID);
    http
      .expectOne({ method: 'POST', url: `/api/dev/orders/${ORDER_ID}/confirm` })
      .flush(null, { status: 204, statusText: 'No Content' });
    await expect(confirm).resolves.toBeUndefined();

    const health = api.isHealthy();
    http.expectOne('/api/health').flush({ status: 'ok' });
    await expect(health).resolves.toBe(true);

    const ready = api.isReady();
    http
      .expectOne('/api/ready')
      .flush(problemJson('internal', 503), { status: 503, statusText: 'Unavailable' });
    await expect(ready).resolves.toBe(false);
  });
});
