import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Service } from '@angular/core';
import { firstValueFrom, type Observable } from 'rxjs';

import { toApiMoney } from '../money/money';
import { toApiError } from './api-error';
import { type Decoder, object, oneOf } from './decode';
import {
  adminBuyersDecoder,
  type AdminBuyersPage,
  type AdminCheckinPins,
  adminCheckinPinsDecoder,
  type AdminGuestFamily,
  adminGuestFamilyDecoder,
  type AdminGuestMember,
  adminGuestMemberDecoder,
  type AdminGuestsList,
  adminGuestsListDecoder,
  type AdminMe,
  adminMeDecoder,
  type AdminMuralEntry,
  adminMuralDecoder,
  adminMuralEntryDecoder,
  type AdminMuralPage,
  type AdminOrder,
  adminOrderDecoder,
  adminOrdersDecoder,
  type AdminOrdersPage,
  type AdminRefunds,
  adminRefundsDecoder,
  type AdminRounds,
  adminRoundsDecoder,
  type AdminSummary,
  adminSummaryDecoder,
  adminWhatsAppMessagesDecoder,
  type AdminWhatsAppMessagesPage,
  type Buyer,
  buyerDecoder,
  buyerPromoteDecoder,
  type BuyerPromoteView,
  type BuyerStatusFilter,
  type BuyerUpdateRequest,
  type Catalog,
  catalogDecoder,
  type CheckinSession,
  checkinSessionDecoder,
  type CheckinSnapshot,
  checkinSnapshotDecoder,
  type CheckinSummary,
  checkinSummaryDecoder,
  type CheckinSyncResult,
  checkinSyncResultDecoder,
  type CreateCheckinPinRequest,
  type CreateGuestFamilyRequest,
  type CreateGuestMemberRequest,
  type CreateRsvpRoundRequest,
  type DispatchWhatsAppRequest,
  type DispatchWhatsAppResult,
  dispatchWhatsAppResultDecoder,
  type EventSettings,
  eventSettingsDecoder,
  type EventSettingsUpdateRequest,
  type GuestListStatus,
  type GuestSummary,
  guestSummaryDecoder,
  importCommitDecoder,
  type ImportCommitResult,
  type ImportPreview,
  importPreviewDecoder,
  type InviteSession,
  inviteSessionDecoder,
  type IssuedCheckinPin,
  issuedCheckinPinDecoder,
  type MuralPage,
  muralPageDecoder,
  type OrderRequest,
  type OrderView,
  orderViewDecoder,
  type PaymentRequest,
  type PromoteBuyerRequest,
  type QuadroOrderRequest,
  type RefundAnswer,
  refundAnswerDecoder,
  type RefundRequest,
  type RsvpRound,
  rsvpRoundDecoder,
  type RsvpStatus,
  type SubmitRsvpRequest,
  type SyncCheckinBatchRequest,
  type UpdateGuestFamilyRequest,
  type UpdateGuestMemberRequest,
  type WhatsAppMessageStatus,
} from './models';

export interface PageQuery {
  readonly before?: string | null;
  readonly limit?: number;
}

export interface BuyersQuery extends PageQuery {
  readonly q?: string | null;
  readonly status?: BuyerStatusFilter | null;
}

export interface GuestsQuery {
  readonly list_status?: GuestListStatus | null;
  readonly group?: string | null;
  readonly priority?: number | null;
  readonly q?: string | null;
  readonly rsvp_status?: RsvpStatus | null;
  readonly needs_reconfirmation?: boolean;
}

export interface GuestExportQuery {
  readonly format: 'xlsx' | 'csv';
  readonly list_status?: GuestListStatus | null;
  readonly group?: string | null;
}

export interface WhatsAppMessagesQuery extends PageQuery {
  readonly family_id?: string | null;
  readonly status?: WhatsAppMessageStatus | null;
}

const READ_TIMEOUT_MS = 15_000;
/** O servidor pode falar duas vezes com o Asaas, com até 15 s em cada uma. */
const PIX_AUTO_CANCEL_TIMEOUT_MS = 35_000;
/** Maior que os 95 s do nginx e os 85 s do backend: desistir antes deixaria o resultado ambíguo. */
const ORDER_TIMEOUT_MS = 100_000;
const healthDecoder = object({ status: oneOf(['ok']) });

/** Um método por rota de docs/API_CONTRACT.md. Toda promessa rejeita só com `ApiError`. */
@Service()
export class ApiClient {
  private readonly http = inject(HttpClient);

  async isHealthy(): Promise<boolean> {
    return this.probe('/api/health');
  }

  async isReady(): Promise<boolean> {
    return this.probe('/api/ready');
  }

  getCatalog(): Promise<Catalog> {
    return this.get('/api/catalog', catalogDecoder);
  }

  /** Reuse a mesma chave ao repetir o mesmo corpo: é ela que impede a cobrança em dobro. */
  createOrder(order: OrderRequest, idempotencyKey: string): Promise<OrderView> {
    const body = {
      ...order,
      expected_total: toApiMoney(order.expected_total),
      lines: order.lines.map(({ item_id, amount }) => ({ item_id, amount: toApiMoney(amount) })),
      payment: paymentBody(order.payment),
    };
    return this.placeOrder('/api/orders', body, idempotencyKey);
  }

  /** Presente do Quadro dos Apoiadores. A chave vale como em `createOrder`. */
  createQuadroOrder(order: QuadroOrderRequest, idempotencyKey: string): Promise<OrderView> {
    const body = { ...order, amount: toApiMoney(order.amount) };
    return this.placeOrder('/api/orders/quadro', body, idempotencyKey);
  }

  getOrder(id: string): Promise<OrderView> {
    return this.get(`/api/orders/${encodeURIComponent(id)}`, orderViewDecoder);
  }

  /** Repetir é seguro: volta a situação do pedido de devolução que já existe. */
  requestRefund(request: RefundRequest): Promise<RefundAnswer> {
    return send(
      this.http.post<unknown>('/api/refund-requests', request, { timeout: READ_TIMEOUT_MS }),
      refundAnswerDecoder,
    );
  }

  getMural(query: PageQuery = {}): Promise<MuralPage> {
    return this.get('/api/mural', muralPageDecoder, query);
  }

  getAdminMe(): Promise<AdminMe> {
    return this.get('/api/admin/auth/me', adminMeDecoder);
  }

  async requestAdminCode(email: string): Promise<void> {
    await send(
      this.http.post<unknown>(
        '/api/admin/auth/request-code',
        { email },
        { timeout: READ_TIMEOUT_MS },
      ),
      () => null,
    );
  }

  verifyAdminCode(email: string, code: string): Promise<AdminMe> {
    return send(
      this.http.post<unknown>(
        '/api/admin/auth/verify-code',
        { email, code },
        { timeout: READ_TIMEOUT_MS },
      ),
      adminMeDecoder,
    );
  }

  async logoutAdmin(): Promise<void> {
    await send(
      this.http.post<unknown>('/api/admin/auth/logout', null, { timeout: READ_TIMEOUT_MS }),
      () => null,
    );
  }

  getAdminBuyers(query: BuyersQuery = {}): Promise<AdminBuyersPage> {
    let params = pageParams(query);
    if (query.q?.trim()) {
      params = params.set('q', query.q.trim());
    }
    if (query.status) {
      params = params.set('status', query.status);
    }
    return send(
      this.http.get<unknown>('/api/admin/buyers', { params, timeout: READ_TIMEOUT_MS }),
      adminBuyersDecoder,
    );
  }

  updateAdminBuyer(id: string, body: BuyerUpdateRequest): Promise<Buyer> {
    return send(
      this.http.patch<unknown>(`/api/admin/buyers/${encodeURIComponent(id)}`, body, {
        timeout: READ_TIMEOUT_MS,
      }),
      buyerDecoder,
    );
  }

  async deleteAdminBuyer(id: string): Promise<void> {
    await send(
      this.http.delete<unknown>(`/api/admin/buyers/${encodeURIComponent(id)}`, {
        timeout: READ_TIMEOUT_MS,
      }),
      () => null,
    );
  }

  promoteAdminBuyer(id: string, body: PromoteBuyerRequest): Promise<BuyerPromoteView> {
    return send(
      this.http.post<unknown>(`/api/admin/buyers/${encodeURIComponent(id)}/promote`, body, {
        timeout: READ_TIMEOUT_MS,
      }),
      buyerPromoteDecoder,
    );
  }

  enterInvite(inviteCode: string): Promise<InviteSession> {
    return send(
      this.http.post<unknown>(
        '/api/invite/enter',
        { invite_code: inviteCode },
        { timeout: READ_TIMEOUT_MS },
      ),
      inviteSessionDecoder,
    );
  }

  async logoutInvite(): Promise<void> {
    await send(
      this.http.post<unknown>('/api/invite/logout', null, { timeout: READ_TIMEOUT_MS }),
      () => null,
    );
  }

  getInviteSession(): Promise<InviteSession> {
    return this.get('/api/invite/session', inviteSessionDecoder);
  }

  submitInviteRsvp(body: SubmitRsvpRequest): Promise<InviteSession> {
    return send(
      this.http.put<unknown>('/api/invite/rsvp', body, { timeout: READ_TIMEOUT_MS }),
      inviteSessionDecoder,
    );
  }

  getAdminEventSettings(): Promise<EventSettings> {
    return this.get('/api/admin/event-settings', eventSettingsDecoder);
  }

  updateAdminEventSettings(body: EventSettingsUpdateRequest): Promise<EventSettings> {
    return send(
      this.http.patch<unknown>('/api/admin/event-settings', body, { timeout: READ_TIMEOUT_MS }),
      eventSettingsDecoder,
    );
  }

  getAdminRsvpRounds(): Promise<AdminRounds> {
    return this.get('/api/admin/rsvp-rounds', adminRoundsDecoder);
  }

  createAdminRsvpRound(body: CreateRsvpRoundRequest): Promise<RsvpRound> {
    return send(
      this.http.post<unknown>('/api/admin/rsvp-rounds', body, { timeout: READ_TIMEOUT_MS }),
      rsvpRoundDecoder,
    );
  }

  activateAdminRsvpRound(roundId: string): Promise<RsvpRound> {
    return send(
      this.http.post<unknown>(
        `/api/admin/rsvp-rounds/${encodeURIComponent(roundId)}/activate`,
        null,
        {
          timeout: READ_TIMEOUT_MS,
        },
      ),
      rsvpRoundDecoder,
    );
  }

  getAdminGuestsSummary(): Promise<GuestSummary> {
    return this.get('/api/admin/guests/summary', guestSummaryDecoder);
  }

  getAdminGuestFamilies(query: GuestsQuery = {}): Promise<AdminGuestsList> {
    let params = new HttpParams();
    if (query.list_status) {
      params = params.set('list_status', query.list_status);
    }
    if (query.group?.trim()) {
      params = params.set('group', query.group.trim());
    }
    if (query.priority !== null && query.priority !== undefined) {
      params = params.set('priority', query.priority);
    }
    if (query.q?.trim()) {
      params = params.set('q', query.q.trim());
    }
    if (query.rsvp_status) {
      params = params.set('rsvp_status', query.rsvp_status);
    }
    if (query.needs_reconfirmation) {
      params = params.set('needs_reconfirmation', 'true');
    }
    return send(
      this.http.get<unknown>('/api/admin/guests/families', { params, timeout: READ_TIMEOUT_MS }),
      adminGuestsListDecoder,
    );
  }

  createAdminGuestFamily(body: CreateGuestFamilyRequest): Promise<AdminGuestFamily> {
    return send(
      this.http.post<unknown>('/api/admin/guests/families', body, { timeout: READ_TIMEOUT_MS }),
      adminGuestFamilyDecoder,
    );
  }

  updateAdminGuestFamily(id: string, body: UpdateGuestFamilyRequest): Promise<AdminGuestFamily> {
    return send(
      this.http.patch<unknown>(`/api/admin/guests/families/${encodeURIComponent(id)}`, body, {
        timeout: READ_TIMEOUT_MS,
      }),
      adminGuestFamilyDecoder,
    );
  }

  promoteAdminGuestFamily(id: string): Promise<AdminGuestFamily> {
    return send(
      this.http.post<unknown>(
        `/api/admin/guests/families/${encodeURIComponent(id)}/promote`,
        null,
        {
          timeout: READ_TIMEOUT_MS,
        },
      ),
      adminGuestFamilyDecoder,
    );
  }

  async deleteAdminGuestFamily(id: string): Promise<void> {
    await send(
      this.http.delete<unknown>(`/api/admin/guests/families/${encodeURIComponent(id)}`, {
        timeout: READ_TIMEOUT_MS,
      }),
      () => null,
    );
  }

  addAdminGuestMember(familyId: string, body: CreateGuestMemberRequest): Promise<AdminGuestMember> {
    return send(
      this.http.post<unknown>(
        `/api/admin/guests/families/${encodeURIComponent(familyId)}/members`,
        body,
        { timeout: READ_TIMEOUT_MS },
      ),
      adminGuestMemberDecoder,
    );
  }

  updateAdminGuestMember(
    memberId: string,
    body: UpdateGuestMemberRequest,
  ): Promise<AdminGuestMember> {
    return send(
      this.http.patch<unknown>(`/api/admin/guests/members/${encodeURIComponent(memberId)}`, body, {
        timeout: READ_TIMEOUT_MS,
      }),
      adminGuestMemberDecoder,
    );
  }

  async deleteAdminGuestMember(memberId: string): Promise<void> {
    await send(
      this.http.delete<unknown>(`/api/admin/guests/members/${encodeURIComponent(memberId)}`, {
        timeout: READ_TIMEOUT_MS,
      }),
      () => null,
    );
  }

  previewGuestsImport(file: Blob, filename: string): Promise<ImportPreview> {
    return send(
      this.http.post<unknown>('/api/admin/guests/import/preview', file, {
        params: new HttpParams().set('filename', filename),
        timeout: ORDER_TIMEOUT_MS,
      }),
      importPreviewDecoder,
    );
  }

  commitGuestsImport(file: Blob, filename: string): Promise<ImportCommitResult> {
    return send(
      this.http.post<unknown>('/api/admin/guests/import/commit', file, {
        params: new HttpParams().set('filename', filename),
        timeout: ORDER_TIMEOUT_MS,
      }),
      importCommitDecoder,
    );
  }

  guestExportUrl(query: GuestExportQuery): string {
    const params = new URLSearchParams({ format: query.format });
    if (query.list_status) {
      params.set('list_status', query.list_status);
    }
    if (query.group?.trim()) {
      params.set('group', query.group.trim());
    }
    return `/api/admin/guests/export?${params.toString()}`;
  }

  dispatchAdminWhatsApp(body: DispatchWhatsAppRequest): Promise<DispatchWhatsAppResult> {
    return send(
      this.http.post<unknown>('/api/admin/whatsapp/dispatch', body, { timeout: ORDER_TIMEOUT_MS }),
      dispatchWhatsAppResultDecoder,
    );
  }

  getAdminWhatsAppMessages(query: WhatsAppMessagesQuery = {}): Promise<AdminWhatsAppMessagesPage> {
    let params = pageParams(query);
    if (query.family_id) {
      params = params.set('family_id', query.family_id);
    }
    if (query.status) {
      params = params.set('status', query.status);
    }
    return send(
      this.http.get<unknown>('/api/admin/whatsapp/messages', { params, timeout: READ_TIMEOUT_MS }),
      adminWhatsAppMessagesDecoder,
    );
  }

  createAdminCheckinPin(body: CreateCheckinPinRequest): Promise<IssuedCheckinPin> {
    return send(
      this.http.post<unknown>('/api/admin/checkin/pins', body, { timeout: READ_TIMEOUT_MS }),
      issuedCheckinPinDecoder,
    );
  }

  getAdminCheckinPins(): Promise<AdminCheckinPins> {
    return this.get('/api/admin/checkin/pins', adminCheckinPinsDecoder);
  }

  async revokeAdminCheckinPin(pinId: string): Promise<void> {
    await send(
      this.http.delete<unknown>(`/api/admin/checkin/pins/${encodeURIComponent(pinId)}`, {
        timeout: READ_TIMEOUT_MS,
      }),
      () => null,
    );
  }

  getAdminCheckinSummary(): Promise<CheckinSummary> {
    return this.get('/api/admin/checkin/summary', checkinSummaryDecoder);
  }

  authCheckin(pin: string): Promise<CheckinSession> {
    return send(
      this.http.post<unknown>('/api/checkin/auth', { pin }, { timeout: READ_TIMEOUT_MS }),
      checkinSessionDecoder,
    );
  }

  async logoutCheckin(): Promise<void> {
    await send(
      this.http.post<unknown>('/api/checkin/logout', null, { timeout: READ_TIMEOUT_MS }),
      () => null,
    );
  }

  getCheckinSnapshot(): Promise<CheckinSnapshot> {
    return this.get('/api/checkin/snapshot', checkinSnapshotDecoder);
  }

  syncCheckin(body: SyncCheckinBatchRequest): Promise<CheckinSyncResult> {
    return send(
      this.http.post<unknown>('/api/checkin/sync', body, { timeout: READ_TIMEOUT_MS }),
      checkinSyncResultDecoder,
    );
  }

  getAdminSummary(): Promise<AdminSummary> {
    return this.get('/api/admin/summary', adminSummaryDecoder);
  }

  getAdminOrders(query: PageQuery = {}): Promise<AdminOrdersPage> {
    return this.get('/api/admin/orders', adminOrdersDecoder, query);
  }

  getAdminRefunds(): Promise<AdminRefunds> {
    return this.get('/api/admin/refunds', adminRefundsDecoder);
  }

  /** Encerra o pedido de devolução sem devolver, ou o reabre. */
  setRefundClosed(orderId: string, closed: boolean): Promise<AdminOrder> {
    return send(
      this.http.patch<unknown>(
        `/api/admin/refunds/${encodeURIComponent(orderId)}`,
        { closed },
        { timeout: READ_TIMEOUT_MS },
      ),
      adminOrderDecoder,
    );
  }

  getAdminMural(query: PageQuery = {}): Promise<AdminMuralPage> {
    return this.get('/api/admin/mural', adminMuralDecoder, query);
  }

  setMuralHidden(id: string, hidden: boolean): Promise<AdminMuralEntry> {
    return send(
      this.http.patch<unknown>(
        `/api/admin/mural/${encodeURIComponent(id)}`,
        { hidden },
        { timeout: READ_TIMEOUT_MS },
      ),
      adminMuralEntryDecoder,
    );
  }

  /** Apaga de vez os dados pessoais do pedido (LGPD, art. 18). Não tem volta. */
  anonymizeOrder(id: string): Promise<AdminOrder> {
    return send(
      this.http.delete<unknown>(`/api/admin/orders/${encodeURIComponent(id)}/personal-data`, {
        timeout: READ_TIMEOUT_MS,
      }),
      adminOrderDecoder,
    );
  }

  /** Cancela a autorização do Pix Automático no Asaas. As próximas parcelas não serão debitadas. */
  cancelPixAutomatic(orderId: string): Promise<AdminOrder> {
    return send(
      this.http.delete<unknown>(`/api/admin/orders/${encodeURIComponent(orderId)}/pix-automatic`, {
        timeout: PIX_AUTO_CANCEL_TIMEOUT_MS,
      }),
      adminOrderDecoder,
    );
  }

  /** Só existe com o gateway mock (`catalog.payment.sandbox`); fora dele responde `not-found`. */
  async simulatePayment(orderId: string): Promise<void> {
    await send(
      this.http.post<unknown>(`/api/dev/orders/${encodeURIComponent(orderId)}/confirm`, null, {
        timeout: READ_TIMEOUT_MS,
      }),
      () => null,
    );
  }

  private placeOrder(url: string, body: object, idempotencyKey: string): Promise<OrderView> {
    return send(
      this.http.post<unknown>(url, body, {
        headers: new HttpHeaders({ 'Idempotency-Key': idempotencyKey }),
        timeout: ORDER_TIMEOUT_MS,
      }),
      orderViewDecoder,
    );
  }

  private get<T>(url: string, decoder: Decoder<T>, query: PageQuery = {}): Promise<T> {
    return send(
      this.http.get<unknown>(url, { params: pageParams(query), timeout: READ_TIMEOUT_MS }),
      decoder,
    );
  }

  private async probe(url: string): Promise<boolean> {
    return this.get(url, healthDecoder).then(
      () => true,
      () => false,
    );
  }
}

function pageParams(query: PageQuery): HttpParams {
  let params = new HttpParams();
  if (query.before) {
    params = params.set('before', query.before);
  }
  if (query.limit !== undefined) {
    params = params.set('limit', query.limit);
  }
  return params;
}

function paymentBody(payment: PaymentRequest): object {
  return payment.method === 'two_cards'
    ? {
        ...payment,
        cards: payment.cards.map((share) => ({ ...share, amount: toApiMoney(share.amount) })),
      }
    : payment;
}

async function send<T>(request: Observable<unknown>, decoder: Decoder<T>): Promise<T> {
  try {
    return decoder(await firstValueFrom(request), '');
  } catch (error) {
    throw toApiError(error);
  }
}
