import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';

import { type OrderView, orderViewDecoder, type QuadroOrderRequest } from '../../core/api/models';
import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { cents } from '../../core/money/money';
import { ORDER_ID, quadroOrderJson } from '../../testing/fixtures';
import { jokesIn } from '../../testing/serious-text';
import { QuadroSouvenir } from './quadro-canvas-export';
import { QuadroCelebration } from './quadro-celebration';
import { QUADRO_ORDER_KEY, QuadroAttemptStore, QuadroSessionStore } from './quadro-session.store';
import { FakeSouvenirStudio } from './testing/fake-souvenir-canvas';

@Component({ template: '' })
class Blank {}

const OTHER_ORDER_ID = '0198a5b2-1111-7000-8000-000000000002';
const DRAFT = { amount: '100,00', frameName: 'Tio Carlos e Tia Ana' };
const REQUEST: QuadroOrderRequest = {
  amount: cents(10_000),
  frame_name: DRAFT.frameName,
  privacy_version: '2027-01-01',
  payer: {
    full_name: 'Maria Convidada',
    cpf: '52998224725',
    email: 'maria@example.com',
    phone: '11999998888',
  },
  payment: { method: 'pix' },
};

function paidOrder(changes: object = {}): OrderView {
  const paid = { status: 'paid', pix: null, paid_at: '2027-01-01T00:05:00Z' };
  return orderViewDecoder({ ...quadroOrderJson, ...paid, ...changes }, '');
}

describe('festa do pagamento confirmado', () => {
  let fixture: ComponentFixture<QuadroCelebration>;
  let root: HTMLElement;
  let http: HttpTestingController;

  async function open(order: OrderView, fresh = false): Promise<void> {
    fixture = TestBed.createComponent(QuadroCelebration);
    fixture.componentRef.setInput('order', order);
    fixture.componentRef.setInput('fresh', fresh);
    root = fixture.nativeElement as HTMLElement;
    document.body.append(root);
    await fixture.whenStable();
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function control(text: string): HTMLElement {
    const found = Array.from(root.querySelectorAll<HTMLElement>('button, a')).find((element) =>
      element.textContent.includes(text),
    );
    if (!found) {
      throw new Error(`Não achei "${text}"`);
    }
    return found;
  }

  const textOf = (selector: string): string =>
    root.querySelector(selector)?.textContent.replace(/\s+/g, ' ').trim() ?? '';
  const giantLines = (): readonly string[] =>
    Array.from(root.querySelectorAll('[data-testid=giant-name] .line'), (line) => line.textContent);

  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('scrollTo', vi.fn());
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([{ path: '**', component: Blank }]),
        { provide: AudioService, useExisting: SilentAudio },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    fixture.destroy();
    http.verify();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('com nome: gigante no quadro, com o selo, e lido inteiro pelo leitor de tela', async () => {
    await open(paidOrder({ frame_name: 'João e Maria / Família Silva' }));
    expect(textOf('h1')).toBe('Pagamento confirmado! Você está no quadro!');
    expect(giantLines().join(' ')).toBe('João e Maria / Família Silva');
    expect(textOf('[data-testid=seal]')).toBe('Confirmado');
    expect(textOf('app-quadro-preview .sr-only')).toContain('João e Maria / Família Silva');
    expect(root.textContent).toContain('É assim, gigante, que o seu nome vai para a parede');
  });

  it('sem nome: título genérico, com o selo, e nenhuma promessa sobre um nome', async () => {
    await open(paidOrder({ frame_name: null }));
    expect(giantLines().join(' ')).toBe('APOIADOR(A) OFICIAL');
    expect(textOf('[data-testid=seal]')).toBe('Confirmado');
    expect(root.textContent).toContain('O seu lugar na parede da nossa casa está garantido.');
    expect(root.textContent).not.toMatch(/seu nome/i);
  });

  it('nome com cara de HTML aparece como foi escrito', async () => {
    const frame_name = '<img src=x onerror=alert(1)>';
    await open(paidOrder({ frame_name }));
    expect(giantLines().join('').replaceAll(' ', '')).toBe(frame_name.replaceAll(' ', ''));
    expect(root.querySelector('img')).toBeNull();
  });

  it.each([
    ['pix', 1, 'Valor: R$ 100,00, pago com Pix. O recibo é enviado para o seu e-mail.'],
    ['credit_card', 1, 'Valor: R$ 100,00, pago no cartão de crédito. O recibo'],
    ['credit_card', 3, 'Valor: R$ 100,00, pago no cartão de crédito em 3x sem juros. O recibo'],
  ])('%s em %dx: valor e forma de pagamento em texto claro', async (method, times, text) => {
    await open(paidOrder({ method, installments: times }));
    const receipt = textOf('pm-pixel-frame');
    expect(receipt).toContain('Pagamento confirmado');
    expect(receipt).toContain(text);
    expect(jokesIn(receipt)).toEqual([]);
  });

  it('leva ao pedido de devolução já com o código', async () => {
    await open(paidOrder());
    expect(control('Pedir devolução').getAttribute('href')).toBe(`/devolucao#${ORDER_ID}`);
    expect(root.querySelector('[data-testid=refund-notice]')).toBeNull();
  });

  it('devolução já pedida: mostra a situação no lugar do link', async () => {
    const refund = { state: 'awaiting_couple', requested_at: '2027-06-01T15:00:00Z' };
    await open(paidOrder({ refund }));
    const notice = textOf('[data-testid=refund-notice]');
    expect(notice).toContain('Pedido de devolução recebido');
    expect(notice).toContain('John e Laila respondem por e-mail até');
    expect(jokesIn(notice)).toEqual([]);
    expect(root.textContent).not.toContain('Pedir devolução');
  });

  it('convida para a história do casal', async () => {
    await open(paidOrder());
    expect(control('Não conhece nossa história?').getAttribute('href')).toBe('/');
  });

  describe('chegada', () => {
    async function arrive(fresh: boolean, navigated = false): Promise<object> {
      TestBed.inject(Router).navigated = navigated;
      const play = vi.spyOn(TestBed.inject(SilentAudio), 'play');
      await open(paidOrder(), fresh);
      return {
        focused: document.activeElement === root.querySelector('h1'),
        sounds: play.mock.calls.flat(),
        confetti: root.querySelectorAll('pm-pixel-burst i').length > 0,
        scrolls: vi.mocked(window.scrollTo).mock.calls.flat(),
      };
    }

    it('na primeira vez: foco no título, no alto da página, com som e chuva de pixels', async () => {
      const party = { focused: true, sounds: ['level-up'], confetti: true, scrolls: [{ top: 0 }] };
      expect(await arrive(true)).toEqual(party);
    });

    it('na revisita não repete a festa nem mexe no foco e na rolagem', async () => {
      const quiet = { focused: false, sounds: [], confetti: false, scrolls: [] };
      expect(await arrive(false)).toEqual(quiet);
    });

    it('na revisita por um link do site, só leva o foco, que sumiu com o link', async () => {
      const quiet = { focused: true, sounds: [], confetti: false, scrolls: [] };
      expect(await arrive(false, true)).toEqual(quiet);
    });
  });

  describe('lembrança', () => {
    const save = (): HTMLElement => control('Baixar lembrança do quadro');

    it('enquanto gera a imagem não aceita outro clique, e depois aceita', async () => {
      const drawing = Promise.withResolvers<undefined>();
      const download = vi
        .spyOn(TestBed.inject(QuadroSouvenir), 'download')
        .mockReturnValue(drawing.promise);
      await open(paidOrder());
      // Dois toques seguidos: o segundo chega antes de a tela mostrar que está ocupada.
      save().click();
      save().click();
      await settle();
      expect(save().getAttribute('aria-busy')).toBe('true');
      save().click();
      expect(download).toHaveBeenCalledExactlyOnceWith('Tio Carlos e Tia Ana');

      drawing.resolve(undefined);
      await settle();
      expect(save().getAttribute('aria-busy')).toBeNull();
      expect(root.querySelector('[role=alert]')).toBeNull();
      save().click();
      expect(download).toHaveBeenCalledTimes(2);
    });

    it('se a imagem falhar, sugere a captura de tela, e tentar de novo limpa o aviso', async () => {
      const download = vi
        .spyOn(TestBed.inject(QuadroSouvenir), 'download')
        .mockRejectedValueOnce(new Error('sem canvas'))
        .mockResolvedValueOnce();
      await open(paidOrder());
      save().click();
      await settle();
      expect(textOf('[role=alert]')).toBe(
        'Este navegador não conseguiu gerar a imagem. Uma captura de tela também serve de lembrança.',
      );
      expect(save().getAttribute('aria-busy')).toBeNull();

      save().click();
      await settle();
      expect(download).toHaveBeenCalledTimes(2);
      expect(root.querySelector('[role=alert]')).toBeNull();
    });

    it.each(['João e Maria / Família Silva', null])(
      'a imagem baixada repete as linhas do quadro da tela (%s)',
      async (frame_name) => {
        const studio = new FakeSouvenirStudio();
        studio.install();
        onTestFinished(() => {
          studio.uninstall();
        });
        await open(paidOrder({ frame_name }));
        save().click();
        await settle();
        const [download] = studio.downloads;
        expect(download?.file).toBe('quadro-john-e-laila.png');
        const painted = download?.picture?.brush.texts.map(({ text }) => text);
        expect(giantLines().length).toBeGreaterThan(1);
        expect(painted).toEqual(expect.arrayContaining([...giantLines()]));
      },
    );
  });

  describe('"Fazer outro presente"', () => {
    it('volta ao quadro em branco, e um envio idêntico vira outro pedido', async () => {
      const session = TestBed.inject(QuadroSessionStore);
      const attempts = TestBed.inject(QuadroAttemptStore);
      session.amount.set(DRAFT.amount);
      session.frameName.set(DRAFT.frameName);
      session.track(ORDER_ID, DRAFT);
      const first = attempts.begin(REQUEST);
      attempts.accepted(first);
      await open(paidOrder());

      control('Fazer outro presente').click();
      await settle();
      expect(TestBed.inject(Router).url).toBe('/quadro');
      expect(session.draft()).toEqual({ amount: '', frameName: '' });
      expect(session.orderId()).toBeNull();
      expect(localStorage.getItem(QUADRO_ORDER_KEY) ?? '').not.toContain(ORDER_ID);
      expect(attempts.begin(REQUEST).key).not.toBe(first.key);
    });

    it('não esquece outro presente que ainda está em andamento', async () => {
      const session = TestBed.inject(QuadroSessionStore);
      session.track(OTHER_ORDER_ID, DRAFT);
      await open(paidOrder());
      control('Fazer outro presente').click();
      await settle();
      expect(session.orderId()).toBe(OTHER_ORDER_ID);
    });
  });
});
