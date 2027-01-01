import { ApiError, type ApiErrorKind } from '../../core/api/api-error';
import { PAYMENT_METHODS, type PaymentMethod } from '../../core/api/models';
import { type PaymentAttempt } from '../../core/state/payment-attempt.store';
import {
  type FailureWording,
  ORDER_PAGE_FAILED,
  type PaymentFailure,
  REFUSED_BEFORE_CHARGE,
  toFailure,
} from './payment-failure';

type Details = ConstructorParameters<typeof ApiError>[2];

const ATTEMPT: PaymentAttempt = {
  key: '11111111-2222-4333-8444-555555555555',
  fresh: true,
  fingerprint: 'resumo',
};
const FROM_SERVER = 'Texto do servidor.';
const PLAIN = { offerPix: false, offerReload: false, conflict: null };

const NOT_CHARGED = 'Nada foi cobrado, e os presentes continuam na sua Mochila.';
const UNKNOWN_CHARGE = 'Não foi possível confirmar se este envio foi cobrado.';
const SAFE_RETRY =
  'Você pode enviar de novo sem alterar os dados: se o pedido já tiver sido registrado, ele será reconhecido, e o sistema não cobra duas vezes.';
const NOT_COMPLETED = 'Não foi possível concluir o pedido';

/** O que a lojinha diz de cada recusa. Mudou um texto aqui? Ele muda para os convidados dela. */
const SHOP_REFUSALS: readonly (readonly [ApiErrorKind, string, string, boolean])[] = [
  [
    'validation',
    NOT_COMPLETED,
    'Alguns dados não foram aceitos. Revise o preenchimento e tente novamente.',
    false,
  ],
  [
    'unknown-item',
    NOT_COMPLETED,
    'Um dos presentes não está mais disponível. Recarregue a página para atualizar a Mochila.',
    true,
  ],
  [
    'message-rejected',
    NOT_COMPLETED,
    'O recado para o mural não foi aceito. Revise o texto, acima do pagamento, ou escolha a opção Não.',
    false,
  ],
  [
    'immortal-needs-message',
    NOT_COMPLETED,
    'Falta escrever o recado para o mural, acima do pagamento. Se preferir, escolha a opção Não.',
    false,
  ],
  [
    'privacy-outdated',
    'Os Termos de Uso e a Política de Privacidade foram atualizados',
    'Os documentos mudaram depois que você abriu esta página. Recarregue para ler e aceitar a versão atual. Os presentes continuam na Mochila, mas o recado e os dados de pagamento precisam ser preenchidos novamente.',
    true,
  ],
  [
    'total-changed',
    'O valor do pedido foi atualizado',
    'O valor deste pedido mudou depois que você abriu esta página. Recarregue para conferir o novo total. Os presentes continuam na Mochila, mas o recado e os dados de pagamento precisam ser preenchidos novamente.',
    true,
  ],
  [
    'below-floor',
    NOT_COMPLETED,
    'O valor total está abaixo do mínimo aceito para pagamento.',
    false,
  ],
  ['above-limit', NOT_COMPLETED, 'O valor total está acima do máximo aceito por pedido.', false],
  [
    'installments-invalid',
    NOT_COMPLETED,
    'O número de parcelas escolhido não está disponível para este pagamento. Selecione um número menor e tente novamente.',
    false,
  ],
  [
    'idempotency-key-missing',
    NOT_COMPLETED,
    'O pedido foi enviado de forma incompleta. Recarregue a página e tente novamente.',
    false,
  ],
  [
    'payload-too-large',
    NOT_COMPLETED,
    'O pedido passou do tamanho aceito. Reduza a lista de presentes.',
    false,
  ],
];

function failure(
  kind: ApiErrorKind,
  method: PaymentMethod = 'pix',
  details: Details = {},
  wording?: FailureWording,
): PaymentFailure {
  return toFailure(new ApiError(kind, FROM_SERVER, details), ATTEMPT, method, wording);
}

describe('textos de falha do pagamento', () => {
  describe('na lojinha, continuam os mesmos', () => {
    it.each(SHOP_REFUSALS)('recusa antes de cobrar: %s', (kind, title, reason, offerReload) => {
      expect(failure(kind)).toEqual({
        ...PLAIN,
        title,
        messages: [reason, 'Este envio não foi cobrado.'],
        offerReload,
      });
    });

    it('toda recusa antes de cobrar tem o texto conferido acima', () => {
      expect(Array.from(REFUSED_BEFORE_CHARGE.keys())).toEqual(SHOP_REFUSALS.map(([kind]) => kind));
    });

    const PAYER = 'Confira o nome completo, o CPF e o e-mail do pagador e tente novamente';
    const declined: readonly (readonly [PaymentMethod, string, readonly string[], boolean])[] = [
      ['pix', 'Não foi possível gerar o Pix', [NOT_CHARGED, `${PAYER}.`], false],
      ['boleto', 'Não foi possível gerar o boleto', [NOT_CHARGED, `${PAYER}.`], false],
      [
        'pix_automatic',
        'Não foi possível gerar o Pix Automático',
        [NOT_CHARGED, `${PAYER}, ou pague com Pix.`],
        true,
      ],
      [
        'credit_card',
        'Pagamento não autorizado',
        [
          NOT_CHARGED,
          'Confira os dados do cartão e do pagador, use outro cartão ou pague com Pix. Por segurança, os dados do cartão foram apagados desta página.',
        ],
        true,
      ],
      [
        'two_cards',
        'Pagamento não autorizado',
        [
          FROM_SERVER,
          NOT_CHARGED,
          'Por segurança, os dados dos dois cartões foram apagados desta página.',
        ],
        true,
      ],
    ];
    it.each(declined)('recusado no %s', (method, title, messages, offerPix) => {
      expect(failure('payment-declined', method)).toEqual({ ...PLAIN, title, messages, offerPix });
    });

    it('conflito com uma tentativa anterior: devolve a tentativa que pode ser abandonada', () => {
      expect(failure('idempotency-conflict')).toEqual({
        ...PLAIN,
        title: 'Uma tentativa anterior pode ter sido cobrada',
        messages: [
          'Ela tinha outros dados, e este navegador não recebeu a confirmação. Por segurança, nada novo foi cobrado agora.',
          'Confira o aplicativo do seu banco e o seu e-mail antes de pagar novamente.',
          'Para retomar o pedido anterior sem nova cobrança, informe os mesmos dados, presentes e forma de pagamento.',
        ],
        conflict: ATTEMPT,
      });
    });

    it.each([
      [null, 'alguns instantes'],
      [1, '1 segundo'],
      [59, '59 segundos'],
      [60, '1 minuto'],
      [61, '2 minutos'],
      [3600, '60 minutos'],
    ])('muitas tentativas, com espera de %s: "%s"', (retryAfterSeconds, wait) => {
      const title = 'Muitas tentativas em pouco tempo';
      expect(failure('rate-limited', 'pix', { retryAfterSeconds })).toEqual({
        ...PLAIN,
        title,
        messages: [UNKNOWN_CHARGE, `Aguarde ${wait} antes de tentar novamente.`, SAFE_RETRY],
      });
      const notCharged = { retryAfterSeconds, notCharged: true };
      expect(failure('rate-limited', 'boleto', notCharged)).toEqual({
        ...PLAIN,
        title,
        messages: [NOT_CHARGED, `Aguarde ${wait} e tente novamente.`],
      });
      expect(failure('rate-limited', 'credit_card', notCharged)).toEqual({
        ...PLAIN,
        title,
        messages: [NOT_CHARGED, `Aguarde ${wait} e tente novamente, ou pague com Pix.`],
        offerPix: true,
      });
    });

    it.each(PAYMENT_METHODS)('indisponível sem cobrar, no %s', (method) => {
      const offerPix = method !== 'pix';
      expect(failure('payment-unavailable', method, { notCharged: true })).toEqual({
        ...PLAIN,
        title: 'O pagamento não foi concluído',
        messages: [
          NOT_CHARGED,
          `O processamento está temporariamente indisponível. Tente novamente em alguns minutos${offerPix ? ', ou pague com Pix' : ''}.`,
        ],
        offerPix,
      });
    });

    it.each(['network', 'contract', 'unknown', 'internal', 'payment-unavailable'] as const)(
      '%s sem garantia do servidor: não promete que nada foi cobrado nem oferece trocar',
      (kind) => {
        expect(failure(kind, 'credit_card')).toEqual({
          ...PLAIN,
          title: 'Não recebemos a confirmação do envio',
          messages: [
            UNKNOWN_CHARGE,
            'Confira sua conexão com a internet e permaneça nesta página.',
            SAFE_RETRY,
          ],
        });
      },
    );

    it('pedido aceito, mas a tela dele não abre: diz para não pagar de novo', () => {
      expect(ORDER_PAGE_FAILED).toEqual({
        ...PLAIN,
        title: 'Seu pedido já foi registrado',
        messages: [
          'A página de acompanhamento não pôde ser carregada. Não pague novamente: confira sua conexão e selecione "Voltar ao pedido", no topo desta página.',
        ],
      });
    });
  });

  describe('com os textos de outra tela', () => {
    const OWN: FailureWording = {
      notCharged: 'Nada foi cobrado, diz a outra tela.',
      resume: 'Para retomar, diz a outra tela.',
      refusals: new Map([
        ['privacy-outdated', 'Documentos novos, diz a outra tela.'],
        ['below-floor', 'Valor baixo, diz a outra tela.'],
      ]),
    };

    it.each(PAYMENT_METHODS)('no %s, é ela que diz onde ficou o que não foi cobrado', (method) => {
      for (const [kind, notCharged] of [
        ['payment-declined', false],
        ['rate-limited', true],
        ['payment-unavailable', true],
      ] as const) {
        const shop = failure(kind, method, { notCharged });
        expect(failure(kind, method, { notCharged }, OWN)).toEqual({
          ...shop,
          messages: shop.messages.map((text) => (text === NOT_CHARGED ? OWN.notCharged : text)),
        });
        expect(shop.messages).toContain(NOT_CHARGED);
      }
    });

    it('no conflito, é ela que diz o que precisa ser igual para retomar', () => {
      const shop = failure('idempotency-conflict');
      expect(failure('idempotency-conflict', 'pix', {}, OWN)).toEqual({
        ...shop,
        messages: [...shop.messages.slice(0, 2), OWN.resume],
      });
    });

    it.each(SHOP_REFUSALS)(
      '%s: só o motivo muda, e sem um texto próprio vale o geral',
      (kind, title, reason, offerReload) => {
        expect(failure(kind, 'pix', { notCharged: true }, OWN)).toEqual({
          ...PLAIN,
          title,
          messages: [OWN.refusals.get(kind) ?? reason, 'Este envio não foi cobrado.'],
          offerReload,
        });
      },
    );
  });
});
