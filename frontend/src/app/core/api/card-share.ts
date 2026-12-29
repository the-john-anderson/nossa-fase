import { formatBrl } from '../money/money';
import { type OrderView } from './models';

export type CardShare = OrderView['cards'][number];

/** "R$ 200,00 em 3x" ou "R$ 200,00 à vista": a parte de um dos dois cartões. */
export function cardShareText({ amount, installments }: CardShare): string {
  return `${formatBrl(amount)} ${installments > 1 ? `em ${installments}x` : 'à vista'}`;
}
