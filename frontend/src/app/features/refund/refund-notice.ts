import { type PaymentMethod, type RefundView } from '../../core/api/models';
import { answerDeadline } from '../../core/dates/dates';

export interface RefundNotice {
  readonly title: string;
  readonly text: string;
}

/** O boleto não tem conta de origem. Não se diz quem manda o link: pode ser o casal. */
export const BOLETO_REFUND =
  'Se o valor for devolvido, você informa a conta em que quer receber em uma página do Asaas, que também pode pedir um documento.';

/** No Pix Automático, o convidado também pode interromper as parcelas futuras direto no banco. */
export const PIX_AUTO_REFUND =
  'Você também pode cancelar os próximos débitos automáticos diretamente no aplicativo do seu banco.';

/** Para onde o dinheiro voltou. No boleto, para a conta que o convidado informou ao Asaas. */
export function refundedText(method: PaymentMethod): string {
  switch (method) {
    case 'pix':
      return 'O valor foi devolvido pelo mesmo meio de pagamento.';
    case 'pix_automatic':
      return 'O valor pago por Pix Automático voltou para a conta que fez o pagamento.';
    case 'boleto':
      return 'O valor foi devolvido para a conta que você informou.';
    case 'credit_card':
      return 'O valor foi devolvido pelo mesmo meio de pagamento. No cartão, ele aparece na fatura no prazo da operadora.';
    case 'two_cards':
      return 'O valor de cada cartão foi devolvido no próprio cartão e aparece na fatura no prazo da operadora.';
  }
}

/** Situação da devolução para o convidado: a mesma na confirmação do pedido e na tela do pedido pago. */
export function refundNotice(
  { state, requested_at }: RefundView,
  method: PaymentMethod,
): RefundNotice {
  switch (state) {
    case 'awaiting_couple':
      return {
        title: 'Pedido de devolução recebido',
        text: [
          `John e Laila respondem por e-mail até ${answerDeadline(requested_at)}.`,
          method === 'boleto' ? BOLETO_REFUND : '',
          method === 'pix_automatic' ? PIX_AUTO_REFUND : '',
        ]
          .filter(Boolean)
          .join(' '),
      };
    case 'in_progress':
      return {
        title: 'Estorno em andamento',
        text: `O estorno ${method === 'two_cards' ? 'nos dois cartões' : 'no cartão'} é automático. Assim que ele for confirmado, você recebe um e-mail. O crédito aparece na fatura no prazo da operadora.`,
      };
    case 'closed':
      return {
        title: 'Pedido de devolução encerrado',
        text: 'John e Laila encerraram este pedido sem devolver o valor. Se você discorda ou não recebeu a resposta, escreva para o canal de atendimento.',
      };
    case 'done':
      return {
        title: 'Valor devolvido',
        text: refundedText(method),
      };
  }
}
