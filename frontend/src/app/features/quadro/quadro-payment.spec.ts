import { Location } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
  type TestRequest,
} from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { NavigationEnd, provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { filter, firstValueFrom } from 'rxjs';

import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { PRIVACY_VERSION } from '../../core/legal/legal';
import { ACTIVE_ORDER_STORAGE_KEY } from '../../core/state/active-order.store';
import { MOCHILA_STORAGE_KEY } from '../../core/state/mochila.store';
import { ATTEMPT_STORAGE_KEY } from '../../core/state/payment-attempt.store';
import { catalogJson, ORDER_ID, problemJson, quadroOrderJson } from '../../testing/fixtures';
import { jokesIn } from '../../testing/serious-text';
import { CardFields } from '../mochila/card-fields';
import { EMPTY_CARD } from '../mochila/checkout-form';
import { Quadro } from './quadro';
import {
  QUADRO_ATTEMPT_KEY,
  QUADRO_ORDER_KEY,
  QuadroAttemptStore,
  QuadroSessionStore,
} from './quadro-session.store';

type Method = 'pix' | 'credit_card';

const QUADRO_URL = '/api/orders/quadro';
const NAME = 'Tio Carlos e Tia Ana';
const PAYER = {
  'full-name': 'Maria Teste',
  cpf: '52998224725',
  phone: '11999998888',
  email: 'maria@example.com',
};
const CARD = {
  'card-number': '4000000000000002',
  'card-holder': 'MARIA TESTE',
  'card-expiry': '0540',
  'card-cvv': '123',
};
const BILLING = { 'postal-code': '01310100', 'address-number': '100' };
const UUID = /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/;
const cardOrderJson = { ...quadroOrderJson, method: 'credit_card', pix: null };

/** O resto do site: nenhum destes testes olha para outra tela. */
@Component({ template: 'Outra página' })
class OtherPage {}

const tidy = (text: string): string => text.replace(/\s+/g, ' ').trim();
/** Tudo o que está no armazenamento do navegador. */
const stored = (): Readonly<Record<string, string>> =>
  Object.fromEntries(Object.entries<string>(localStorage));

/**
 * Onde se fala de CPF, cartão e cobrança não há piada, emoji nem exclamação. E o quadro não tem
 * Mochila, lojinha nem recado: um texto com isso veio emprestado do outro checkout.
 */
function expectSerious(text: string): void {
  expect(jokesIn(text), text).toEqual([]);
  expect(text).not.toContain('!');
  expect(text).not.toMatch(/mochila|lojinha|recado|mural|presentes/i);
}

describe('pagamento do quadro', () => {
  let fixture: ComponentFixture<unknown>;
  let root: HTMLElement;
  let http: HttpTestingController;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
  }

  function queryAs<T extends HTMLElement>(selector: string, type: new () => T): T {
    const element = root.querySelector(selector);
    if (!(element instanceof type)) {
      throw new Error(`Não achei ${selector}`);
    }
    return element;
  }

  const query = (selector: string): HTMLElement => queryAs(selector, HTMLElement);
  const has = (selector: string): boolean => root.querySelector(selector) !== null;
  const text = (selector: string): string => tidy(query(selector).textContent);
  const control = (testId: string): HTMLInputElement =>
    queryAs(`[data-testid=${testId}] input`, HTMLInputElement);
  const termsBox = (): HTMLInputElement => queryAs('[data-testid=accept-terms]', HTMLInputElement);
  const problems = (): HTMLElement => query('[data-testid=problems]');
  const listed = (): readonly string[] =>
    Array.from(problems().querySelectorAll('li'), (item) => tidy(item.textContent));
  /** O que o leitor de tela lê junto com o campo. */
  const described = (input: HTMLElement): readonly string[] =>
    (input.getAttribute('aria-describedby') ?? '')
      .split(' ')
      .filter(Boolean)
      .map((id) => text(`#${id}`));
  const radio = (method: Method): HTMLInputElement =>
    queryAs(`input[name=quadro-method][value=${method}]`, HTMLInputElement);
  const installments = (): HTMLSelectElement => queryAs('#parcelas', HTMLSelectElement);
  const resume = (): readonly string[] =>
    Array.from(root.querySelectorAll('[data-testid=quadro-resume] > div'), (row) =>
      Array.from(row.children, ({ textContent }) => tidy(textContent)).join(': '),
    );
  const url = (): string => TestBed.inject(Router).url;
  const unresolved = (): boolean => TestBed.inject(QuadroAttemptStore).unresolved();

  async function click(selector: string): Promise<void> {
    query(selector).click();
    await settle();
  }

  async function clickText(label: string): Promise<void> {
    const button = Array.from(root.querySelectorAll('button')).find(
      ({ textContent }) => tidy(textContent) === label,
    );
    if (!button) {
      throw new Error(`Não achei o botão "${label}"`);
    }
    button.click();
    await settle();
  }

  async function fill(values: Readonly<Record<string, string>>): Promise<void> {
    for (const [testId, value] of Object.entries(values)) {
      const input = control(testId);
      input.value = value;
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    await settle();
  }

  async function choose(method: Method): Promise<void> {
    radio(method).click();
    await settle();
  }

  async function chooseInstallments(count: number): Promise<void> {
    installments().value = String(count);
    installments().dispatchEvent(new Event('change'));
    await settle();
  }

  async function acceptTerms(): Promise<void> {
    if (!termsBox().checked) {
      await click('[data-testid=accept-terms]');
    }
  }

  const pay = (): Promise<void> => click('[data-testid=pay]');
  const goBack = (): Promise<void> => clickText('Voltar e alterar valor/nome');

  /** Abre a página e devolve o pedido do catálogo, ainda sem resposta. */
  async function visit(path = '/quadro'): Promise<TestRequest> {
    ({ fixture } = await RouterTestingHarness.create());
    root = fixture.nativeElement as HTMLElement;
    await TestBed.inject(Router).navigateByUrl(path);
    await settle();
    return http.expectOne('/api/catalog');
  }

  /** O primeiro passo, como o convidado faz. */
  async function continueWith(amount: string, name?: string): Promise<void> {
    await fill({ 'quadro-amount': amount, ...(name !== undefined && { 'quadro-name': name }) });
    await click('[data-testid=continue]');
  }

  async function open(amount = '100', name = NAME): Promise<void> {
    (await visit()).flush(catalogJson);
    await settle();
    await continueWith(amount, name);
  }

  async function fillAll(method: Method = 'pix'): Promise<void> {
    if (!radio(method).checked) {
      await choose(method);
    }
    await fill(method === 'pix' ? PAYER : { ...PAYER, ...CARD, ...BILLING });
    await acceptTerms();
  }

  /** No pagamento, com tudo preenchido: só falta o clique. */
  async function openFilled(method: Method = 'pix', amount = '100', name = NAME): Promise<void> {
    await open(amount, name);
    await fillAll(method);
  }

  const sent = (): TestRequest => http.expectOne(QUADRO_URL);
  const keyOf = ({ request }: TestRequest): string | null => request.headers.get('Idempotency-Key');
  const bodyOf = ({ request }: TestRequest): Record<string, unknown> =>
    request.body as Record<string, unknown>;

  async function accept(request: TestRequest, order: object = quadroOrderJson): Promise<void> {
    request.flush(order, { status: 201, statusText: 'Created' });
    await settle();
  }

  async function refuse(
    request: TestRequest,
    slug: string,
    status: number,
    extra: object = {},
    headers: Readonly<Record<string, string>> = {},
  ): Promise<void> {
    request.flush(problemJson(slug, status, extra), { status, statusText: 'Erro', headers });
    await settle();
  }

  async function loseAnswer(): Promise<TestRequest> {
    const request = sent();
    request.error(new ProgressEvent('error'));
    await settle();
    return request;
  }

  function configure(): void {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([
          { path: 'quadro', component: Quadro },
          { path: 'quadro/pedido/:id', component: OtherPage },
          { path: '', component: OtherPage },
        ]),
        { provide: AudioService, useExisting: SilentAudio },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  beforeEach(() => {
    localStorage.clear();
    configure();
  });

  afterEach(() => {
    http.verify();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe('antes de pagar', () => {
    it('o resumo mostra o valor e o nome que vão para o quadro', async () => {
      await open('1234,5', '  Tio   Carlos e Tia Ana ');
      expect(resume()).toEqual(['Valor: R$ 1.234,50', `Nome no quadro: ${NAME}`]);
      expect(text('.due')).toBe('Total a pagar R$ 1.234,50');
      // Com um nome escolhido, o de quem paga não tem por que ir para a parede.
      expect(text('[data-testid=payment-section]')).not.toContain('nome do pagador');
    });

    it('sem nome, diz isso no resumo e só então avisa do uso do nome do pagador', async () => {
      await open('100', '   ');
      expect(resume()).toEqual(['Valor: R$ 100,00', 'Nome no quadro: Sem nome personalizado']);
      const warning =
        'Como este pedido está sem nome personalizado, John e Laila também podem usar o nome do pagador no quadro da casa deles.';
      expect(text('.notices')).toContain(warning);

      await goBack();
      await continueWith('100', 'Tia Ana');
      expect(resume()[1]).toBe('Nome no quadro: Tia Ana');
      expect(text('.notices')).not.toContain('nome do pagador');
    });

    it('avisa da segurança e do uso dos dados, e abre os documentos em outra aba', async () => {
      await open();
      expect(text('[data-testid=secure-note]')).toBe(
        'Ambiente seguro com criptografia TLS • Processado via Asaas • Os dados do cartão não são armazenados neste site',
      );
      const section = text('[data-testid=payment-section]');
      expect(section).toContain('O valor vai para John e Laila. Não há venda nem entrega');
      // O mesmo aviso do checkout da lojinha: quem presenteia aqui também entra no cadastro dos noivos.
      expect(section).toContain(
        'Nome completo, CPF, e-mail e telefone (WhatsApp) são usados para processar o pagamento no Asaas, enviar o recibo e os avisos do pedido, e permitir o contato e envio de convites pelos noivos.',
      );
      expect(section).toContain('Nunca aparecem em uma página pública.');
      for (const [path, title] of [
        ['/termos', 'Termos de Uso'],
        ['/privacidade', 'Política de Privacidade'],
      ] as const) {
        const link = queryAs(`#quadro-checkout a[href="${path}"]`, HTMLAnchorElement);
        expect(tidy(link.textContent)).toBe(`${title} (abre em outra aba)`);
        expect(link.target).toBe('_blank');
        expect(link.rel).toContain('noopener');
      }
    });

    it('o aceite nasce desmarcado e, sem ele, nada é enviado', async () => {
      await open();
      await fill(PAYER);
      expect(termsBox().checked).toBe(false);
      expect(termsBox().getAttribute('aria-invalid')).toBe('false');
      await pay();
      http.expectNone(QUADRO_URL);
      const message = 'Para continuar, aceite os Termos de Uso e a Política de Privacidade.';
      expect(listed()).toEqual([message]);
      expect(termsBox().getAttribute('aria-invalid')).toBe('true');
      expect(described(termsBox())).toEqual([message]);

      await acceptTerms();
      expect(termsBox().getAttribute('aria-invalid')).toBe('false');
      expect(has('[data-testid=problems]')).toBe(false);
      await pay();
      await accept(sent());
    });

    it('voltar para mudar o valor não custa redigitar os dados nem as parcelas', async () => {
      await openFilled('credit_card', '200');
      await chooseInstallments(10);
      await goBack();
      expect(query('app-quadro-payment').hidden).toBe(true);
      expect(control('quadro-name').value).toBe(NAME);
      // "2" é o valor ainda pela metade: não é ele que decide as parcelas.
      await fill({ 'quadro-amount': '2' });
      await continueWith('250');
      expect(query('app-quadro-payment').hidden).toBe(false);
      expect(resume()[0]).toBe('Valor: R$ 250,00');
      expect(control('cpf').value).toBe('529.982.247-25');
      expect(control('card-number').value).toBe('4000 0000 0000 0002');
      expect(installments().value).toBe('10');

      // Com R$ 20,00 só cabem 4 parcelas de R$ 5,00.
      await goBack();
      await continueWith('20');
      expect(installments().value).toBe('4');
      await pay();
      const request = sent();
      expect(bodyOf(request)).toMatchObject({ amount: '20.00', payment: { installments: 4 } });
      await accept(request);
    });

    it('digitar e escolher na área de pagamento não faz som nenhum', async () => {
      await open();
      const audio = TestBed.inject(AudioService);
      const sounds = [vi.spyOn(audio, 'play'), vi.spyOn(audio, 'playCoin')];
      await fillAll('credit_card');
      await chooseInstallments(6);
      await choose('pix');
      for (const sound of sounds) {
        expect(sound).not.toHaveBeenCalled();
      }
    });

    it('pedido anterior pago em segundo plano fecha o pagamento em vez de mostrar R$ 0,00', async () => {
      await open('100', 'Tio');
      const session = TestBed.inject(QuadroSessionStore);
      session.track(ORDER_ID, session.draft());
      await settle();
      expect(url()).toBe('/quadro#pagamento');

      document.dispatchEvent(new Event('visibilitychange'));
      http
        .expectOne(`/api/orders/${ORDER_ID}`)
        .flush({ ...quadroOrderJson, status: 'paid', pix: null });
      await settle();

      expect(url()).toBe('/quadro');
      expect(query('app-quadro-payment').hidden).toBe(true);
      expect(has('[data-testid=paid-notice]')).toBe(true);
      expect(control('quadro-amount').value).toBe('');
    });

    it('catálogo lento que reprova o valor fecha o pagamento e mostra o limite', async () => {
      const catalog = await visit();
      await continueWith('60000', NAME);
      expect(url()).toBe('/quadro#pagamento');
      expect(query('app-quadro-payment').hidden).toBe(false);

      catalog.flush(catalogJson);
      await settle();

      expect(url()).toBe('/quadro');
      expect(query('app-quadro-payment').hidden).toBe(true);
      expect(text('[data-testid=quadro-amount]')).toContain('50.000,00');
    });
  });

  describe('Pix', () => {
    it('manda só o combinado, com uma chave, e abre a página do pedido do quadro', async () => {
      await open('150', ` ${NAME}  `);
      // É a forma que já vem marcada.
      expect(radio('pix').checked).toBe(true);
      expect(text('.plan')).toBe('Pix, à vista');
      expect(text('[data-testid=pay]')).toBe('Gerar código Pix');
      expect(has('[data-testid=card-number]')).toBe(false);
      await fill({ ...PAYER, 'full-name': ' Maria Teste ' });
      expect(control('cpf').value).toBe('529.982.247-25');
      await acceptTerms();
      await pay();

      const request = sent();
      expect(request.request.method).toBe('POST');
      expect(keyOf(request)).toMatch(UUID);
      expect(bodyOf(request)).toEqual({
        amount: '150.00',
        frame_name: NAME,
        privacy_version: PRIVACY_VERSION,
        payer: {
          full_name: 'Maria Teste',
          cpf: '52998224725',
          email: 'maria@example.com',
          phone: '11999998888',
        },
        payment: { method: 'pix' },
      });
      await accept(request);
      expect(url()).toBe(`/quadro/pedido/${ORDER_ID}`);
      expect(TestBed.inject(QuadroSessionStore).orderId()).toBe(ORDER_ID);
      expect(stored()).toEqual({
        [QUADRO_ORDER_KEY]: JSON.stringify({ version: '1', order_id: ORDER_ID }),
        [QUADRO_ATTEMPT_KEY]: '',
      });
    });

    it('voltar do pedido leva ao primeiro passo com aviso, nunca ao botão de pagar', async () => {
      await openFilled();
      const router = TestBed.inject(Router);
      const navigate = vi.spyOn(router, 'navigate');
      await pay();
      await accept(sent());
      expect(navigate).toHaveBeenCalledWith(['/quadro/pedido', ORDER_ID], { replaceUrl: true });

      router.setUpLocationChangeListener();
      const arrived = firstValueFrom(
        router.events.pipe(filter((event) => event instanceof NavigationEnd)),
      );
      const location = TestBed.inject(Location);
      location.back();
      await arrived;
      await settle();
      http.expectOne(`/api/orders/${ORDER_ID}`).flush(quadroOrderJson);
      await settle();
      expect(location.path(true)).toBe('/quadro');
      expect(url()).toBe('/quadro');
      expect(has('[data-testid=payment-section]')).toBe(false);
      expect(has('[data-testid=pending-notice]')).toBe(true);
    });

    it.each([
      ['5', '5.00'],
      ['49,9', '49.90'],
      ['1.234,56', '1234.56'],
      ['50000', '50000.00'],
    ])('%s vai como o texto %s, e o nome em branco vai nulo', async (typed, amount) => {
      await openFilled('pix', typed, ' ');
      await pay();
      const request = sent();
      expect(bodyOf(request)).toMatchObject({ amount, frame_name: null });
      await accept(request);
    });

    it('pagador recusado: fala dos dados dele, nunca de cartão', async () => {
      await openFilled();
      await pay();
      const first = sent();
      await refuse(first, 'payment-declined', 402);
      expect(problems().textContent).toContain('Não foi possível gerar o Pix');
      expect(problems().textContent).toContain('Confira o nome completo, o CPF e o e-mail');
      expect(problems().textContent).toContain(
        'Nada foi cobrado. O valor e o nome para o quadro continuam preenchidos nesta página.',
      );
      expect(problems().textContent).not.toMatch(/cartão|Trocar para Pix/);
      expect(document.activeElement).toBe(problems());

      await pay();
      const second = sent();
      expect(keyOf(second)).not.toBe(keyOf(first));
      await accept(second);
    });
  });

  describe('cartão de crédito', () => {
    it('pede o cartão e a fatura, com o preenchimento automático e o teclado certos', async () => {
      await open();
      await choose('credit_card');
      const expected: Readonly<Record<string, readonly [string, string, string]>> = {
        'full-name': ['Nome completo do pagador', 'name', 'text'],
        cpf: ['CPF', 'off', 'numeric'],
        phone: ['Telefone / WhatsApp com DDD', 'tel-national', 'tel'],
        email: ['E-mail para o recibo', 'email', 'email'],
        'card-number': ['Número do cartão', 'cc-number', 'numeric'],
        'card-holder': ['Nome impresso no cartão', 'cc-name', 'text'],
        'card-expiry': ['Validade', 'cc-exp', 'numeric'],
        'card-cvv': ['Código CVV', 'cc-csc', 'numeric'],
        'postal-code': ['CEP da fatura', 'billing postal-code', 'numeric'],
        'address-number': ['Número do endereço', 'off', 'text'],
      };
      for (const [testId, [label, autocomplete, inputMode]] of Object.entries(expected)) {
        const input = control(testId);
        expect(input.labels?.[0]?.textContent).toBe(label);
        expect(input.getAttribute('autocomplete')).toBe(autocomplete);
        expect(input.getAttribute('inputmode')).toBe(inputMode);
      }
      await fill({ ...PAYER, ...CARD, ...BILLING });
      expect(text('[data-testid=card-brand]')).toBe('Bandeira identificada: Visa');
      expect(control('card-number').value).toBe('4000 0000 0000 0002');
      expect(control('card-expiry').value).toBe('05/40');
      expect(control('postal-code').value).toBe('01310-100');
      expect(control('phone').value).toBe('(11) 99999-8888');
    });

    it('as parcelas seguem a bandeira e o valor, e o resto da tela as acompanha', async () => {
      await open('320');
      await choose('credit_card');
      const hint = (): string => tidy(radio('credit_card').parentElement?.textContent ?? '');
      expect(installments().options).toHaveLength(21);
      expect(hint()).toContain('Em até 21x sem juros');
      expect(text('.plan')).toBe('Cartão de crédito, à vista');
      expect(text('[data-testid=pay]')).toBe('Pagar R$ 320,00');
      await chooseInstallments(21);
      expect(text('.plan')).toBe('Cartão de crédito, 21x de R$ 15,23 sem juros');

      for (const [brand, number, most] of [
        ['Elo', '5067 01', 12],
        ['Visa', CARD['card-number'], 21],
        ['Mastercard', '5555 5555 5555 4444', 21],
        ['Amex', '3782 822463 10005', 12],
      ] as const) {
        await fill({ 'card-number': number });
        expect([brand, installments().options.length]).toEqual([brand, most]);
        expect(hint()).toContain(`Em até ${most}x sem juros`);
      }
      // A Elo já tinha baixado para 12x, e ninguém volta sozinho para mais parcelas.
      expect(installments().value).toBe('12');
      expect(text('.plan')).toBe('Cartão de crédito, 12x de R$ 26,66 sem juros');

      for (const [amount, most, label] of [
        ['30', 6, 'Em até 6x sem juros'],
        ['9,99', 1, 'À vista'],
      ] as const) {
        await goBack();
        await continueWith(amount);
        expect(installments().options).toHaveLength(most);
        expect(hint()).toContain(label);
      }
    });

    it('até o catálogo chegar, o cartão é cobrado à vista', async () => {
      const catalog = await visit();
      await continueWith('320', NAME);
      await choose('credit_card');
      expect(Array.from(installments().options, (option) => tidy(option.textContent))).toEqual([
        'À vista, R$ 320,00',
      ]);
      catalog.flush(catalogJson);
      await settle();
      expect(installments().options).toHaveLength(21);
    });

    it('manda o cartão e a fatura sem máscara, com as parcelas escolhidas', async () => {
      await openFilled('credit_card', '150');
      await chooseInstallments(3);
      await pay();
      const request = sent();
      expect(keyOf(request)).toMatch(UUID);
      expect(bodyOf(request)).toEqual({
        amount: '150.00',
        frame_name: NAME,
        privacy_version: PRIVACY_VERSION,
        payer: {
          full_name: 'Maria Teste',
          cpf: '52998224725',
          email: 'maria@example.com',
          phone: '11999998888',
        },
        payment: {
          method: 'credit_card',
          installments: 3,
          card: {
            holder_name: 'MARIA TESTE',
            number: '4000000000000002',
            expiry_month: '05',
            expiry_year: '2040',
            cvv: '123',
          },
          billing: { postal_code: '01310100', address_number: '100' },
        },
      });
      await accept(request, cardOrderJson);
      expect(url()).toBe(`/quadro/pedido/${ORDER_ID}`);
    });

    it('recusado: apaga o cartão, guarda o resto, troca a chave e oferece o Pix', async () => {
      await openFilled('credit_card', '150');
      await chooseInstallments(3);
      await pay();
      const first = sent();
      await refuse(first, 'payment-declined', 402);
      expect(problems().textContent).toContain('Pagamento não autorizado');
      expect(problems().textContent).toContain(
        'Nada foi cobrado. O valor e o nome para o quadro continuam preenchidos nesta página.',
      );
      expect(problems().textContent).toContain('os dados do cartão foram apagados desta página');
      expect(document.activeElement).toBe(problems());
      // Apagado por segurança não é campo esquecido.
      expect(problems().textContent).not.toContain('Revise os campos');
      for (const testId of Object.keys({ ...CARD, ...BILLING })) {
        expect(control(testId).value).toBe('');
        expect(control(testId).getAttribute('aria-invalid')).toBe('false');
      }
      expect(control('cpf').value).toBe('529.982.247-25');
      expect(termsBox().checked).toBe(true);
      expect(installments().value).toBe('3');

      await fill({ ...CARD, ...BILLING });
      await pay();
      const second = sent();
      expect(bodyOf(second)).toEqual(bodyOf(first));
      expect(keyOf(second)).not.toBe(keyOf(first));
      await refuse(second, 'payment-declined', 402);

      await clickText('Trocar para Pix');
      expect(has('[data-testid=problems]')).toBe(false);
      expect(has('[data-testid=card-number]')).toBe(false);
      // O botão sumiu com o aviso: o foco segue para a forma de pagamento que passou a valer.
      expect(radio('pix').checked).toBe(true);
      expect(document.activeElement).toBe(radio('pix'));
      await pay();
      const pix = sent();
      expect(bodyOf(pix)['payment']).toEqual({ method: 'pix' });
      await accept(pix);
    });

    it('aceito, some da tela mesmo se a página do pedido não abrir', async () => {
      await openFilled('credit_card');
      vi.spyOn(TestBed.inject(Router), 'navigate').mockRejectedValueOnce(new Error('chunk'));
      await pay();
      const first = sent();
      await accept(first, cardOrderJson);
      for (const testId of Object.keys({ ...CARD, ...BILLING })) {
        expect(control(testId).value).toBe('');
        expect(control(testId).getAttribute('aria-invalid')).toBe('false');
      }
      expect(problems().textContent).toContain('Seu pedido já foi registrado');
      expect(problems().textContent).toContain('Não pague novamente');
      expect(document.activeElement).toBe(problems());
      // É o caminho que o aviso indica.
      expect(problems().textContent).toContain('selecione "Voltar ao pedido"');
      expect(query('[data-testid=pending-notice] a').getAttribute('href')).toBe(
        `/quadro/pedido/${ORDER_ID}`,
      );

      // Quem insiste recebe o mesmo pedido de volta: a chave é a mesma.
      await fill({ ...CARD, ...BILLING });
      await pay();
      const again = sent();
      expect(keyOf(again)).toBe(keyOf(first));
      await accept(again, cardOrderJson);
      expect(url()).toBe(`/quadro/pedido/${ORDER_ID}`);
    });

    it('sair da tela apaga o cartão da memória, e a resposta atrasada não puxa de volta', async () => {
      await openFilled('credit_card');
      await pay();
      const request = sent();
      const fields = fixture.debugElement.query(By.directive(CardFields));
      const card = (fields.componentInstance as CardFields).card();
      expect(card.number().value()).toBe('4000 0000 0000 0002');
      await TestBed.inject(Router).navigateByUrl('/');
      await settle();
      expect(card().value()).toEqual(EMPTY_CARD);

      await accept(request, cardOrderJson);
      expect(url()).toBe('/');
      // O pedido existe: ao voltar ao quadro, o convidado é avisado.
      expect(TestBed.inject(QuadroSessionStore).orderId()).toBe(ORDER_ID);
    });
  });

  describe('campos com erro', () => {
    const CARD_FIELDS = ['card-number', 'card-holder', 'card-expiry', 'card-cvv'];
    const fieldOf = (testId: string): HTMLInputElement =>
      testId === 'accept-terms' ? termsBox() : control(testId);

    it.each([
      ['pix', ['full-name', 'cpf', 'phone', 'email', 'accept-terms']],
      [
        'credit_card',
        [
          ...['full-name', 'cpf', 'phone', 'email', ...CARD_FIELDS],
          ...['postal-code', 'address-number', 'accept-terms'],
        ],
      ],
    ] as const)(
      '%s vazio: o resumo recebe o foco e cada erro leva ao seu campo',
      async (method, fields) => {
        await open();
        await choose(method);
        await pay();
        http.expectNone(QUADRO_URL);
        expect(document.activeElement).toBe(problems());
        expect(problems().getAttribute('role')).toBe('alert');
        const messages = listed();
        expect(messages).toHaveLength(fields.length);
        for (const [index, testId] of fields.entries()) {
          const message = messages[index] ?? '';
          await clickText(message);
          const field = fieldOf(testId);
          expect(document.activeElement).toBe(field);
          expect(field.getAttribute('aria-invalid')).toBe('true');
          expect(described(field)).toContain(message);
        }
      },
    );

    it('trocar a forma de pagamento não abre o cartão já cheio de erros', async () => {
      const cardAndBilling = [...CARD_FIELDS, 'postal-code', 'address-number'];
      await open();
      await pay();
      await choose('credit_card');
      expect(has('[data-testid=problems]')).toBe(false);
      for (const testId of cardAndBilling) {
        expect(control(testId).getAttribute('aria-invalid')).toBe('false');
      }

      // Mesmo depois de tentar pagar com cartão vazio, voltar para ele começa limpo.
      await pay();
      expect(control('card-number').getAttribute('aria-invalid')).toBe('true');
      expect(control('postal-code').getAttribute('aria-invalid')).toBe('true');
      await choose('pix');
      await choose('credit_card');
      expect(has('[data-testid=problems]')).toBe(false);
      for (const testId of cardAndBilling) {
        expect(control(testId).getAttribute('aria-invalid')).toBe('false');
      }
    });

    it('voltar para alterar valor ou nome limpa o resumo de erros anterior', async () => {
      await open();
      await pay();
      expect(has('[data-testid=problems]')).toBe(true);
      await goBack();
      await continueWith('120');
      expect(has('[data-testid=problems]')).toBe(false);
    });

    it.each([
      ['payer.full_name', 'pix', 'full-name'],
      ['payer.cpf', 'pix', 'cpf'],
      ['payer.phone', 'pix', 'phone'],
      ['payer.email', 'pix', 'email'],
      ['payment.card.number', 'credit_card', 'card-number'],
      ['payment.card.holder_name', 'credit_card', 'card-holder'],
      ['payment.card.expiry_year', 'credit_card', 'card-expiry'],
      ['payment.card', 'credit_card', 'card-expiry'],
      ['payment.card.cvv', 'credit_card', 'card-cvv'],
      ['payment.billing.postal_code', 'credit_card', 'postal-code'],
      ['payment.billing.address_number', 'credit_card', 'address-number'],
    ] as const)(
      'o servidor recusa %s no %s: o erro vai para o campo e some ao editar',
      async (field, method, testId) => {
        await openFilled(method);
        await pay();
        await refuse(sent(), 'validation', 422, {
          errors: [{ field, message: 'Valor recusado.' }],
        });
        expect(control(testId).getAttribute('aria-invalid')).toBe('true');
        expect(described(control(testId))).toContain('Valor recusado.');
        expect(document.activeElement).toBe(problems());
        expect(listed()).toEqual(['Valor recusado.']);
        // O campo já explica tudo: nenhum outro aviso por cima.
        expect(
          Array.from(problems().querySelectorAll('h3'), ({ textContent }) => textContent),
        ).toEqual(['Revise os campos antes de continuar']);
        await clickText('Valor recusado.');
        expect(document.activeElement).toBe(control(testId));

        // Nada foi cobrado nem ficou em dúvida, e o erro não trava o próximo envio.
        expect(unresolved()).toBe(false);
        const { value } = control(testId);
        await fill({ [testId]: '' });
        await fill({ [testId]: value });
        expect(control(testId).getAttribute('aria-invalid')).toBe('false');
        await pay();
        await accept(sent());
      },
    );

    it('um dado do cartão recusado pelo servidor não trava o Pix', async () => {
      await openFilled('credit_card');
      await pay();
      await refuse(sent(), 'validation', 422, {
        errors: [{ field: 'payment.card.number', message: 'Número de cartão inválido.' }],
      });
      await choose('pix');
      expect(has('[data-testid=problems]')).toBe(false);
      await pay();
      const pix = sent();
      expect(bodyOf(pix)['payment']).toEqual({ method: 'pix' });
      await accept(pix);
    });

    it.each([
      ['validation', 'frame_name', 'Revise o preenchimento e tente novamente.'],
      ['installments-invalid', 'payment.installments', 'Selecione um número menor'],
    ])(
      '%s em %s, que não tem campo aqui: aviso geral, sem travar o reenvio',
      async (slug, field, own) => {
        await openFilled('credit_card');
        await pay();
        const detail = 'Texto do servidor.';
        await refuse(sent(), slug, 422, { errors: [{ field, message: detail }], detail });
        expect(problems().textContent).toContain(own);
        expect(problems().textContent).toContain('Este envio não foi cobrado.');
        expect(problems().textContent).not.toContain(detail);
        expect(problems().textContent).not.toContain('Revise os campos');
        expect(document.activeElement).toBe(problems());
        await pay();
        await accept(sent());
      },
    );

    it('com um erro em campo e outro fora deles, mostra os dois', async () => {
      await openFilled();
      await pay();
      await refuse(sent(), 'validation', 422, {
        errors: [
          { field: 'payer.cpf', message: 'CPF inválido.' },
          { field: 'frame_name', message: 'Use no máximo 60 caracteres.' },
        ],
      });
      expect(problems().textContent).toContain('Alguns dados não foram aceitos.');
      expect(listed()).toEqual(['CPF inválido.']);
      expect(described(control('cpf'))).toContain('CPF inválido.');
    });
  });

  describe('envio recusado', () => {
    it.each([
      ['payment-unavailable', 503, 'O pagamento não foi concluído'],
      ['rate-limited', 429, 'Muitas tentativas em pouco tempo'],
    ])(
      '%s sem cobrar: o cartão fica preenchido e o Pix sai com chave nova',
      async (slug, status, title) => {
        await openFilled('credit_card');
        await pay();
        const card = sent();
        await refuse(card, slug, status, { not_charged: true });
        expect(problems().textContent).toContain(title);
        expect(problems().textContent).toContain(
          'Nada foi cobrado. O valor e o nome para o quadro',
        );
        expect(problems().textContent).toContain('ou pague com Pix.');
        expect(problems().textContent).not.toContain('não cobra duas vezes');
        expect(document.activeElement).toBe(problems());
        expect(control('card-number').value).toBe('4000 0000 0000 0002');
        expect(unresolved()).toBe(false);

        await clickText('Trocar para Pix');
        expect(has('[data-testid=unresolved]')).toBe(false);
        await pay();
        const pix = sent();
        expect(bodyOf(pix)['payment']).toEqual({ method: 'pix' });
        expect(keyOf(pix)).not.toBe(keyOf(card));
        await accept(pix);
      },
    );

    it('muitas tentativas: diz quanto esperar', async () => {
      await openFilled();
      await pay();
      await refuse(sent(), 'rate-limited', 429, { not_charged: true }, { 'Retry-After': '90' });
      expect(problems().textContent).toContain('Aguarde 2 minutos e tente novamente.');
      // Já está no Pix: não há outra forma a oferecer.
      expect(problems().textContent).not.toMatch(/pague com Pix|Trocar para Pix/);
    });

    it('documentos novos: desmarca o aceite, oferece recarregar e o próximo envio é outro', async () => {
      await openFilled();
      await pay();
      const first = sent();
      await refuse(first, 'privacy-outdated', 422, { not_charged: true });
      expect(problems().textContent).toContain('foram atualizados');
      expect(problems().textContent).toContain('Recarregue para ler e aceitar a versão atual.');
      expect(problems().textContent).toContain(
        'O valor, o nome para o quadro e os dados de pagamento precisam ser preenchidos novamente.',
      );
      expect(problems().textContent).toContain('Este envio não foi cobrado.');
      expect(problems().textContent).not.toContain('Revise os campos');
      expect(termsBox().checked).toBe(false);
      expect(termsBox().getAttribute('aria-invalid')).toBe('false');
      expect(unresolved()).toBe(false);

      const reload = vi.fn();
      vi.stubGlobal('location', { reload });
      await clickText('Recarregar a página');
      expect(reload).toHaveBeenCalledOnce();

      await pay();
      http.expectNone(QUADRO_URL);
      await acceptTerms();
      await pay();
      const second = sent();
      expect(keyOf(second)).not.toBe(keyOf(first));
      await accept(second);
    });

    it.each([
      ['below-floor', 'O valor está abaixo do mínimo aceito para pagamento.'],
      ['above-limit', 'O valor está acima do máximo aceito por pedido.'],
    ])('%s: diz onde corrigir, e o valor corrigido vai em outro pedido', async (slug, reason) => {
      await openFilled();
      await pay();
      const first = sent();
      await refuse(first, slug, 422);
      expect(problems().textContent).toContain(
        `${reason} Selecione "Voltar e alterar valor/nome".`,
      );
      expect(problems().textContent).toContain('Este envio não foi cobrado.');
      expect(unresolved()).toBe(false);

      await goBack();
      expect(control('quadro-amount').value).toBe('100,00');
      expect(control('quadro-name').value).toBe(NAME);
      await continueWith('80');
      expect(has('[data-testid=problems]')).toBe(false);
      await pay();
      const second = sent();
      expect(bodyOf(second)).toMatchObject({ amount: '80.00', frame_name: NAME });
      expect(keyOf(second)).not.toBe(keyOf(first));
      await accept(second);
    });
  });

  describe('tentativa sem resposta', () => {
    it('sem rede: explica, leva o foco ao aviso e o mesmo envio reusa a chave', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      expect(problems().textContent).toContain('Não recebemos a confirmação do envio');
      expect(problems().textContent).toContain('Confira sua conexão com a internet');
      expect(problems().textContent).toContain('o sistema não cobra duas vezes');
      expect(problems().textContent).not.toContain('Nada foi cobrado');
      expect(document.activeElement).toBe(problems());

      await pay();
      const second = sent();
      expect(keyOf(second)).toBe(keyOf(first));
      expect(bodyOf(second)).toEqual(bodyOf(first));
      await accept(second);
      expect(unresolved()).toBe(false);
    });

    it.each([
      ['payment-unavailable', 503],
      ['rate-limited', 429],
      ['internal', 500],
    ])('%s sem not_charged é dúvida: a chave fica, mude o que mudar', async (slug, status) => {
      await openFilled('credit_card');
      await pay();
      const first = sent();
      await refuse(first, slug, status);
      expect(problems().textContent).toContain('Não foi possível confirmar se este envio foi');
      expect(problems().textContent).toContain('não cobra duas vezes');
      expect(problems().textContent).not.toMatch(/Nada foi cobrado|Trocar para Pix/);

      await choose('pix');
      expect(text('[data-testid=unresolved]')).toContain('Ela pode ter sido cobrada.');
      await pay();
      const pix = sent();
      expect(has('[data-testid=unresolved]')).toBe(false);
      expect(keyOf(pix)).toBe(keyOf(first));
      await accept(pix);
    });

    it('conteúdo novo é barrado com um aviso; só a escolha explícita paga de novo', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      await goBack();
      await continueWith('100', 'Outro Nome');
      expect(has('[data-testid=problems]')).toBe(false);
      expect(text('[data-testid=unresolved]')).toContain('não cobra duas vezes');
      expect(unresolved()).toBe(true);
      await pay();
      const second = sent();
      expect(bodyOf(second)['frame_name']).toBe('Outro Nome');
      expect(keyOf(second)).toBe(keyOf(first));
      await refuse(second, 'idempotency-conflict', 409);
      expect(problems().textContent).toContain('Uma tentativa anterior pode ter sido cobrada');
      expect(problems().textContent).toContain('Confira o aplicativo do seu banco');
      expect(problems().textContent).toContain(
        'informe os mesmos dados, o mesmo valor, o mesmo nome para o quadro e a mesma forma de pagamento',
      );
      expect(problems().textContent).toContain(
        'Faça um novo pagamento somente se tiver certeza de que a tentativa anterior não foi cobrada.',
      );
      expect(document.activeElement).toBe(problems());

      // Insistir no botão de pagar não é escolher: continua barrado.
      await pay();
      const third = sent();
      expect(keyOf(third)).toBe(keyOf(first));
      await refuse(third, 'idempotency-conflict', 409);

      await clickText('Fazer novo pagamento mesmo assim');
      const fourth = sent();
      expect(keyOf(fourth)).toMatch(UUID);
      expect(keyOf(fourth)).not.toBe(keyOf(first));
      expect(bodyOf(fourth)).toEqual(bodyOf(second));
      await accept(fourth);
      expect(unresolved()).toBe(false);
    });

    it('depois do aviso, os dados de antes recuperam o pedido com a mesma chave', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      await goBack();
      await continueWith('120');
      await pay();
      await refuse(sent(), 'idempotency-conflict', 409);
      await goBack();
      await continueWith('100');
      expect(has('[data-testid=problems]')).toBe(false);
      expect(has('[data-testid=pay-anyway]')).toBe(false);
      expect(text('[data-testid=unresolved]')).toContain('Ela pode ter sido cobrada.');
      await pay();
      const recovered = sent();
      expect(keyOf(recovered)).toBe(keyOf(first));
      expect(bodyOf(recovered)).toEqual(bodyOf(first));
      await accept(recovered);
    });

    it('pagar mesmo assim com um campo inválido não abre mão da chave', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      await fill({ 'full-name': 'Maria Alterada' });
      await pay();
      await refuse(sent(), 'idempotency-conflict', 409);
      await fill({ cpf: '' });
      await clickText('Fazer novo pagamento mesmo assim');
      http.expectNone(QUADRO_URL);
      expect(unresolved()).toBe(true);
      await fill({ cpf: PAYER.cpf });
      await pay();
      const next = sent();
      expect(keyOf(next)).toBe(keyOf(first));
      await accept(next);
    });

    it('uma recusa de campo no meio não faz esquecer a dúvida', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      await fill({ email: 'maria@example.co' });
      await pay();
      await refuse(sent(), 'validation', 422, {
        errors: [{ field: 'payer.email', message: 'E-mail inválido.' }],
      });
      expect(unresolved()).toBe(true);
      await fill({ email: PAYER.email });
      await pay();
      const last = sent();
      expect(keyOf(last)).toBe(keyOf(first));
      expect(bodyOf(last)).toEqual(bodyOf(first));
      await accept(last);
    });

    it('recarregar a página: volta ao valor, avisa no pagamento e repete a chave', async () => {
      await openFilled();
      await pay();
      const first = await loseAnswer();
      // Só a chave: nem valor, nem nome, nem dado de quem paga.
      expect(stored()).toEqual({
        [QUADRO_ATTEMPT_KEY]: JSON.stringify({ version: '1', key: keyOf(first) }),
      });

      expect(url()).toBe('/quadro#pagamento');
      TestBed.resetTestingModule();
      configure();
      (await visit('/quadro#pagamento')).flush(catalogJson);
      await settle();
      expect(has('[data-testid=payment-section]')).toBe(false);
      expect(control('quadro-amount').value).toBe('');
      expect(control('quadro-name').value).toBe('');

      await continueWith('100', NAME);
      expect(text('[data-testid=unresolved]')).toContain('Ela pode ter sido cobrada.');
      expect(text('[data-testid=unresolved]')).toContain(
        'Se você enviar os mesmos dados, valor, nome para o quadro e forma de pagamento, o pedido anterior será reconhecido',
      );
      expect(control('cpf').value).toBe('');
      await fillAll();
      await pay();
      const second = sent();
      expect(keyOf(second)).toBe(keyOf(first));
      expect(bodyOf(second)).toEqual(bodyOf(first));
      await accept(second);
    });

    it('o que muda enquanto o envio está no ar já é do próximo presente', async () => {
      await openFilled();
      await pay();
      const request = sent();
      await goBack();
      await fill({ 'quadro-name': 'Primo Beto' });
      await accept(request);
      expect(url()).toBe(`/quadro/pedido/${ORDER_ID}`);

      const session = TestBed.inject(QuadroSessionStore);
      expect(session.settle({ id: ORDER_ID, status: 'paid' })).toBe(true);
      expect(session.draft()).toEqual({ amount: '100,00', frameName: 'Primo Beto' });
    });
  });

  describe('um envio de cada vez', () => {
    it('clique duplo ou Enter com o envio no ar mandam um pedido só', async () => {
      await openFilled();
      const button = query('[data-testid=pay]');
      button.click();
      button.click();
      await settle();
      expect(button.getAttribute('aria-busy')).toBe('true');
      expect(text('.confirm')).toContain('Processando. Não feche esta página.');
      query('#quadro-checkout').dispatchEvent(new Event('submit', { cancelable: true }));
      await pay();
      await accept(sent());
    });

    it('clique duplo em pagar mesmo assim também: cada envio dele teria uma chave nova', async () => {
      await openFilled();
      await pay();
      await loseAnswer();
      await pay();
      await refuse(sent(), 'idempotency-conflict', 409);
      const button = query('[data-testid=pay-anyway]');
      button.click();
      button.click();
      await settle();
      await accept(sent());
    });

    const leave = (): boolean => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };

    it('segura a saída da página só enquanto o envio está no ar', async () => {
      await openFilled();
      expect(leave()).toBe(false);
      await pay();
      expect(leave()).toBe(true);
      // Sem resposta, a chave guardada já protege: não é preciso prender ninguém.
      await loseAnswer();
      expect(leave()).toBe(false);

      // Pedido aceito: se a tela dele precisar abrir por inteiro, ninguém pergunta se quer sair.
      let opened: (done: boolean) => void = () => undefined;
      vi.spyOn(TestBed.inject(Router), 'navigate').mockReturnValueOnce(
        new Promise((resolve) => {
          opened = resolve;
        }),
      );
      await pay();
      await accept(sent());
      expect(leave()).toBe(false);
      opened(true);
      await settle();
    });

    it('sem armazenamento, a dúvida fica só na memória: sair avisa até ela acabar', async () => {
      vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
        throw new DOMException('Cheio', 'QuotaExceededError');
      });
      await openFilled();
      expect(leave()).toBe(false);
      await pay();
      const first = await loseAnswer();
      expect(leave()).toBe(true);
      await pay();
      const second = sent();
      expect(keyOf(second)).toBe(keyOf(first));
      await refuse(second, 'payment-unavailable', 503, { not_charged: true });
      expect(leave()).toBe(false);
    });
  });

  it('a Mochila, o pedido e a tentativa da lojinha não são lidos nem mudam', async () => {
    const shopKey = '11111111-2222-4333-8444-555555555555';
    const shop: Readonly<Record<string, string>> = {
      [MOCHILA_STORAGE_KEY]:
        '{"version":"1","lines":[{"item_id":"sofa-soneca","amount_cents":32000}]}',
      [ACTIVE_ORDER_STORAGE_KEY]: `{"version":"1","order_id":"${shopKey}"}`,
      [ATTEMPT_STORAGE_KEY]: `{"version":"1","key":"${shopKey}"}`,
    };
    for (const [key, value] of Object.entries(shop)) {
      localStorage.setItem(key, value);
    }
    const read = vi.spyOn(Storage.prototype, 'getItem');
    await openFilled();
    // A dúvida da lojinha não é a do quadro.
    expect(has('[data-testid=unresolved]')).toBe(false);
    await pay();
    expect(keyOf(await loseAnswer())).not.toBe(shopKey);
    await pay();
    await accept(sent());

    const keysRead = read.mock.calls.map(([key]) => key);
    expect(keysRead).toContain(QUADRO_ATTEMPT_KEY);
    expect(keysRead.filter((key) => key in shop)).toEqual([]);
    expect(stored()).toMatchObject(shop);
  });

  describe('tom sério', () => {
    const section = (): string => text('[data-testid=payment-section]');

    it('na página inteira: vazia, com erros, preenchida, enviando e sem resposta', async () => {
      await open('100', '');
      // A zoeira do primeiro passo fica nele.
      expect(has('[data-testid=reaction]')).toBe(false);
      expectSerious(tidy(root.textContent));
      for (const method of ['pix', 'credit_card'] as const) {
        await choose(method);
        expectSerious(section());
        // Tudo em branco, e depois tudo fora do formato.
        await pay();
        expectSerious(section());
        await fill({
          'full-name': 'x'.repeat(120),
          cpf: '11111111111',
          phone: '111',
          email: 'invalido',
        });
        if (method === 'credit_card') {
          await fill({
            'card-number': '4000000000000001',
            'card-holder': 'x'.repeat(120),
            'card-expiry': '1399',
            'card-cvv': '12',
            'postal-code': '123',
            'address-number': 'x'.repeat(20),
          });
        }
        await pay();
        expect(problems().textContent).toContain('CPF inválido.');
        expectSerious(section());
      }

      await fill({ 'card-expiry': '0120' });
      expect(described(control('card-expiry'))).toContain('Este cartão está vencido.');
      expectSerious(section());
      await fillAll('credit_card');
      await chooseInstallments(3);
      expect(text('#parcelas-dica')).not.toBe('');
      expectSerious(section());
      await pay();
      expect(section()).toContain('Processando.');
      expectSerious(section());
      await loseAnswer();
      expectSerious(section());
      await choose('pix');
      expect(has('[data-testid=unresolved]')).toBe(true);
      expectSerious(section());

      vi.spyOn(TestBed.inject(Router), 'navigate').mockRejectedValueOnce(new Error('chunk'));
      await pay();
      await accept(sent());
      expect(has('[data-testid=pending-notice]')).toBe(true);
      expectSerious(tidy(root.textContent));
    });

    it.each([
      ['payment-declined', 402],
      ['idempotency-conflict', 409],
      ['idempotency-key-missing', 400],
      ['payload-too-large', 413],
      ['validation', 422],
      ['privacy-outdated', 422],
      ['below-floor', 422],
      ['above-limit', 422],
      ['installments-invalid', 422],
      ['rate-limited', 429],
      ['internal', 500],
      ['payment-unavailable', 503],
    ])(
      '%s: texto próprio, que diz se houve cobrança, nunca o do servidor',
      async (slug, status) => {
        await open();
        const detail = 'Calma, treinador! O caixa da lojinha fugiu com a Mochila.';
        for (const method of ['pix', 'credit_card'] as const) {
          for (const extra of [{}, { not_charged: true }]) {
            await fillAll(method);
            await pay();
            const errors = [{ field: 'payment', message: detail }];
            await refuse(sent(), slug, status, { ...extra, detail, errors });
            expect(problems().textContent).toMatch(/cobrad[ao]/);
            expect(problems().textContent).not.toContain(detail);
            expectSerious(section());
          }
        }
      },
    );
  });
});
