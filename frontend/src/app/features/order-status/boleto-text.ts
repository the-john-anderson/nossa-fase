const TODAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Sao_Paulo' });

/** O banco pode aceitar o boleto vencido por alguns dias, e pago ele vale: o risco é pagar dois. */
export const OVERDUE_ADVICE =
  'Se você já pagou, não pague de novo: a confirmação chega em até 3 dias úteis, por e-mail. Se não pagou, o banco ainda pode aceitar este boleto por alguns dias e, se ele for pago, o presente vale. Se fizer um novo pedido, não pague este boleto.';

/** Nos grupos em que os bancos a imprimem, para conferir no olho. */
export function groupDigitableLine(line: string): string {
  return line.replace(
    /^(\d{5})(\d{5})(\d{5})(\d{6})(\d{5})(\d{6})(\d)(\d{14})$/,
    '$1.$2 $3.$4 $5.$6 $7 $8',
  );
}

/** "2027-01-04" vira "04/01/2027". É um dia, não um instante: `Date` o mudaria com o fuso. */
export function formatDueDate(dueDate: string): string {
  return dueDate.split('-').reverse().join('/');
}

/** O dia do vencimento, no horário de Brasília, ainda vale inteiro. */
export function isOverdue(dueDate: string, now: number): boolean {
  return TODAY.format(now) > dueDate;
}
