import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';

import { provideAudio } from '../../core/audio/provide-audio';
import { ORDER_ID, problemJson } from '../../testing/fixtures';
import { jokesIn } from '../../testing/serious-text';
import { Refund } from './refund';

const URL = '/api/refund-requests';
const REQUESTED_AT = '2027-06-01T15:00:00Z';

describe('pedido de devolução', () => {
  let fixture: ComponentFixture<Refund>;
  let root: HTMLElement;
  let http: HttpTestingController;

  async function open(fragment: string | null = null): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideAudio(),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Refund);
    root = fixture.nativeElement as HTMLElement;
    document.body.append(root);
    await fixture.whenStable();
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function control(name: string): HTMLInputElement | HTMLTextAreaElement {
    const found = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(
      `[data-testid=refund-${name}] :is(input, textarea)`,
    );
    if (!found) {
      throw new Error(`Não achei o campo ${name}`);
    }
    return found;
  }

  function fill(name: string, value: string): void {
    const field = control(name);
    field.value = value;
    field.dispatchEvent(new Event('input'));
  }

  const reason = (id: string): HTMLInputElement | null =>
    root.querySelector(`input[type=radio][value=${id}]`);

  async function send(): Promise<void> {
    root.querySelector<HTMLButtonElement>('button[type=submit]')?.click();
    await settle();
  }

  async function fillAll(): Promise<void> {
    fill('order', ` ${ORDER_ID} `);
    fill('email', ' maria@example.com ');
    reason('wrong_amount')?.click();
    await fixture.whenStable();
  }

  async function answer(body: object, status = 200): Promise<void> {
    http.expectOne(URL).flush(body, { status, statusText: String(status) });
    await settle();
  }

  const title = (): string => root.querySelector('h1')?.textContent.trim() ?? '';

  afterEach(() => {
    http.verify();
    root.remove();
  });

  it('avisa antes do envio que o estorno no cartão é automático e definitivo', async () => {
    await open();
    expect(root.textContent).toMatch(/automático e não pode ser desfeito/);
    expect(root.textContent).toMatch(/há mais de 90 dias/);
    expect(root.textContent).toMatch(/dois cartões, cada um recebe de volta o seu valor/);
    expect(root.textContent).toMatch(
      /Pix Automático\?.*cancelar os próximos débitos automáticos diretamente no aplicativo do seu banco/s,
    );
    // No Pix Automático só voltam as parcelas pagas, e as mais antigas podem passar dos 90 dias.
    expect(root.textContent).not.toContain('valor inteiro do pedido');
    expect(root.textContent).toMatch(
      /Pix Automático\?.*parcelas pagas.*há mais de 90 dias.*boleto\?/s,
    );
    expect(root.textContent).toMatch(
      /boleto\?.*em uma página do Asaas, que também pode pedir um documento/s,
    );
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it.each([
    [ORDER_ID, ORDER_ID],
    ['<img src=x>', ''],
    [null, ''],
  ])('código no endereço %s: preenche só se for um código', async (fragment, expected) => {
    await open(fragment);
    expect(control('order').value).toBe(expected);
  });

  it('sem preencher, mostra os erros, leva ao primeiro e não envia', async () => {
    await open();
    await send();
    expect(root.textContent).toContain('Informe o código do pedido');
    expect(root.textContent).toContain('Informe o e-mail usado no pagamento');
    expect(root.textContent).toContain('Escolha o motivo da devolução');
    expect(document.activeElement).toBe(control('order'));

    fill('order', '123');
    fill('email', 'maria');
    fill('comment', 'a'.repeat(501));
    await send();
    expect(root.textContent).toContain('Código inválido');
    expect(root.textContent).toContain('E-mail inválido');
    expect(root.textContent).toContain('Use no máximo 500 caracteres.');

    fill('order', ORDER_ID);
    fill('email', 'maria@example.com');
    await send();
    expect(document.activeElement).toBe(reason('duplicate'));
  });

  it.each([
    ['pix', 'awaiting_couple', 'Pedido de devolução recebido', '16/06/2027'],
    ['credit_card', 'in_progress', 'Estorno em andamento', 'automático'],
    ['pix', 'closed', 'Pedido de devolução encerrado', 'sem devolver'],
    ['pix', 'done', 'Valor devolvido', 'mesmo meio de pagamento'],
    ['credit_card', 'done', 'Valor devolvido', 'aparece na fatura'],
    ['boleto', 'awaiting_couple', 'Pedido de devolução recebido', 'em uma página do Asaas'],
    ['boleto', 'done', 'Valor devolvido', 'para a conta que você informou'],
    ['two_cards', 'in_progress', 'Estorno em andamento', 'nos dois cartões é automático'],
    ['two_cards', 'done', 'Valor devolvido', 'no próprio cartão'],
    [
      'pix_automatic',
      'awaiting_couple',
      'Pedido de devolução recebido',
      'cancelar os próximos débitos automáticos diretamente no aplicativo do seu banco',
    ],
    [
      'pix_automatic',
      'done',
      'Valor devolvido',
      'O valor pago por Pix Automático voltou para a conta que fez o pagamento.',
    ],
  ])('%s, %s: envia e mostra a situação', async (method, state, heading, text) => {
    await open();
    await fillAll();
    fill('comment', '  ');
    await send();
    const request = http.expectOne(URL);
    expect(request.request.body).toEqual({
      order_id: ORDER_ID,
      email: 'maria@example.com',
      reason: 'wrong_amount',
      comment: null,
    });
    request.flush({ method, refund: { state, requested_at: REQUESTED_AT } });
    await settle();
    expect(title()).toBe(heading);
    expect(root.querySelector('[data-testid=refund-answer]')?.textContent).toContain(text);
    expect(root.querySelector('form')).toBeNull();
    expect(document.activeElement).toBe(root.querySelector('h1'));
    expect(jokesIn(root.textContent)).toEqual([]);
  });

  it.each([
    ['not-found', 404, true],
    ['refund-unavailable', 409, true],
    ['rate-limited', 429, false],
  ])(
    '%s: mostra o motivo, guarda o que foi digitado e deixa repetir',
    async (slug, status, help) => {
      await open();
      await fillAll();
      await send();
      await answer(problemJson(slug, status), status);
      const problem = root.querySelector('[data-testid=refund-problem]');
      expect(problem?.textContent).toContain(`Detalhe de ${slug}.`);
      expect(problem?.textContent.includes('Se precisar de ajuda')).toBe(help);
      expect(document.activeElement).toBe(problem);
      expect(control('email').value).toContain('maria@example.com');

      await send();
      expect(root.querySelector('[data-testid=refund-problem]')).toBeNull();
      await answer({
        method: 'pix',
        refund: { state: 'awaiting_couple', requested_at: REQUESTED_AT },
      });
      expect(title()).toBe('Pedido de devolução recebido');
    },
  );

  it('erro do servidor em um campo aparece no campo', async () => {
    await open();
    await fillAll();
    fill('comment', 'oi');
    await send();
    const errors = [{ field: 'comment', message: 'Comentário recusado.' }];
    await answer(problemJson('validation', 422, { errors }), 422);
    expect(root.querySelector('[data-testid=refund-comment]')?.textContent).toContain(
      'Comentário recusado.',
    );
    expect(root.querySelector('[data-testid=refund-problem]')).toBeNull();
    expect(document.activeElement).toBe(control('comment'));
  });

  it('erro sem campo conhecido vira aviso', async () => {
    await open();
    await fillAll();
    await send();
    const errors = [{ field: 'outro', message: 'x' }];
    await answer(problemJson('validation', 422, { errors }), 422);
    expect(root.querySelector('[data-testid=refund-problem]')).not.toBeNull();
  });
});
