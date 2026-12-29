import { cardShareText } from '../../core/api/card-share';
import { type AdminOrder } from '../../core/api/models';
import { installmentStatusLabel } from '../../core/api/pix-automatic-labels';
import { formatCalendarDate } from '../../core/dates/dates';
import { cents, formatBrl } from '../../core/money/money';

export function paymentLabel({ method, installments }: AdminOrder): string {
  switch (method) {
    case 'pix':
      return 'Pix';
    case 'boleto':
      return 'Boleto';
    case 'credit_card':
      return installments > 1 ? `Cartão em ${installments}x` : 'Cartão à vista';
    case 'two_cards':
      return 'Dois cartões';
    case 'pix_automatic':
      return `Pix Automático em ${installments}x`;
  }
}

/** Quanto foi em cada cartão: "R$ 200,00 à vista + R$ 170,00 em 3x". Vazio nas outras formas. */
export function cardSplit({ cards }: AdminOrder): string {
  return cards.map(cardShareText).join(' + ');
}

/** Parcelas do Pix Automático já devolvidas: "1 estornada (R$ 123,34)". Vazio se não houver. */
export function returnedInstallments({ pix_automatic }: AdminOrder): string {
  const returned = pix_automatic?.installments.filter(({ status }) => status === 'refunded') ?? [];
  if (returned.length === 0) {
    return '';
  }
  const sum = cents(returned.reduce((total, { amount }) => total + amount, 0));
  return `${returned.length} ${returned.length === 1 ? 'estornada' : 'estornadas'} (${formatBrl(sum)})`;
}

/**
 * Parcelas que não serão pagas, para o casal achar a do aviso por e-mail. Com a autorização
 * encerrada, as canceladas são o esperado e ficam de fora.
 */
export function installmentIssues({ pix_automatic, installments }: AdminOrder): readonly string[] {
  return (pix_automatic?.installments ?? [])
    .filter(
      ({ status }) =>
        status === 'refused' || (status === 'cancelled' && pix_automatic?.status === 'active'),
    )
    .map(
      ({ number, due_date, status }) =>
        `Parcela ${number}/${installments}, de ${formatCalendarDate(due_date)}: ${installmentStatusLabel(status).toLowerCase()}`,
    );
}
