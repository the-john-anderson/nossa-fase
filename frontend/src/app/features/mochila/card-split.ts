import {
  cents,
  type Cents,
  formatBrl,
  formatBrlNumber,
  parseBrlInput,
  ZERO,
} from '../../core/money/money';
import { digitsOf } from './br-documents';

const MAX_DIGITS = 9;

/** Preenche a partir dos centavos, como nos aplicativos de banco: `20000` vira `200,00`. */
export function maskAmount(text: string): string {
  const amount = Number(digitsOf(text).replace(/^0+/, '').slice(0, MAX_DIGITS));
  return amount === 0 ? '' : formatBrlNumber(cents(amount));
}

/** Metade do total em centavos inteiros. No total ímpar, o centavo que sobra vai no segundo cartão. */
export function evenShare(total: Cents): Cents {
  return cents((total - (total % 2)) / 2);
}

/** O que cabe a cada cartão. Um valor em branco ou acima do total deixa de fora o que não existe. */
export function splitTotal(total: Cents, firstAmount: string): readonly [Cents, Cents] {
  const first = cents(Math.min(parseBrlInput(firstAmount) ?? ZERO, total));
  return [first, cents(total - first)];
}

export function canSplit(total: Cents, minCharge: Cents): boolean {
  return total >= minCharge * 2;
}

/** Por que o valor digitado para o primeiro cartão não serve, ou `null`. */
export function splitProblem(total: Cents, minCharge: Cents, firstAmount: string): string | null {
  if (!canSplit(total, minCharge)) {
    return `Para dividir entre dois cartões, o total precisa ser de pelo menos ${formatBrl(cents(minCharge * 2))}. Escolha outra forma de pagamento.`;
  }
  const first = parseBrlInput(firstAmount);
  if (first === null) {
    return 'Informe o valor do primeiro cartão.';
  }
  const most = cents(total - minCharge);
  return first < minCharge || first > most
    ? `Cada cartão precisa pagar pelo menos ${formatBrl(minCharge)}. Informe de ${formatBrl(minCharge)} a ${formatBrl(most)}.`
    : null;
}
