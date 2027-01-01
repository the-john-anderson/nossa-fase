import { type Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { LEGAL_CONTROLLER, PRIVACY_VERSION, resolveLegalController } from '../../core/legal/legal';
import { Privacy } from './privacy';
import { Terms } from './terms';

const FILLED = {
  name: 'Fulana de Tal & Cia.',
  document: '12.345.678/0001-90',
  contactEmail: 'privacidade@example.com',
  contactPhone: '(11) 91234-5678',
};
const BLANK = { name: '', document: '', contactEmail: '', contactPhone: '' };

async function render(page: Type<unknown>, controller = FILLED): Promise<HTMLElement> {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: LEGAL_CONTROLLER, useValue: resolveLegalController(controller) },
    ],
  });
  const fixture = TestBed.createComponent(page);
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

/** Texto como o convidado lê, sem as quebras de linha do template. */
function textOf(element: Element | null): string {
  return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function rowOf(root: HTMLElement, title: string): string {
  const row = [...root.querySelectorAll('tbody tr')].find(
    (candidate) => textOf(candidate.querySelector('.title')) === title,
  );
  return textOf(row ?? null);
}

describe.each([
  { page: Privacy, testId: 'privacy-page', heading: 'Política de Privacidade', sibling: '/termos' },
  { page: Terms, testId: 'terms-page', heading: 'Termos de Uso', sibling: '/privacidade' },
])('$heading', ({ page, testId, heading, sibling }) => {
  it('diz quem responde, a versão vigente e como falar com essa pessoa', async () => {
    const root = await render(page);
    expect(root.dataset['testid']).toBe(testId);
    expect(textOf(root.querySelector('h1'))).toBe(heading);
    expect(textOf(root.querySelector('[data-testid="legal-version"]'))).toBe(
      `Versão ${PRIVACY_VERSION}, em vigor desde 1 de janeiro de 2027`,
    );
    const card = root.querySelector('[data-testid="controller-info"]');
    expect(textOf(card)).toContain('Fulana de Tal & Cia.');
    expect(textOf(card)).toContain('12.345.678/0001-90');
    expect(textOf(card?.querySelector('a[href="mailto:privacidade@example.com"]') ?? null)).toBe(
      'privacidade@example.com',
    );
    expect(textOf(card?.querySelector('a[href="https://wa.me/5511912345678"]') ?? null)).toBe(
      '(11) 91234-5678',
    );
    expect(root.querySelector('[data-testid="legal-config-warning"]')).toBeNull();
    expect(root.textContent).not.toContain('PREENCHER');
  });

  it('avisa, sem deixar dúvida, que falta preencher', async () => {
    const root = await render(page, BLANK);
    const warning = root.querySelector('[data-testid="legal-config-warning"]');
    expect(textOf(warning)).toContain('Não publique assim');
    expect(textOf(warning)).toContain('LEGAL_CONTROLLER_NAME e LEGAL_CONTACT_EMAIL');
    expect(root.textContent).toContain('[PREENCHER LEGAL_CONTROLLER_NAME]');
    expect(root.textContent).toContain('[PREENCHER LEGAL_CONTACT_EMAIL]');
    expect(root.querySelector('a[href^="mailto:"]')).toBeNull();
    expect(root.textContent).not.toContain('CNPJ');
    expect(root.querySelector('a[href^="https://wa.me/"]')).toBeNull();
  });

  it('aponta só o campo que falta', async () => {
    const root = await render(page, { ...FILLED, contactEmail: '' });
    const warning = textOf(root.querySelector('[data-testid="legal-config-warning"]'));
    expect(warning).toContain('LEGAL_CONTACT_EMAIL');
    expect(warning).not.toContain('LEGAL_CONTROLLER_NAME');
  });

  it('tem um índice que leva a cada seção, na ordem e com o mesmo título', async () => {
    const root = await render(page);
    const links = [...root.querySelectorAll<HTMLAnchorElement>('nav[aria-label="Índice"] a')];
    const sections = [...root.querySelectorAll('section[id]')];
    expect(links.map((link) => link.hash.slice(1))).toEqual(sections.map(({ id }) => id));
    expect(links.map(textOf)).toEqual(
      sections.map((section) => textOf(section.querySelector('h2'))),
    );
  });

  it('leva ao outro documento; a volta ao site e a Mochila já estão nas pílulas', async () => {
    const root = await render(page);
    const links = [...root.querySelectorAll('header a')];
    expect(links.map((link) => link.getAttribute('href'))).toEqual([sibling]);
  });

  it('mantém o tom sério, sem emoji', async () => {
    const root = await render(page);
    expect(root.textContent).not.toMatch(/\p{Extended_Pictographic}/u);
  });
});

describe('Conteúdo da Política de Privacidade', () => {
  it('liga cada dado a uma finalidade, a uma base legal e ao lugar onde fica', async () => {
    const root = await render(Privacy);
    expect(rowOf(root, 'CPF de quem paga')).toMatch(/art\. 7º, V\).*art\. 7º, II\).*não é gravado/);
    expect(rowOf(root, 'Nome completo, e-mail e telefone (WhatsApp) de quem paga')).toMatch(
      /aviso de pagamento desfeito.*interrupção do Pix Automático.*art\. 7º, V\).*mural/,
    );
    expect(rowOf(root, 'Dados do cartão')).toMatch(/código de segurança.*não são gravados/);
    expect(rowOf(root, 'Pedido')).toMatch(
      /código Pix ou boleto.*dois cartões, o valor e as parcelas.*Pix Automático.*cronograma de parcelas/,
    );
    expect(rowOf(root, 'Apelido e recado')).toMatch(
      /repetir no seu recibo.*consentimento \(art\. 7º, I\).*retirar.*por e-mail, o seu recibo e o aviso aos noivos/,
    );
    expect(rowOf(root, 'Endereço IP')).toMatch(/art\. 7º, IX\).*Marco Civil.*art\. 7º, II\)/);
    expect(rowOf(root, 'Aceite dos Termos e desta Política')).toContain('Versão, data e hora');
  });

  it('lista quem recebe os dados e explica a transferência internacional', async () => {
    const root = await render(Privacy);
    expect(rowOf(root, 'Asaas')).toMatch(
      /CPF.*Pix Automático.*autorização de débito recorrente.*endereço IP.*devolução de um boleto.*documentos que o Asaas exigir.*dez anos/,
    );
    expect(rowOf(root, 'Resend')).toMatch(
      /recibo.*código do pedido.*data do pagamento.*deixar um recado, o recibo traz também o texto e o apelido.*linha digitável.*dois cartões for desfeito.*nada ficou cobrado.*Pix Automático.*novos débitos automáticos.*Estados Unidos/,
    );
    expect(rowOf(root, 'Cloudflare')).toContain('Estados Unidos');
    expect(rowOf(root, 'Microsoft Azure')).toContain('Brasil');
    const transfer = textOf(root.querySelector('#transferencia'));
    for (const topic of [
      'Forma e finalidade',
      'aviso de pagamento desfeito',
      'aviso de interrupção do Pix Automático',
      'Destino',
      'Duração',
      'art. 33, IX',
      'Responsabilidades e segurança',
      'Seus direitos',
    ]) {
      expect(transfer).toContain(topic);
    }
  });

  it('fixa o prazo e diz o que acontece com os recados e com as cópias', async () => {
    const root = await render(Privacy);
    const retention = textOf(root.querySelector('#retencao'));
    expect(retention).toContain('25 de novembro de 2027, 180 dias depois da festa');
    expect(retention).toContain('O código Pix e a linha do boleto saem assim que o pedido é pago');
    expect(retention).toContain('Os recados são apagados');
    expect(retention).toMatch(
      /pago, a autorização está ativa e ainda há parcela por criar, o código de cliente no Asaas fica até a última parcela ser criada ou a autorização acabar/,
    );
    expect(retention).toContain('cronograma do Pix Automático');
    expect(retention).toContain('duram 30 dias');
  });

  it('declara tudo o que o site grava no navegador', async () => {
    const root = await render(Privacy);
    const names = [...root.querySelectorAll('#cookies .title')].map(textOf);
    expect(names).toEqual([
      'order_token',
      'nossafase.mochila',
      'nossafase.pedido',
      'nossafase.tentativa',
      'nossafase.quadro.pedido',
      'nossafase.quadro.tentativa',
      'nossafase.audio.mudo',
      'nossafase.audio.sem-musica',
      'nossafase_guest_session',
      'nossafase.convite',
      'nossafase.start',
      'nossafase_checkin_session',
      'nossafase.checkin',
    ]);
    expect(rowOf(root, 'order_token')).toContain('7 dias; 30 no boleto');
    expect(rowOf(root, 'nossafase.quadro.pedido')).toMatch(
      /código do pedido feito no Quadro dos Apoiadores.*Não guarda o valor nem o nome para o quadro\..*Até o site mostrar o resultado do pagamento/,
    );
    expect(rowOf(root, 'nossafase.quadro.tentativa')).toMatch(
      /código aleatório que impede cobrar duas vezes.*Quadro dos Apoiadores.*Até o servidor confirmar/,
    );
    expect(textOf(root.querySelector('#cookies'))).toContain(
      'não usa cookies de publicidade, de análise de audiência nem de rastreamento',
    );
  });

  it('pede consentimento para o nome do quadro e o usa só no quadro da casa', async () => {
    const root = await render(Privacy);
    const row = rowOf(root, 'Nome para o quadro');
    expect(row).toContain('Só no Quadro dos Apoiadores, e só se você quiser escrever');
    expect(row).toMatch(
      /Compor o quadro físico da casa de John e Laila, e nada mais\..*na página do seu pedido, no seu recibo e no aviso aos noivos\..*Seu consentimento \(art\. 7º, I\), que você pode retirar a qualquer momento/,
    );
    expect(row).toMatch(/Se você deixar em branco,.*o nome de quem pagou\..*art\. 7º, V\)/);
    expect(row).toMatch(
      /Banco de dados do site.*quadro na casa dos noivos.*uma gráfica.*recebe só os nomes\. Nunca em uma página pública/,
    );
    expect(rowOf(root, 'Resend')).toMatch(
      /Se escrever um nome para o quadro, traz esse nome\..*aviso aos noivos, com.*recado e nome para o quadro/,
    );
    expect(textOf(root.querySelector('#compartilhamento'))).toContain(
      'a uma gráfica, ela recebe só os nomes que vão nele, sem valores nem contatos',
    );
  });

  it('deixa claro que o nome é opcional e nunca público, nem na página aberta a buscadores', async () => {
    const root = await render(Privacy);
    expect(textOf(root.querySelector('[aria-labelledby="resumo"]'))).toMatch(
      /O nome para o quadro também é opcional\..*nunca aparece em uma página pública/,
    );
    const data = root.querySelector('#dados');
    expect(textOf(data)).toContain('Apelido, recado e nome para o quadro são opcionais');
    expect(textOf(data)).toContain('O mural não mostra valores nem o nome escrito para o quadro');
    expect(textOf(data)).toMatch(
      /Pedimos aos buscadores que não mostrem o site\. A exceção é a página do Quadro dos Apoiadores, que não traz dados de nenhum convidado/,
    );
    expect(textOf(data?.querySelector('a[href="/quadro"]') ?? null)).toBe('Quadro dos Apoiadores');
  });

  it('diz que o nome sai do site no prazo, mas fica no quadro da casa, e como tirá-lo', async () => {
    const root = await render(Privacy);
    const retention = textOf(root.querySelector('#retencao'));
    expect(retention).toMatch(
      /Também apagamos nome, e-mail, telefone [^.]*apelido, nome para o quadro, código/,
    );
    expect(retention).toMatch(
      /Quadro da casa: os nomes continuam nele.*depois que o site apaga os dados\. A lista usada para montá-lo é apagada quando ele fica pronto\. Se não quiser aparecer, escreva para o canal da seção 1 a qualquer momento/,
    );
    expect(textOf(root.querySelector('#direitos'))).toMatch(
      /retirar o consentimento do recado,.*ou do nome para o quadro, que é apagado do site,.*sem recado e sem nome, o presente vale do mesmo jeito/,
    );
  });

  it('explica os direitos do titular, como pedir e como recorrer à ANPD', async () => {
    const root = await render(Privacy);
    const rights = textOf(root.querySelector('#direitos'));
    for (const right of [
      'confirmar',
      'receber uma cópia',
      'corrigir',
      'anonimizar, bloquear ou apagar',
      'retirar o consentimento',
      'saber com quem',
      'portabilidade',
      'opor-se',
      'pedir revisão',
      'até 15 dias',
    ]) {
      expect(rights).toContain(right);
    }
    expect(root.querySelector('#direitos a[href^="https://www.gov.br/anpd/"]')).not.toBeNull();
  });
});

describe('Conteúdo dos Termos de Uso', () => {
  it('deixa claro que os presentes são simbólicos e não há entrega', async () => {
    const root = await render(Terms);
    expect(textOf(root.querySelector('[data-testid="symbolic-notice"]'))).toContain(
      'Todos os itens da lojinha são presentes simbólicos em dinheiro. ' +
        'Não há venda nem entrega física de mercadorias.',
    );
    expect(textOf(root.querySelector('#natureza'))).toContain('29 de maio de 2027');
  });

  it('explica o valor livre, os níveis de recado e a moderação', async () => {
    const root = await render(Terms);
    expect(textOf(root.querySelector('#pagamento'))).toContain('pelo menos R$ 5,00');
    const messages = textOf(root.querySelector('#recados'));
    expect(messages).toContain('Deixar um recado é opcional');
    expect(messages).toContain('Recado Comum, R$ 1,00');
    expect(messages).toContain('Recado Imortal Dourado, R$ 50,00');
    expect(messages).toContain('Modo Lendário, R$ 100,00');
    expect(messages).toMatch(/ocultar ou apagar.*ilícito ou ofensivo.*direitos de terceiros/);
  });

  it('explica as formas de pagamento, o Pix Automático, o prazo do boleto e a reserva nos dois cartões', async () => {
    const payment = textOf((await render(Terms)).querySelector('#pagamento'));
    expect(payment).toContain('Pix, Pix Automático, boleto ou cartão de crédito');
    expect(payment).toMatch(
      /Pix Automático\..*2 a 12 parcelas mensais sem cartão de crédito.*primeira parcela na hora.*cancelar os débitos futuros.*aplicativo do seu banco/,
    );
    expect(payment).toContain('Se o débito de uma parcela falhar, o site não a cobra de novo');
    expect(payment).toMatch(/Boleto\. Vence em 3 dias.*segunda-feira.*até 3 dias úteis/);
    expect(payment).toMatch(/Dois cartões\..*só reserva os dois valores.*não paga em nenhum/);
    expect(payment).toContain(
      'O banco ainda pode aceitar um boleto vencido por alguns dias: se ele for pago, o presente vale.',
    );
  });

  it('explica o Quadro dos Apoiadores e que a prévia e a imagem são só ilustração', async () => {
    const root = await render(Terms);
    expect(textOf(root.querySelector('#natureza'))).toContain(
      'Os textos da lojinha, do mural e do Quadro dos Apoiadores são de humor e não mudam estas regras.',
    );
    const payment = root.querySelector('#pagamento');
    expect(textOf(payment)).toMatch(
      /Quadro dos Apoiadores\..*valor único, sem itens da lojinha nem recado, pago por Pix ou cartão de crédito\..*um quadro com o nome de quem presenteou/,
    );
    expect(textOf(payment)).toMatch(
      /A prévia e a imagem para baixar são só ilustração:.*dependem do espaço, e o casal pode deixar de fora um nome ofensivo/,
    );
    expect(textOf(payment?.querySelector('a[href="/quadro"]') ?? null)).toBe('/quadro');
  });

  it('diz quando há estorno e como pedir', async () => {
    const root = await render(Terms);
    const refund = textOf(root.querySelector('#estorno'));
    expect(refund).toContain('pagamento em duplicidade');
    expect(refund).toContain('falha do site ou do pagamento');
    expect(refund).toContain('até 15 dias');
    expect(refund).toMatch(/Cartão: pelo formulário, o estorno é automático.*dois cartões/);
    expect(refund).toMatch(/Pix: nós analisamos o pedido.*até 90 dias/);
    expect(refund).toContain('no Pix Automático, de todas as parcelas já pagas');
    expect(refund).toMatch(
      /Pix Automático:.*cancelar a autorização no aplicativo do seu banco.*analisamos o pedido.*mesma regra do Pix.*pagamento de cada parcela.*cancelamos a autorização/,
    );
    expect(refund).toMatch(
      /Boleto: nós analisamos o pedido.*em uma página dele, a conta em que quer receber e pode pedir um documento/,
    );
    expect(textOf(root.querySelector('#privacidade'))).toContain(
      'se o site sair do ar antes da última, as que faltarem não são cobradas',
    );
    expect(root.querySelector('#estorno a[href="/devolucao"]')).not.toBeNull();
    expect(root.querySelector('#estorno a[href="mailto:privacidade@example.com"]')).not.toBeNull();
  });
});
