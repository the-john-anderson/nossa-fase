import { type ApiError, type ApiErrorKind } from '../../core/api/api-error';
import { isCardMethod, type PaymentMethod } from '../../core/api/models';
import { type PaymentAttempt } from '../../core/state/payment-attempt.store';

export interface PaymentFailure {
  readonly title: string;
  readonly messages: readonly string[];
  readonly offerPix: boolean;
  readonly offerReload: boolean;
  /** 409: a tentativa que o convidado pode abandonar, sabendo que ela talvez tenha sido cobrada. */
  readonly conflict: PaymentAttempt | null;
}

/**
 * O servidor devolve estes antes de reservar a chave: este envio não cobrou nada. `rate-limited`
 * fica de fora porque também sai depois da reserva: nele, e no 503, só vale `not_charged`.
 */
export const REFUSED_BEFORE_CHARGE: ReadonlyMap<ApiErrorKind, string> = new Map<
  ApiErrorKind,
  string
>([
  ['validation', 'Alguns dados não foram aceitos. Revise o preenchimento e tente novamente.'],
  [
    'unknown-item',
    'Um dos presentes não está mais disponível. Recarregue a página para atualizar a Mochila.',
  ],
  [
    'message-rejected',
    'O recado para o mural não foi aceito. Revise o texto, acima do pagamento, ou escolha a opção Não.',
  ],
  [
    'immortal-needs-message',
    'Falta escrever o recado para o mural, acima do pagamento. Se preferir, escolha a opção Não.',
  ],
  [
    'privacy-outdated',
    'Os documentos mudaram depois que você abriu esta página. Recarregue para ler e aceitar a versão atual. Os presentes continuam na Mochila, mas o recado e os dados de pagamento precisam ser preenchidos novamente.',
  ],
  [
    'total-changed',
    'O valor deste pedido mudou depois que você abriu esta página. Recarregue para conferir o novo total. Os presentes continuam na Mochila, mas o recado e os dados de pagamento precisam ser preenchidos novamente.',
  ],
  ['below-floor', 'O valor total está abaixo do mínimo aceito para pagamento.'],
  ['above-limit', 'O valor total está acima do máximo aceito por pedido.'],
  [
    'installments-invalid',
    'O número de parcelas escolhido não está disponível para este pagamento. Selecione um número menor e tente novamente.',
  ],
  [
    'idempotency-key-missing',
    'O pedido foi enviado de forma incompleta. Recarregue a página e tente novamente.',
  ],
  ['payload-too-large', 'O pedido passou do tamanho aceito. Reduza a lista de presentes.'],
]);

/** A página foi aberta antes de uma mudança no servidor: só recarregando ela volta a valer. */
const STALE_PAGE: ReadonlyMap<ApiErrorKind, string> = new Map<ApiErrorKind, string>([
  ['privacy-outdated', 'Os Termos de Uso e a Política de Privacidade foram atualizados'],
  ['total-changed', 'O valor do pedido foi atualizado'],
]);

/** O que o texto diz do que está na tela que cobra: na Mochila são presentes; no quadro, um valor. */
export interface FailureWording {
  /** Onde ficou o que o convidado já tinha escolhido. */
  readonly notCharged: string;
  /** O que precisa ser igual para o servidor reconhecer a tentativa anterior. */
  readonly resume: string;
  /** Recusas com texto próprio. As outras usam o de `REFUSED_BEFORE_CHARGE`. */
  readonly refusals: ReadonlyMap<ApiErrorKind, string>;
}

const BAG_WORDING: FailureWording = {
  notCharged: 'Nada foi cobrado, e os presentes continuam na sua Mochila.',
  resume:
    'Para retomar o pedido anterior sem nova cobrança, informe os mesmos dados, presentes e forma de pagamento.',
  refusals: new Map(),
};

const UNKNOWN_CHARGE = 'Não foi possível confirmar se este envio foi cobrado.';
const SAFE_RETRY =
  'Você pode enviar de novo sem alterar os dados: se o pedido já tiver sido registrado, ele será reconhecido, e o sistema não cobra duas vezes.';
const OR_PIX = ', ou pague com Pix';
const PLAIN = { offerPix: false, offerReload: false, conflict: null };

export const ORDER_PAGE_FAILED: PaymentFailure = {
  ...PLAIN,
  title: 'Seu pedido já foi registrado',
  messages: [
    'A página de acompanhamento não pôde ser carregada. Não pague novamente: confira sua conexão e selecione "Voltar ao pedido", no topo desta página.',
  ],
};

const CODE_NAMES: Readonly<Record<'pix' | 'boleto' | 'pix_automatic', string>> = {
  pix: 'o Pix',
  boleto: 'o boleto',
  pix_automatic: 'o Pix Automático',
};

/**
 * O que dizer quando o envio não deu certo. O texto é daqui, pelo tipo do erro: o `detail` do
 * servidor serve o site inteiro e pode ter o humor da lojinha, que não entra no pagamento. A exceção
 * é a recusa de um de dois cartões: só o servidor sabe qual foi, e esse texto é escrito para cá.
 */
export function toFailure(
  error: ApiError,
  attempt: PaymentAttempt,
  method: PaymentMethod,
  wording = BAG_WORDING,
): PaymentFailure {
  const isCard = isCardMethod(method);
  if (error.kind === 'payment-declined') {
    return declined(error, method, wording);
  }
  if (error.kind === 'idempotency-conflict') {
    return {
      ...PLAIN,
      title: 'Uma tentativa anterior pode ter sido cobrada',
      messages: [
        'Ela tinha outros dados, e este navegador não recebeu a confirmação. Por segurança, nada novo foi cobrado agora.',
        'Confira o aplicativo do seu banco e o seu e-mail antes de pagar novamente.',
        wording.resume,
      ],
      conflict: attempt,
    };
  }
  if (error.kind === 'rate-limited') {
    const wait = `Aguarde ${waitText(error.retryAfterSeconds)}`;
    return {
      ...PLAIN,
      title: 'Muitas tentativas em pouco tempo',
      messages: error.notCharged
        ? [wording.notCharged, `${wait} e tente novamente${isCard ? OR_PIX : ''}.`]
        : [UNKNOWN_CHARGE, `${wait} antes de tentar novamente.`, SAFE_RETRY],
      offerPix: isCard && error.notCharged,
    };
  }
  // Antes do `not_charged` genérico: a recusa por documento antigo também vem com ele.
  const refusal = wording.refusals.get(error.kind) ?? REFUSED_BEFORE_CHARGE.get(error.kind);
  if (refusal !== undefined) {
    return {
      ...PLAIN,
      title: STALE_PAGE.get(error.kind) ?? 'Não foi possível concluir o pedido',
      messages: [refusal, 'Este envio não foi cobrado.'],
      offerReload: STALE_PAGE.has(error.kind) || error.kind === 'unknown-item',
    };
  }
  if (error.notCharged) {
    return {
      ...PLAIN,
      title: 'O pagamento não foi concluído',
      messages: [
        wording.notCharged,
        `O processamento está temporariamente indisponível. Tente novamente em alguns minutos${method === 'pix' ? '' : OR_PIX}.`,
      ],
      offerPix: method !== 'pix',
    };
  }
  return {
    ...PLAIN,
    title: 'Não recebemos a confirmação do envio',
    messages: [
      UNKNOWN_CHARGE,
      'Confira sua conexão com a internet e permaneça nesta página.',
      SAFE_RETRY,
    ],
  };
}

function declined(
  error: ApiError,
  method: PaymentMethod,
  { notCharged }: FailureWording,
): PaymentFailure {
  switch (method) {
    case 'pix':
    case 'boleto':
    case 'pix_automatic':
      return {
        ...PLAIN,
        title: `Não foi possível gerar ${CODE_NAMES[method]}`,
        messages: [
          notCharged,
          method === 'pix_automatic'
            ? 'Confira o nome completo, o CPF e o e-mail do pagador e tente novamente, ou pague com Pix.'
            : 'Confira o nome completo, o CPF e o e-mail do pagador e tente novamente.',
        ],
        offerPix: method === 'pix_automatic',
      };
    case 'credit_card':
      return {
        ...PLAIN,
        title: 'Pagamento não autorizado',
        messages: [
          notCharged,
          'Confira os dados do cartão e do pagador, use outro cartão ou pague com Pix. Por segurança, os dados do cartão foram apagados desta página.',
        ],
        offerPix: true,
      };
    case 'two_cards':
      return {
        ...PLAIN,
        title: 'Pagamento não autorizado',
        messages: [
          error.message,
          notCharged,
          'Por segurança, os dados dos dois cartões foram apagados desta página.',
        ],
        offerPix: true,
      };
  }
}

function waitText(seconds: number | null): string {
  if (seconds === null) {
    return 'alguns instantes';
  }
  if (seconds < 60) {
    return seconds === 1 ? '1 segundo' : `${seconds} segundos`;
  }
  const minutes = Math.ceil(seconds / 60);
  return minutes === 1 ? '1 minuto' : `${minutes} minutos`;
}
