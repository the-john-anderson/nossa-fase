import { type MessageFields } from '../core/state/order-draft.store';

/** Respostas JSON válidas segundo docs/API_CONTRACT.md, para os testes. */
export const ORDER_ID = '0198a5b2-1111-7000-8000-000000000001';
export const MURAL_ID = '0198a5b2-2222-7000-8000-000000000002';

export const WITHOUT_MESSAGE: MessageFields = {
  immortal_tier: 'none',
  message: null,
  nickname: null,
};

export const catalogJson = {
  categories: [
    { id: 'sala', name: 'Sala & Entretenimento', tagline: 'Trailer garantido.' },
    { id: 'cozinha', name: 'Sobrevivência na Cozinha', tagline: 'Miojo gourmet.' },
    { id: 'faxina', name: 'Faxina & Sanidade Mental', tagline: 'Sem itens nesta fixture.' },
  ],
  items: [
    {
      id: 'sofa-soneca',
      category_id: 'sala',
      name: 'Sofá da Soneca Lendária',
      description: 'Só acorda com cheiro de pizza.',
      price: '3200.00',
      sprite: 'sofa-soneca',
      captions: [
        { min_percent: 1, text: 'Um botão do sofá.' },
        { min_percent: 100, text: 'Sofá inteiro!' },
      ],
      overkill_caption: 'O sofá ganhou um sofá.',
      upsell: false,
    },
    {
      id: 'kit-ifood',
      category_id: 'cozinha',
      name: 'Kit Emergência Queimei o Jantar',
      description: 'Chega em 50 minutos.',
      price: '40.00',
      sprite: 'kit-ifood',
      captions: [{ min_percent: 1, text: 'O sachê de ketchup.' }],
      overkill_caption: 'Pediu sobremesa.',
      upsell: true,
    },
  ],
  chips: [
    { id: 'basica', label: 'Cota Básica', percent: 10 },
    { id: 'povo', label: '⭐ Escolha do Povo', percent: 35 },
  ],
  default_percent: 35,
  immortal_tiers: [
    { id: 'common', name: 'Recado Comum', price: '1.00', description: 'No mural.' },
    { id: 'gold', name: 'Recado Imortal Dourado', price: '50.00', description: 'Dourado.' },
    { id: 'legendary', name: 'Modo Lendário', price: '100.00', description: 'Holográfico.' },
  ],
  limits: {
    message_max_length: 280,
    nickname_max_length: 40,
    max_lines: 20,
    max_order_total: '50000.00',
  },
  payment: {
    methods: ['pix', 'credit_card', 'pix_automatic'],
    min_charge: '5.00',
    min_installment: '5.00',
    max_installments: 21,
    max_installments_other_brands: 12,
    pix_automatic_max_installments: 12,
    sandbox: true,
  },
};

export const orderJson = {
  id: ORDER_ID,
  status: 'pending',
  origin: 'shop',
  frame_name: null,
  total: '370.00',
  gifts_total: '320.00',
  immortal_total: '50.00',
  method: 'pix',
  installments: 1,
  lines: [{ item_id: 'sofa-soneca', name: 'Sofá', amount: '320.00', overkill: false }],
  immortal_tier: 'gold',
  pix: { qr_code_base64: 'iVBORw0KGgo=', copy_paste: '000201', expires_at: '2027-01-02T00:00:00Z' },
  boleto: null,
  pix_automatic: null,
  cards: [],
  created_at: '2027-01-01T00:00:00Z',
  paid_at: null,
  refund: null,
};

export function pixAutomaticPlanJson(
  overrides: Readonly<Record<string, unknown>> = {},
): Record<string, unknown> {
  return {
    status: 'active',
    first_amount: '123.34',
    installment_amount: '123.33',
    installments_paid: 1,
    paid_amount: '123.34',
    // Início dos débitos (2ª parcela) e fim da autorização: 10 dias depois da última parcela.
    start_date: '2027-02-01',
    finish_date: '2027-03-11',
    next_due_date: '2027-02-01',
    installments: [
      {
        number: 1,
        amount: '123.34',
        due_date: '2027-01-01',
        status: 'paid',
        paid_at: '2027-01-01T00:05:00Z',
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
    ...overrides,
  };
}

export const adminSummaryJson = {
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

/** O presente do Quadro dos Apoiadores: um valor só, sem itens nem recado. */
export const quadroOrderJson = {
  ...orderJson,
  origin: 'quadro',
  frame_name: 'Tio Carlos e Tia Ana',
  total: '100.00',
  gifts_total: '100.00',
  immortal_total: '0.00',
  lines: [],
  immortal_tier: 'none',
};

export const adminOrderJson = {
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

export const muralEntryJson = {
  id: MURAL_ID,
  nickname: 'Tia do Pavê',
  message: 'Felicidades!',
  item_names: ['Sofá da Soneca Lendária'],
  tier: 'common',
  published_at: '2027-01-01T00:00:00Z',
};

export function problemJson(slug: string, status: number, extra: object = {}): object {
  return {
    type: `urn:nossafase:error:${slug}`,
    title: 'Erro',
    status,
    detail: `Detalhe de ${slug}.`,
    instance: '/api/teste',
    request_id: 'req-1',
    trace_id: 'trace-1',
    ...extra,
  };
}
