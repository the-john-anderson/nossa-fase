import { type WritableSignal } from '@angular/core';
import {
  type FieldTree,
  form,
  MAX_LENGTH,
  metadata,
  required,
  validate,
} from '@angular/forms/signals';

import { type FieldError } from '../../core/api/api-error';
import { type RefundReason } from '../../core/api/models';
import { EMAIL } from '../mochila/email';

export const COMMENT_MAX = 500;
const ORDER_CODE = /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i;

/** Só vive no componente: nunca vai para store, storage ou log. */
export interface RefundModel {
  readonly order_id: string;
  readonly email: string;
  readonly reason: RefundReason | '';
  readonly comment: string;
}

export interface ServerProblem {
  readonly kind: string;
  readonly message: string;
  readonly fieldTree: FieldTree<unknown>;
}

export function isOrderCode(text: string): boolean {
  return ORDER_CODE.test(text);
}

export function refundForm(model: WritableSignal<RefundModel>): FieldTree<RefundModel> {
  return form(model, (path) => {
    required(path.order_id, { message: 'Informe o código do pedido, que está no recibo.' });
    validate(path.order_id, ({ value }) =>
      check(
        value() === '' || isOrderCode(value().trim()),
        'Código inválido. Copie do recibo o código inteiro, com os traços.',
      ),
    );
    required(path.email, { message: 'Informe o e-mail usado no pagamento.' });
    validate(path.email, ({ value }) =>
      check(
        value() === '' || EMAIL.test(value().trim()),
        'E-mail inválido. Use o formato nome@exemplo.com.',
      ),
    );
    required(path.reason, { message: 'Escolha o motivo da devolução.' });
    metadata(path.comment, MAX_LENGTH, () => COMMENT_MAX);
    // Conta caracteres como o backend (code points).
    validate(path.comment, ({ value }) =>
      check(
        Array.from(value().trim()).length <= COMMENT_MAX,
        `Use no máximo ${COMMENT_MAX} caracteres.`,
      ),
    );
  });
}

function check(ok: boolean, message: string): { kind: string; message: string } | undefined {
  return ok ? undefined : { kind: 'invalid', message };
}

/** Liga `errors[].field` do contrato ao campo da tela. O que não tem campo fica de fora. */
export function mapServerErrors(
  fields: FieldTree<RefundModel>,
  errors: readonly FieldError[],
): readonly ServerProblem[] {
  const targets: Readonly<Record<string, FieldTree<unknown>>> = {
    order_id: fields.order_id,
    email: fields.email,
    reason: fields.reason,
    comment: fields.comment,
  };
  return errors.flatMap(({ field, message }) => {
    const fieldTree = targets[field];
    return fieldTree ? [{ kind: 'server', message, fieldTree }] : [];
  });
}
