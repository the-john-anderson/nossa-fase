import { type Signal, type WritableSignal } from '@angular/core';
import {
  apply,
  type FieldTree,
  form,
  hidden,
  MAX_LENGTH,
  metadata,
  required,
  schema,
  type SchemaPath,
  validate,
} from '@angular/forms/signals';

import { type FieldError } from '../../core/api/api-error';
import {
  type BillingRequest,
  type CardRequest,
  type CardShareRequest,
  isCardMethod,
  type OrderRequest,
  type PaymentMethod,
  type PaymentRequest,
} from '../../core/api/models';
import { cents, type Cents, formatBrl } from '../../core/money/money';
import {
  cardBrand,
  cvvLengths,
  digitsOf,
  isExpired,
  isValidCardNumber,
  isValidCpf,
  isValidPhone,
  parseExpiry,
} from './br-documents';
import { splitProblem } from './card-split';
import { EMAIL } from './email';
import { canUsePixAutomatic } from './pix-automatic';

export interface CardModel {
  readonly holder_name: string;
  readonly number: string;
  readonly expiry: string;
  readonly cvv: string;
  readonly installments: number;
}

export interface BillingModel {
  readonly postal_code: string;
  readonly address_number: string;
  readonly phone: string;
}

/** Só vive no componente do checkout: nunca vai para store, storage ou log. */
export interface CheckoutModel {
  readonly nickname: string;
  readonly message: string;
  readonly full_name: string;
  readonly cpf: string;
  readonly email: string;
  readonly accept_terms: boolean;
  readonly method: PaymentMethod;
  /** Parcelas escolhidas para o Pix Automático (2..N). */
  readonly pix_auto_installments: number;
  /** Com dois cartões, quanto vai no primeiro, em reais. O segundo paga o restante. */
  readonly first_amount: string;
  /** O cartão único, ou o primeiro dos dois. */
  readonly first: CardModel;
  readonly second: CardModel;
  readonly billing: BillingModel;
}

export interface CheckoutRules {
  readonly nicknameMax: Signal<number>;
  readonly messageMax: Signal<number>;
  /** Resposta à pergunta do recado: só com "Sim" ele é pedido. */
  readonly wantsMessage: Signal<boolean>;
  /** Motivo ligado ao total (piso, teto) que impede cobrar, ou `null`. */
  readonly totalProblem: Signal<string | null>;
  readonly total: Signal<Cents>;
  /** Mínimo de uma cobrança: com dois cartões, vale para cada um. */
  readonly minCharge: Signal<Cents>;
  /** Mínimo de cada parcela no cartão e no Pix Automático. */
  readonly minInstallment: Signal<Cents>;
  /** Máximo de parcelas aceitas no Pix Automático. */
  readonly pixAutoMaxInstallments: Signal<number>;
}

export const EMPTY_CARD: CardModel = {
  holder_name: '',
  number: '',
  expiry: '',
  cvv: '',
  installments: 1,
};
export const EMPTY_BILLING: BillingModel = { postal_code: '', address_number: '', phone: '' };

const cardSchema = schema<CardModel>((card) => {
  required(card.number, { message: 'Informe o número do cartão.' });
  validate(card.number, ({ value }) =>
    check(
      value() === '' || isValidCardNumber(value()),
      'Número do cartão inválido. Confira os dígitos.',
    ),
  );
  requiredText(card.holder_name, () => 100, 'Informe o nome impresso no cartão.');
  required(card.expiry, { message: 'Informe a validade do cartão.' });
  validate(card.expiry, ({ value }) => expiryProblem(value()));
  required(card.cvv, { message: 'Informe o código de segurança do cartão.' });
  validate(card.cvv, ({ value, valueOf }) =>
    cvvProblem(value(), cvvLengths(cardBrand(valueOf(card.number)))),
  );
});

export function checkoutForm(
  model: WritableSignal<CheckoutModel>,
  rules: CheckoutRules,
): FieldTree<CheckoutModel> {
  return form(model, (path) => {
    // Campo escondido não é validado nem segura erro do servidor: um dado do cartão que ele não
    // aceitou não pode impedir o pagamento com Pix.
    hidden(path.nickname, { when: () => !rules.wantsMessage() });
    hidden(path.message, { when: () => !rules.wantsMessage() });
    hidden(path.first, { when: ({ valueOf }) => !isCardMethod(valueOf(path.method)) });
    hidden(path.billing, { when: ({ valueOf }) => !isCardMethod(valueOf(path.method)) });
    hidden(path.second, { when: ({ valueOf }) => valueOf(path.method) !== 'two_cards' });
    hidden(path.first_amount, { when: ({ valueOf }) => valueOf(path.method) !== 'two_cards' });
    hidden(path.pix_auto_installments, {
      when: ({ valueOf }) => valueOf(path.method) !== 'pix_automatic',
    });

    validate(path.method, ({ value }) => {
      if (value() !== 'pix_automatic') {
        return undefined;
      }
      const floor = rules.minInstallment();
      return check(
        canUsePixAutomatic(rules.total(), floor, rules.pixAutoMaxInstallments()),
        `Para parcelar com Pix Automático, o total precisa ser de pelo menos ${formatBrl(cents(floor * 2))}. Escolha outra forma de pagamento.`,
      );
    });

    // Sem apelido, o mural mostra "Anônimo": em branco vale.
    metadata(path.nickname, MAX_LENGTH, () => rules.nicknameMax());
    validate(path.nickname, ({ value }) => lengthProblem(value(), rules.nicknameMax()));
    requiredText(path.message, rules.messageMax, 'Escreva o seu recado ou escolha a opção Não.');
    metadata(path.message, MAX_LENGTH, () => rules.messageMax());

    requiredText(path.full_name, () => 100, 'Informe o nome completo do pagador.');
    required(path.cpf, { message: 'Informe o CPF do pagador.' });
    validate(path.cpf, ({ value }) =>
      check(value() === '' || isValidCpf(value()), 'CPF inválido. Confira os 11 dígitos.'),
    );
    required(path.email, { message: 'Informe o e-mail que vai receber o recibo.' });
    validate(path.email, ({ value }) =>
      check(
        value() === '' || EMAIL.test(value().trim()),
        'E-mail inválido. Use o formato nome@exemplo.com.',
      ),
    );
    required(path.accept_terms, {
      message: 'Para continuar, aceite os Termos de Uso e a Política de Privacidade.',
    });

    validate(path.first_amount, ({ value }) => {
      const problem = splitProblem(rules.total(), rules.minCharge(), value());
      return check(problem === null, problem ?? '');
    });
    apply(path.first, cardSchema);
    apply(path.second, cardSchema);
    validate(path.second.number, ({ value, valueOf }) =>
      check(
        !isValidCardNumber(value()) || digitsOf(value()) !== digitsOf(valueOf(path.first.number)),
        'Este é o mesmo número do primeiro cartão. Use dois cartões diferentes.',
      ),
    );

    const { billing } = path;
    required(billing.postal_code, { message: 'Informe o CEP do endereço da fatura.' });
    validate(billing.postal_code, ({ value }) =>
      check(value() === '' || digitsOf(value()).length === 8, 'CEP inválido. São 8 dígitos.'),
    );
    requiredText(billing.address_number, () => 10, 'Informe o número do endereço da fatura.');
    required(billing.phone, { message: 'Informe um telefone com DDD.' });
    validate(billing.phone, ({ value }) =>
      check(
        value() === '' || isValidPhone(value()),
        'Telefone inválido. Informe DDD e número, como (11) 99999-9999.',
      ),
    );

    validate(path, () => check(rules.totalProblem() === null, rules.totalProblem() ?? ''));
  });
}

interface Problem {
  readonly kind: string;
  readonly message: string;
}

function check(ok: boolean, message: string): Problem | undefined {
  return ok ? undefined : { kind: 'invalid', message };
}

/** Para o `required`, só espaços já é um valor. Aqui conta como vazio. */
function requiredText(path: SchemaPath<string>, max: () => number, message: string): void {
  required(path, { message });
  validate(
    path,
    ({ value }) =>
      check(value() === '' || value().trim() !== '', message) ?? lengthProblem(value(), max()),
  );
}

/** Conta caracteres como o backend (code points). */
function lengthProblem(value: string, max: number): Problem | undefined {
  return check(Array.from(value.trim()).length <= max, `Use no máximo ${max} caracteres.`);
}

function expiryProblem(value: string): Problem | undefined {
  if (value === '') {
    return undefined;
  }
  const expiry = parseExpiry(value);
  return (
    check(expiry !== null, 'Validade inválida. Informe mês e ano, como 05/30.') ??
    check(expiry !== null && !isExpired(expiry, new Date()), 'Este cartão está vencido.')
  );
}

function cvvProblem(value: string, lengths: readonly number[]): Problem | undefined {
  return check(
    value === '' || lengths.includes(value.length),
    `Código de segurança inválido. São ${lengths.join(' ou ')} dígitos.`,
  );
}

/** O valor e as parcelas que a tela mostra para um cartão. */
export type CardPlan = Pick<CardShareRequest, 'amount' | 'installments'>;
export interface PaymentPlans {
  readonly first: CardPlan;
  readonly second: CardPlan;
  readonly pixAuto: number;
}

/** Corpo fiscal do pedido, sem máscaras. Chame só com o formulário válido. */
export function toPaymentFields(
  model: CheckoutModel,
  plans: PaymentPlans,
): Pick<OrderRequest, 'payer' | 'payment'> {
  return {
    payer: {
      full_name: model.full_name.trim(),
      cpf: digitsOf(model.cpf),
      email: model.email.trim(),
    },
    payment: toPayment(model, plans),
  };
}

function toPayment(model: CheckoutModel, plans: PaymentPlans): PaymentRequest {
  const { method } = model;
  switch (method) {
    case 'pix':
    case 'boleto':
      return { method };
    case 'pix_automatic':
      return { method, installments: plans.pixAuto };
    case 'credit_card':
      return {
        method,
        installments: plans.first.installments,
        card: toCard(model.first),
        billing: toBilling(model.billing),
      };
    case 'two_cards':
      return {
        method,
        cards: [
          { ...plans.first, card: toCard(model.first) },
          { ...plans.second, card: toCard(model.second) },
        ],
        billing: toBilling(model.billing),
      };
  }
}

function toCard(card: CardModel): CardRequest {
  const expiry = parseExpiry(card.expiry);
  return {
    holder_name: card.holder_name.trim(),
    number: digitsOf(card.number),
    expiry_month: expiry?.month ?? '',
    expiry_year: expiry?.year ?? '',
    cvv: card.cvv,
  };
}

function toBilling(billing: BillingModel): BillingRequest {
  return {
    postal_code: digitsOf(billing.postal_code),
    address_number: billing.address_number.trim(),
    phone: digitsOf(billing.phone),
  };
}

export interface ServerProblem extends Problem {
  readonly fieldTree: FieldTree<unknown>;
}

/** Liga `errors[].field` do contrato ao campo da tela. O que não tem campo fica de fora. */
export function mapServerErrors(
  fields: FieldTree<CheckoutModel>,
  errors: readonly FieldError[],
): readonly ServerProblem[] {
  const targets: Readonly<Record<string, FieldTree<unknown>>> = {
    nickname: fields.nickname,
    message: fields.message,
    'payer.full_name': fields.full_name,
    'payer.cpf': fields.cpf,
    'payer.email': fields.email,
    'payment.method': fields.method,
    ...(fields.method().value() === 'pix_automatic'
      ? { 'payment.installments': fields.pix_auto_installments }
      : {}),
    ...cardTargets('payment.card', fields.first),
    // A única regra da lista inteira é a dos cartões diferentes.
    'payment.cards': fields.second.number,
    ...cardTargets('payment.cards.0.card', fields.first),
    ...cardTargets('payment.cards.1.card', fields.second),
    'payment.cards.0.installments': fields.first.installments,
    'payment.cards.1.installments': fields.second.installments,
    'payment.cards.0.amount': fields.first_amount,
    // O valor do segundo é o restante: quem o corrige é o campo do primeiro.
    'payment.cards.1.amount': fields.first_amount,
    'payment.billing.postal_code': fields.billing.postal_code,
    'payment.billing.address_number': fields.billing.address_number,
    'payment.billing.phone': fields.billing.phone,
  };
  return errors.flatMap(({ field, message }) => {
    const fieldTree = targets[field];
    return fieldTree ? [{ kind: 'server', message, fieldTree }] : [];
  });
}

const CARD_FIELDS = ['holder_name', 'number', 'expiry', 'cvv', 'installments'] as const;

export function hasField(card: FieldTree<CardModel>, field: unknown): boolean {
  return CARD_FIELDS.some((name) => card[name] === field);
}

function cardTargets(
  prefix: string,
  card: FieldTree<CardModel>,
): Readonly<Record<string, FieldTree<unknown>>> {
  return {
    [prefix]: card.expiry,
    [`${prefix}.holder_name`]: card.holder_name,
    [`${prefix}.number`]: card.number,
    [`${prefix}.expiry_month`]: card.expiry,
    [`${prefix}.expiry_year`]: card.expiry,
    [`${prefix}.cvv`]: card.cvv,
  };
}
