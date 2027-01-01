/**
 * Modelos do contrato (docs/API_CONTRACT.md) já validados. Os nomes seguem o `snake_case` do JSON;
 * a única conversão é a de dinheiro, que vira `Cents`.
 */
import { type Cents, parseApiMoney } from '../money/money';
import {
  array,
  boolean,
  type Decoded,
  type Decoder,
  DecodeError,
  integer,
  matching,
  nullable,
  object,
  oneOf,
  string,
} from './decode';

const money: Decoder<Cents> = (value, path) => {
  const amount = parseApiMoney(string(value, path));
  if (amount === null) {
    throw new DecodeError(path, 'valor decimal com 2 casas');
  }
  return amount;
};
const isoDate: Decoder<string> = (value, path) => {
  const text = string(value, path);
  if (!/^\d{4}-\d{2}-\d{2}T/.test(text) || Number.isNaN(Date.parse(text))) {
    throw new DecodeError(path, 'data ISO 8601');
  }
  return text;
};
const uuid = matching(/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i, 'UUID');
const calendarDate = matching(/^\d{4}-\d{2}-\d{2}$/, 'data AAAA-MM-DD');
const slug = matching(/^[a-z\d]+(?:-[a-z\d]+)*$/, 'slug');

export const ORDER_STATUSES = ['pending', 'paid', 'declined', 'expired', 'refunded'] as const;
/** De onde veio o pedido: da lojinha ou do Quadro dos Apoiadores (`/quadro`). */
export const ORDER_ORIGINS = ['shop', 'quadro'] as const;
export const PAYMENT_METHODS = [
  'pix',
  'credit_card',
  'boleto',
  'two_cards',
  'pix_automatic',
] as const;
export const PIX_AUTO_AUTH_STATUSES = [
  'created',
  'active',
  'cancelled',
  'refused',
  'expired',
] as const;
export const INSTALLMENT_STATUSES = [
  'scheduled',
  'created',
  'paid',
  'refused',
  'cancelled',
  'refunded',
] as const;
/** Os recados pagos do mural, do mais simples ao mais caro. */
export const MESSAGE_TIERS = ['common', 'gold', 'legendary'] as const;
/** Nível do recado de um pedido. `none` é o pedido sem recado: nada vai para o mural. */
export const IMMORTAL_TIERS = ['none', ...MESSAGE_TIERS] as const;

export const REFUND_REASONS = [
  'duplicate',
  'wrong_amount',
  'site_failure',
  'unrecognized',
  'changed_mind',
  'other',
] as const;
export const REFUND_STATES = ['awaiting_couple', 'in_progress', 'closed', 'done'] as const;
export const ADMIN_ROLES = ['couple', 'planner'] as const;
export const BUYER_STATUS_FILTERS = ['paid', 'unpaid'] as const;

export type RefundReason = (typeof REFUND_REASONS)[number];
export type OrderStatus = (typeof ORDER_STATUSES)[number];
export type OrderOrigin = (typeof ORDER_ORIGINS)[number];
export type PaymentMethod = (typeof PAYMENT_METHODS)[number];
export type PixAutoAuthStatus = (typeof PIX_AUTO_AUTH_STATUSES)[number];
export type InstallmentStatus = (typeof INSTALLMENT_STATUSES)[number];
export type MessageTierId = (typeof MESSAGE_TIERS)[number];
export type ImmortalTierId = (typeof IMMORTAL_TIERS)[number];
export type AdminRole = (typeof ADMIN_ROLES)[number];
export type BuyerStatusFilter = (typeof BUYER_STATUS_FILTERS)[number];

/** Um ou dois cartões: a confirmação vem da operadora, e a devolução é automática. */
export function isCardMethod(method: PaymentMethod): boolean {
  return method === 'credit_card' || method === 'two_cards';
}

export function isFinalStatus(status: OrderStatus): boolean {
  return status !== 'pending';
}

const category = object({ id: slug, name: string, tagline: string });
const caption = object({ min_percent: integer(1), text: string });
const catalogItem = object({
  id: slug,
  category_id: slug,
  name: string,
  description: string,
  price: money,
  /** Nome do desenho em shared/art/item-sprites.ts. */
  sprite: slug,
  captions: array(caption),
  overkill_caption: string,
  upsell: boolean,
});
const percentChip = object({ id: slug, label: string, percent: integer(1, 100) });
const immortalTier = object({
  id: oneOf(MESSAGE_TIERS),
  name: string,
  price: money,
  description: string,
});

export const catalogDecoder = object({
  categories: array(category),
  items: array(catalogItem),
  chips: array(percentChip),
  default_percent: integer(1, 100),
  immortal_tiers: array(immortalTier),
  limits: object({
    message_max_length: integer(1),
    nickname_max_length: integer(1),
    max_lines: integer(1),
    max_order_total: money,
  }),
  payment: object({
    methods: array(oneOf(PAYMENT_METHODS)),
    min_charge: money,
    min_installment: money,
    max_installments: integer(1),
    /** Limite das bandeiras que não são Visa nem Mastercard. */
    max_installments_other_brands: integer(1),
    pix_automatic_max_installments: integer(2),
    sandbox: boolean,
  }),
});

const pixAutomaticView = object({
  status: oneOf(PIX_AUTO_AUTH_STATUSES),
  first_amount: money,
  installment_amount: money,
  installments_paid: integer(0),
  paid_amount: money,
  /** Vencimento da 2ª parcela: é quando os débitos automáticos começam. */
  start_date: calendarDate,
  /** Fim da autorização no Asaas, dias depois da última parcela. Para a tela, use `lastDueDate`. */
  finish_date: calendarDate,
  next_due_date: nullable(calendarDate),
  installments: array(
    object({
      number: integer(1),
      amount: money,
      due_date: calendarDate,
      status: oneOf(INSTALLMENT_STATUSES),
      paid_at: nullable(isoDate),
    }),
  ),
});

/** Quanto vai em cada um dos dois cartões. Vazio nas outras formas de pagamento. */
const cardShares = array(object({ amount: money, installments: integer(1) }));
const refundFields = { state: oneOf(REFUND_STATES), requested_at: isoDate };
const refundView = object(refundFields);
export const refundAnswerDecoder = object({
  method: oneOf(PAYMENT_METHODS),
  refund: refundView,
});

export const orderStatusDecoder = object({ status: oneOf(ORDER_STATUSES) });

export const orderViewDecoder = object({
  id: uuid,
  status: oneOf(ORDER_STATUSES),
  origin: oneOf(ORDER_ORIGINS),
  /** O texto do convidado para o quadro. Nulo na lojinha e em quem deixou em branco. */
  frame_name: nullable(string),
  total: money,
  gifts_total: money,
  immortal_total: money,
  method: oneOf(PAYMENT_METHODS),
  installments: integer(1),
  lines: array(object({ item_id: slug, name: string, amount: money, overkill: boolean })),
  immortal_tier: oneOf(IMMORTAL_TIERS),
  pix: nullable(
    object({
      qr_code_base64: matching(/^[A-Za-z\d+/]+={0,2}$/, 'imagem em base64'),
      copy_paste: string,
      expires_at: isoDate,
    }),
  ),
  boleto: nullable(
    object({
      digitable_line: matching(/^\d{47,48}$/, 'linha digitável'),
      barcode: matching(/^\d{44}$/, 'código de barras'),
      due_date: calendarDate,
    }),
  ),
  pix_automatic: nullable(pixAutomaticView),
  cards: cardShares,
  created_at: isoDate,
  paid_at: nullable(isoDate),
  refund: nullable(refundView),
});

const muralFields = {
  id: uuid,
  nickname: string,
  message: string,
  item_names: array(string),
  tier: oneOf(MESSAGE_TIERS),
  published_at: isoDate,
};
export const muralPageDecoder = object({
  hall_of_fame: array(object(muralFields)),
  entries: array(object(muralFields)),
  next_before: nullable(uuid),
});

export const adminSummaryDecoder = object({
  paid_total: money,
  received_total: money,
  gifts_total: money,
  immortal_total: money,
  paid_orders: integer(),
  pending_orders: integer(),
  refunded_orders: integer(),
  /** Só as devoluções que esperam uma decisão do casal. */
  open_refunds: integer(),
  items: array(object({ item_id: slug, name: string, total: money, contributions: integer() })),
});

export const adminOrderDecoder = object({
  id: uuid,
  status: oneOf(ORDER_STATUSES),
  origin: oneOf(ORDER_ORIGINS),
  /** Some junto com os outros dados pessoais. */
  frame_name: nullable(string),
  /** Sem recado, ou com recado sem apelido. */
  nickname: nullable(string),
  /** Nome e e-mail somem quando os dados do pedido são anonimizados. */
  payer_name: nullable(string),
  payer_email: nullable(string),
  message: nullable(string),
  immortal_tier: oneOf(IMMORTAL_TIERS),
  total: money,
  method: oneOf(PAYMENT_METHODS),
  installments: integer(1),
  lines: array(
    object({
      item_id: slug,
      name: string,
      amount: money,
      percent: matching(/^\d+\.\d{2}$/, 'percentual com 2 casas'),
    }),
  ),
  created_at: isoDate,
  paid_at: nullable(isoDate),
  /** Aceite dos Termos e da Política. Nulo em pedidos anteriores a ele. */
  privacy_version: nullable(string),
  privacy_accepted_at: nullable(isoDate),
  anonymized_at: nullable(isoDate),
  cards: cardShares,
  pix_automatic: nullable(pixAutomaticView),
  /** Códigos das cobranças, ou dos parcelamentos, no Asaas. São dois quando se paga com dois cartões. */
  charge_ids: array(string),
  refund: nullable(
    object({
      ...refundFields,
      /** Os dois somem com os dados pessoais. */
      reason: nullable(oneOf(REFUND_REASONS)),
      comment: nullable(string),
      closed_at: nullable(isoDate),
    }),
  ),
});
export const adminRefundsDecoder = object({
  open: array(adminOrderDecoder),
  finished: array(adminOrderDecoder),
});
export const adminOrdersDecoder = object({
  orders: array(adminOrderDecoder),
  next_before: nullable(uuid),
});

export const adminMuralEntryDecoder = object({ ...muralFields, hidden: boolean, order_id: uuid });
export const adminMuralDecoder = object({
  entries: array(adminMuralEntryDecoder),
  next_before: nullable(uuid),
});

export const adminMeDecoder = object({
  email: string,
  role: oneOf(ADMIN_ROLES),
});

export const buyerDecoder = object({
  id: uuid,
  email: string,
  full_name: string,
  phone: matching(/^\d{10,11}$/, 'telefone com 10 ou 11 dígitos'),
  has_paid_order: boolean,
  orders_count: integer(1),
  last_order_status: oneOf(ORDER_STATUSES),
  last_order_at: isoDate,
  linked_family_id: nullable(uuid),
});

export const adminBuyersDecoder = object({
  buyers: array(buyerDecoder),
  next_before: nullable(string),
});

export type Catalog = Decoded<typeof catalogDecoder>;
export type Category = Decoded<typeof category>;
export type CatalogItem = Decoded<typeof catalogItem>;
export type ItemCaption = Decoded<typeof caption>;
export type PercentChip = Decoded<typeof percentChip>;
export type ImmortalTier = Decoded<typeof immortalTier>;
export type OrderView = Decoded<typeof orderViewDecoder>;
export type OrderLineView = OrderView['lines'][number];
export type RefundView = Decoded<typeof refundView>;
export type RefundAnswer = Decoded<typeof refundAnswerDecoder>;
export type PixCharge = NonNullable<OrderView['pix']>;
export type BoletoCharge = NonNullable<OrderView['boleto']>;
export type PixAutomaticView = Decoded<typeof pixAutomaticView>;
export type PixAutomaticInstallment = PixAutomaticView['installments'][number];
export type MuralPage = Decoded<typeof muralPageDecoder>;
export type MuralEntry = MuralPage['entries'][number];
export type AdminMe = Decoded<typeof adminMeDecoder>;
export type Buyer = Decoded<typeof buyerDecoder>;
export type AdminBuyersPage = Decoded<typeof adminBuyersDecoder>;
export type AdminSummary = Decoded<typeof adminSummaryDecoder>;
export type AdminOrdersPage = Decoded<typeof adminOrdersDecoder>;
export type AdminOrder = Decoded<typeof adminOrderDecoder>;
export type AdminRefunds = Decoded<typeof adminRefundsDecoder>;
export type AdminMuralPage = Decoded<typeof adminMuralDecoder>;
export type AdminMuralEntry = Decoded<typeof adminMuralEntryDecoder>;

export interface BuyerUpdateRequest {
  readonly full_name: string;
  readonly phone: string;
}

export interface OrderLineRequest {
  readonly item_id: string;
  readonly amount: Cents;
}

/** Dados fiscais: só passam pelo formulário e pela requisição. Nunca guarde em store ou storage. */
export interface PayerRequest {
  readonly full_name: string;
  readonly cpf: string;
  readonly email: string;
  readonly phone: string;
}

export interface CardRequest {
  readonly holder_name: string;
  readonly number: string;
  readonly expiry_month: string;
  readonly expiry_year: string;
  readonly cvv: string;
}

export interface BillingRequest {
  readonly postal_code: string;
  readonly address_number: string;
}

export interface CreditCardRequest {
  readonly method: 'credit_card';
  readonly installments: number;
  readonly card: CardRequest;
  readonly billing: BillingRequest;
}

export interface CardShareRequest {
  readonly amount: Cents;
  readonly installments: number;
  readonly card: CardRequest;
}

export interface TwoCardsRequest {
  readonly method: 'two_cards';
  /** A soma dos dois valores é o total do pedido. */
  readonly cards: readonly [CardShareRequest, CardShareRequest];
  readonly billing: BillingRequest;
}

export interface PixAutomaticRequest {
  readonly method: 'pix_automatic';
  readonly installments: number;
}

export type PaymentRequest =
  { readonly method: 'pix' | 'boleto' } | CreditCardRequest | TwoCardsRequest | PixAutomaticRequest;

export interface OrderRequest {
  readonly immortal_tier: ImmortalTierId;
  /** Obrigatório com recado e nulo quando o nível é `none`, assim como o apelido, que é sempre opcional. */
  readonly message: string | null;
  readonly nickname: string | null;
  /** Versão dos Termos e da Política que o convidado aceitou (core/legal/legal.ts). */
  readonly privacy_version: string;
  /** O total do botão de pagar: se o servidor chegar a outro valor, ele recusa em vez de cobrar. */
  readonly expected_total: Cents;
  readonly lines: readonly OrderLineRequest[];
  readonly payer: PayerRequest;
  readonly payment: PaymentRequest;
}

/** Corpo de `POST /api/orders/quadro`: um valor livre, sem itens nem recado. */
export interface QuadroOrderRequest {
  readonly amount: Cents;
  /** Nulo se o convidado deixou em branco. */
  readonly frame_name: string | null;
  readonly privacy_version: string;
  readonly payer: PayerRequest;
  readonly payment: QuadroPaymentRequest;
}

/** O quadro aceita só Pix e um cartão de crédito. */
export type QuadroPaymentRequest = { readonly method: 'pix' } | CreditCardRequest;

export interface RefundRequest {
  readonly order_id: string;
  readonly email: string;
  readonly reason: RefundReason;
  readonly comment: string | null;
}

export * from './checkin-models';
export * from './guest-models';
export * from './whatsapp-models';
