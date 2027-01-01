import { type LegalRow } from './legal-table';

const CONTRACT = 'Execução de contrato ou de procedimentos a seu pedido (art. 7º, V)';

/** O que o site trata, com que finalidade, com que base legal (LGPD) e onde fica. */
export const DATA_ROWS: readonly LegalRow[] = [
  {
    title: 'Nome completo, e-mail e telefone (WhatsApp) de quem paga',
    cells: [
      [
        'Identificar quem deu o presente, emitir a cobrança, prevenir fraude no cartão, enviar o boleto, o recibo, o aviso de pagamento desfeito e o aviso de interrupção do Pix Automático, avisar os noivos, tratar de estorno e permitir o contato e envio de convites pelos noivos.',
        `${CONTRACT}, obrigação legal ou regulatória ligada ao pagamento (art. 7º, II) e legítimo interesse dos noivos na organização da festa e envio de convites (art. 7º, IX).`,
      ],
      [
        'Banco de dados do site (pedidos e cadastro de compradores), Asaas e Resend. Nunca no mural público.',
      ],
    ],
  },
  {
    title: 'CPF de quem paga',
    cells: [
      [
        'Emitir a cobrança: o Asaas exige o CPF do pagador.',
        `${CONTRACT} e obrigação legal ou regulatória ligada ao pagamento (art. 7º, II).`,
      ],
      ['Só no Asaas. Passa pela memória do nosso servidor e não é gravado.'],
    ],
  },
  {
    title: 'Dados do cartão',
    note: 'Número, nome impresso, validade, código de segurança, CEP e número do endereço',
    cells: [
      [
        'Autorizar o pagamento com cartão e prevenir fraude.',
        `${CONTRACT} e legítimo interesse na prevenção a fraude (art. 7º, IX).`,
      ],
      [
        'Só no Asaas, e só se você pagar com cartão. Passam pela memória do nosso servidor e não são gravados.',
      ],
    ],
  },
  {
    title: 'Pedido',
    note: 'Presentes, valores, forma de pagamento, parcelas, datas, código Pix ou boleto e código da cobrança. Com dois cartões, o valor e as parcelas de cada um; no Pix Automático, o código da autorização, o código de cliente no Asaas e o cronograma de parcelas',
    cells: [
      [
        'Mostrar a situação do pagamento, agendar parcelas futuras do Pix Automático sem guardar seu CPF, conferir valores e impedir cobrança repetida.',
        `${CONTRACT}.`,
      ],
      [
        'Banco de dados do site e Asaas. O site guarda também uma assinatura do envio, que reconhece um pedido repetido e não permite ler os dados.',
      ],
    ],
  },
  {
    title: 'Aceite dos Termos e desta Política',
    note: 'Versão, data e hora',
    cells: [
      [
        'Comprovar que os documentos foram apresentados e aceitos.',
        'Exercício regular de direitos (art. 7º, VI).',
      ],
      ['Banco de dados do site.'],
    ],
  },
  {
    title: 'Apelido e recado',
    note: 'Só se você quiser deixar um recado',
    cells: [
      [
        'Publicar no mural depois do pagamento, repetir no seu recibo e mostrar aos noivos.',
        'Seu consentimento (art. 7º, I), que você pode retirar a qualquer momento.',
      ],
      ['Banco de dados do site, mural público e, por e-mail, o seu recibo e o aviso aos noivos.'],
    ],
  },
  {
    title: 'Nome para o quadro',
    note: 'Só no Quadro dos Apoiadores, e só se você quiser escrever',
    cells: [
      [
        'Compor o quadro físico da casa de John e Laila, e nada mais. Aparece também na página do seu pedido, no seu recibo e no aviso aos noivos.',
        'Seu consentimento (art. 7º, I), que você pode retirar a qualquer momento.',
        `Se você deixar em branco, o seu lugar no quadro pode levar o nome de quem pagou. ${CONTRACT}.`,
      ],
      [
        'Banco de dados do site, quadro na casa dos noivos e, por e-mail, o seu recibo e o aviso aos noivos. Se uma gráfica fizer o quadro, ela recebe só os nomes. Nunca em uma página pública.',
      ],
    ],
  },
  {
    title: 'Pedido de devolução',
    note: 'Motivo, comentário e datas, só se você pedir a devolução',
    cells: [
      ['Analisar o pedido, devolver o valor e responder a você.', `${CONTRACT}.`],
      ['Banco de dados do site e aviso por e-mail aos noivos. O comentário nunca fica público.'],
    ],
  },
  {
    title: 'Confirmação de presença (RSVP) e acompanhantes',
    note: 'Nome, faixa etária, telefone (obrigatório para adultos), situação de presença e restrição alimentar opcional',
    cells: [
      [
        'Organizar a lista de convidados, a lista de espera, o controle de vagas do buffet, as rodadas de confirmação e a recepção na festa.',
        'Legítimo interesse dos noivos na organização do evento (art. 7º, IX) e, quando você informa restrições alimentares, seu consentimento (art. 11, I).',
      ],
      [
        'Banco de dados do site, visível apenas aos noivos e à cerimonialista no painel, e à própria família na tela do convite.',
      ],
    ],
  },
  {
    title: 'Endereço IP',
    cells: [
      [
        'Conter ataques e excesso de pedidos e, no cartão, permitir a análise de fraude.',
        'Legítimo interesse na segurança e na prevenção a fraude (art. 7º, IX). Se uma ordem judicial mandar guardar registros (Marco Civil da Internet, art. 15, § 1º), obrigação legal (art. 7º, II).',
      ],
      [
        'Memória do nosso servidor, por alguns minutos, Cloudflare e, nos pagamentos com cartão, Asaas. Não é gravado no banco de dados do site.',
      ],
    ],
  },
];

export const SERVICE_ROWS: readonly LegalRow[] = [
  {
    title: 'Asaas',
    note: 'Pagamento por Pix, Pix Automático, boleto e cartão',
    cells: [
      [
        'Recebe nome, CPF, e-mail, valor e código do pedido.',
        'No Pix Automático, recebe também a autorização de débito recorrente e os pedidos de agendamento das parcelas mensais seguintes.',
        'No cartão, recebe também os dados de cada cartão, o CEP, o número do endereço, o telefone e o endereço IP.',
        'Na devolução de um boleto, pede a você os dados da conta para receber e os documentos que o Asaas exigir. Eles não passam por este site.',
      ],
      [
        'Instituição de pagamento brasileira. Guarda os registros da operação por pelo menos dez anos, como manda o Banco Central (Circular nº 3.978/2020, art. 67).',
        'Nas obrigações que são dele, o Asaas também é controlador dos dados.',
      ],
    ],
  },
  {
    title: 'Resend',
    note: 'Envio de e-mails',
    cells: [
      [
        'Envia o recibo para você, com nome, código do pedido, presentes, valores, forma e data do pagamento. Se você deixar um recado, o recibo traz também o texto e o apelido. Se escrever um nome para o quadro, traz esse nome.',
        'Se você escolher boleto, envia antes a linha digitável, o vencimento e o valor.',
        'Se o pagamento com dois cartões for desfeito, envia a você um aviso de que nada ficou cobrado, com nome, presentes, valores e forma de pagamento.',
        'Se a autorização do Pix Automático for recusada depois da primeira parcela ou cancelada no meio, envia a você um aviso confirmando que as parcelas já pagas valem e que não haverá novos débitos automáticos.',
        'Se a autorização acabar antes da última parcela ou uma parcela falhar, avisa os noivos, com o seu nome e o valor já pago.',
        'Envia o aviso aos noivos, com o seu nome, apelido, presentes, valores, recado e nome para o quadro.',
        'Se você pedir uma devolução, envia a você e aos noivos os avisos sobre ela. O dos noivos leva o motivo e o comentário.',
        'Envia também códigos temporários de entrada no painel para os noivos e para a cerimonialista.',
        'Não recebe CPF nem dados do cartão.',
      ],
      [
        'Estados Unidos. Segundo o Resend, as mensagens e os registros de envio ficam lá por 30 dias.',
      ],
    ],
  },
  {
    title: 'Meta (WhatsApp Cloud API)',
    note: 'Envio de convites, lembretes de presença e QR Code pelo WhatsApp',
    cells: [
      [
        'Recebe o número de telefone, o nome do convidado e o link individual do convite para enviar convites, lembretes de confirmação, o QR Code da véspera e avisos ao chefe da família.',
        'Devolve ao site apenas a situação de entrega e solicitações de descadastro (palavra-chave PARAR).',
      ],
      [
        'Estados Unidos e infraestrutura global da Meta. Você pode interromper os envios automáticos a qualquer momento respondendo PARAR no WhatsApp.',
      ],
    ],
  },
  {
    title: 'Cloudflare',
    note: 'Entrega e proteção do site',
    cells: [
      [
        'Entrega as páginas e barra ataques.',
        'Conhece o seu endereço IP. Tudo o que você envia ao site passa por ela, inclusive no pagamento.',
      ],
      [
        'Rede em vários países, com registros técnicos nos Estados Unidos e na União Europeia. Os dados do pagamento passam por ela sem ficar guardados.',
      ],
    ],
  },
  {
    title: 'Microsoft Azure',
    note: 'Hospedagem',
    cells: [
      ['Hospeda o servidor, o banco de dados e as cópias de segurança automáticas.'],
      ['Brasil (São Paulo), até o site ser desligado.'],
    ],
  },
];

const LOCAL = 'Armazenamento local (localStorage)';

/** Chave nova no navegador entra aqui: o build falha se faltar (scripts/finalize-build.mjs). */
export const BROWSER_ROWS: readonly LegalRow[] = [
  {
    title: 'order_token',
    note: 'Cookie',
    cells: [
      [
        'Permite que só este navegador acompanhe o pedido e veja o código Pix ou o boleto. É um código aleatório, enviado apenas ao consultar esse pedido.',
      ],
      ['7 dias; 30 no boleto.'],
    ],
  },
  {
    title: 'nossafase.mochila',
    note: LOCAL,
    cells: [
      [
        'Guarda os presentes e os valores escolhidos. Não guarda nome, CPF, e-mail, cartão nem recado.',
      ],
      ['Até você pagar ou esvaziar a Mochila.'],
    ],
  },
  {
    title: 'nossafase.pedido',
    note: LOCAL,
    cells: [
      ['Guarda o código do pedido, para você voltar ao pagamento depois de fechar a página.'],
      ['Até o site mostrar o resultado do pagamento.'],
    ],
  },
  {
    title: 'nossafase.tentativa',
    note: LOCAL,
    cells: [
      ['Guarda um código aleatório que impede cobrar o mesmo pedido duas vezes.'],
      ['Até o servidor confirmar o que aconteceu com o pedido.'],
    ],
  },
  {
    title: 'nossafase.quadro.pedido',
    note: LOCAL,
    cells: [
      [
        'Guarda o código do pedido feito no Quadro dos Apoiadores, para você voltar ao pagamento depois de fechar a página. Não guarda o valor nem o nome para o quadro.',
      ],
      ['Até o site mostrar o resultado do pagamento.'],
    ],
  },
  {
    title: 'nossafase.quadro.tentativa',
    note: LOCAL,
    cells: [
      [
        'Guarda um código aleatório que impede cobrar duas vezes o mesmo presente do Quadro dos Apoiadores.',
      ],
      ['Até o servidor confirmar o que aconteceu com o pedido.'],
    ],
  },
  {
    title: 'nossafase.audio.mudo',
    note: LOCAL,
    cells: [['Lembra se você desligou o som.'], ['Até você limpar os dados do navegador.']],
  },
  {
    title: 'nossafase.audio.sem-musica',
    note: LOCAL,
    cells: [['Lembra se você desligou só a música.'], ['Até você limpar os dados do navegador.']],
  },
  {
    title: 'nossafase_guest_session',
    note: 'Cookie',
    cells: [
      [
        'Mantém o convite da sua família aberto em /convite para consultar as informações da festa, atualizar a presença e exibir o QR Code.',
      ],
      ['Até 30/05/2027 ou até você sair do convite.'],
    ],
  },
  {
    title: 'nossafase.convite',
    note: LOCAL,
    cells: [
      [
        'Apenas sinaliza que há um convite aberto neste navegador, para mostrar o atalho "Meu Convite & Info". Não guarda nome, telefone nem código.',
      ],
      ['Até você sair do convite ou limpar os dados do navegador.'],
    ],
  },
  {
    title: 'nossafase.start',
    note: 'Armazenamento da aba (sessionStorage)',
    cells: [['Lembra que você já passou pela tela inicial.'], ['Até você fechar a aba.']],
  },
  {
    title: 'nossafase_checkin_session',
    note: 'Cookie',
    cells: [
      [
        'Mantém a sessão da equipe de recepção na tela /checkin depois da digitação do PIN temporário. Só é enviado para as rotas de check-in.',
      ],
      ['Até 24 horas ou até o PIN ser revogado no painel.'],
    ],
  },
  {
    title: 'nossafase.checkin',
    note: 'Banco local do navegador (IndexedDB)',
    cells: [
      [
        'Guarda a cópia offline da lista de convidados e a fila local de chegadas apenas nos aparelhos da recepção que abrem /checkin.',
      ],
      ['Até a equipe sair da tela de check-in ou limpar os dados do navegador.'],
    ],
  },
];
