import { cents, type Cents, formatBrl } from '../../core/money/money';
import { type InstallmentOption } from './installments';

const SAO_PAULO_MONTH = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/Sao_Paulo',
  year: 'numeric',
  month: '2-digit',
});

export interface PixAutomaticAmounts {
  readonly first: Cents;
  readonly rest: Cents;
}

export interface PixAutomaticOption extends InstallmentOption {
  readonly first: Cents;
  readonly rest: Cents;
}

/**
 * Divide o total em centavos inteiros para o Pix Automático, espelhando o backend:
 * a 1ª parcela recebe os centavos de resto, e as demais têm valor igual.
 */
export function pixAutomaticAmounts(total: Cents, count: number): PixAutomaticAmounts {
  if (!Number.isInteger(count) || count < 2) {
    throw new RangeError('Número de parcelas inválido para Pix Automático.');
  }
  const remainder = total % count;
  const restValue = (total - remainder) / count;
  const firstValue = total - restValue * (count - 1);
  return { first: cents(firstValue), rest: cents(restValue) };
}

export function canUsePixAutomatic(
  total: Cents,
  minInstallment: Cents,
  maxInstallments: number,
): boolean {
  if (maxInstallments < 2) {
    return false;
  }
  return minInstallment === 0 || total >= minInstallment * 2;
}

/**
 * Opções de parcelamento mensal no Pix Automático, sempre de 2x até o menor entre
 * `maxInstallments` e `floor(total / minInstallment)`. Lista vazia quando não cabe nem 2x.
 */
export function pixAutomaticOptions(
  total: Cents,
  minInstallment: Cents,
  maxInstallments: number,
): readonly PixAutomaticOption[] {
  const byFloor = minInstallment > 0 ? Math.floor(total / minInstallment) : maxInstallments;
  const most = Math.min(maxInstallments, byFloor);
  if (most < 2) {
    return [];
  }
  return Array.from({ length: most - 1 }, (_, index) => {
    const count = index + 2;
    const { first, rest } = pixAutomaticAmounts(total, count);
    const uneven = first !== rest;
    const label = uneven
      ? `${count}x — 1ª de ${formatBrl(first)} + ${count - 1}x de ${formatBrl(rest)}`
      : `${count}x de ${formatBrl(rest)} (sem juros)`;
    return { count, first, rest, label, uneven };
  });
}

/** Mês/ano previsto da última parcela (`MM/AAAA`), calculado em horário de Brasília. */
export function pixAutomaticEndMonth(count: number, now: Date = new Date()): string {
  if (!Number.isInteger(count) || count < 2) {
    throw new RangeError('Número de parcelas inválido para Pix Automático.');
  }
  const [yearText = '2026', monthText = '01'] = SAO_PAULO_MONTH.format(now).split('-');
  const totalMonths = Number(yearText) * 12 + (Number(monthText) - 1) + (count - 1);
  const endYear = Math.floor(totalMonths / 12);
  const endMonth = (totalMonths % 12) + 1;
  return `${String(endMonth).padStart(2, '0')}/${endYear}`;
}
