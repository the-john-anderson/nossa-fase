import { type InstallmentStatus, type PixAutoAuthStatus, type PixAutomaticView } from './models';

/** Situação da autorização do Pix Automático em português simples para convidado e admin. */
export function pixAutoStatusLabel(status: PixAutoAuthStatus, completed = false): string {
  switch (status) {
    case 'active':
      return completed ? 'Débito automático encerrado' : 'Débito automático ativo';
    case 'created':
      return 'Aguardando ativação pelo banco';
    case 'expired':
      return 'Débito automático encerrado';
    case 'cancelled':
      return 'Débito automático cancelado';
    case 'refused':
      return 'Autorização não ativada pelo banco';
  }
}

export function pixAutoPlanStatusLabel(
  plan: Pick<PixAutomaticView, 'status' | 'installments_paid'>,
  totalInstallments: number,
): string {
  return pixAutoStatusLabel(plan.status, plan.installments_paid >= totalInstallments);
}

export function installmentStatusLabel(status: InstallmentStatus): string {
  switch (status) {
    case 'paid':
      return 'Paga';
    case 'scheduled':
      return 'Agendada';
    case 'created':
      return 'Em cobrança';
    case 'refused':
      return 'Recusada';
    case 'cancelled':
      return 'Cancelada';
    case 'refunded':
      return 'Estornada';
  }
}

/** Vencimento da última parcela. O `finish_date` do plano passa dele: é o fim da autorização. */
export function lastDueDate({ installments }: Pick<PixAutomaticView, 'installments'>): string {
  return installments.at(-1)?.due_date ?? '';
}
