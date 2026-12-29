import { type RefundReason } from '../../core/api/models';

/** Na ordem dos Termos de Uso, com os dois casos que eles avaliam um a um no fim. */
export const REFUND_REASONS: readonly { readonly id: RefundReason; readonly label: string }[] = [
  { id: 'duplicate', label: 'Paguei em duplicidade' },
  { id: 'wrong_amount', label: 'Digitei o valor errado' },
  { id: 'site_failure', label: 'Houve falha do site ou do pagamento' },
  { id: 'unrecognized', label: 'Não reconheço a cobrança' },
  { id: 'changed_mind', label: 'Desisti do presente' },
  { id: 'other', label: 'Outro motivo' },
];
