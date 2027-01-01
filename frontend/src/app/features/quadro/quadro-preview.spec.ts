import { Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { PixelBurst } from '../../shared';
import { Couple } from '../../shared/ui/couple';
import { iconPath } from '../../shared/ui/icon-paths';
import { fitName, FRAME_NAME_MAX, GENERIC_NAME, NAME_INVITE } from './quadro-name';
import { QuadroPreview } from './quadro-preview';
import { CROWD_NAMES } from './quadro-scene';
import { QUADRO_TIERS, type QuadroTier, type QuadroTierId } from './quadro-tiers';

@Component({
  imports: [QuadroPreview],
  template: `<app-quadro-preview [name]="name()" [tier]="tier()" [paid]="paid()" />`,
})
class Host {
  readonly name = signal<string | null>('');
  readonly tier = signal<QuadroTier | null>(null);
  readonly paid = signal(false);
}

const PHOTO = 'Quadro com a foto de John e Laila, de 29/05/2027';

function tierOf(id: QuadroTierId): QuadroTier {
  const tier = QUADRO_TIERS.find((candidate) => candidate.id === id);
  if (!tier) {
    throw new Error(`Não achei a faixa ${id}`);
  }
  return tier;
}

describe('QuadroPreview', () => {
  let fixture: ComponentFixture<Host>;
  let host: Host;
  let root: HTMLElement;

  function query(selector: string): HTMLElement {
    const element = root.querySelector(selector);
    if (!(element instanceof HTMLElement)) {
      throw new Error(`Não achei ${selector}`);
    }
    return element;
  }

  async function show(change: {
    readonly name?: string | null;
    readonly tier?: QuadroTier | null;
    readonly paid?: boolean;
  }): Promise<void> {
    if (change.name !== undefined) {
      host.name.set(change.name);
    }
    if (change.tier !== undefined) {
      host.tier.set(change.tier);
    }
    if (change.paid !== undefined) {
      host.paid.set(change.paid);
    }
    await fixture.whenStable();
  }

  async function open(change: Parameters<typeof show>[0] = {}): Promise<void> {
    fixture = TestBed.createComponent(Host);
    host = fixture.componentInstance;
    root = fixture.nativeElement as HTMLElement;
    await show(change);
  }

  const lines = (): string[] =>
    Array.from(root.querySelectorAll('.giant .line'), (line) => line.textContent);
  const giant = (): string => lines().join(' ');
  /** Corpo da letra e folga de cada linha, já calculados com o CSS. */
  const sizes = (): readonly (readonly string[])[] =>
    Array.from(root.querySelectorAll('.giant .line'), (line) => {
      const { fontSize, marginTop, marginBottom } = getComputedStyle(line);
      return [fontSize, marginTop, marginBottom];
    });
  const description = (): string => query('.sr-only').textContent;
  const pose = (): string =>
    (fixture.debugElement.query(By.directive(Couple)).componentInstance as Couple).pose();

  beforeEach(() => {
    vi.spyOn(PixelBurst.prototype, 'fire');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('vazio, convida o convidado a pôr o nome', async () => {
    await open();
    expect(giant()).toBe(NAME_INVITE);
    expect(query('[data-testid="giant-name"]').classList).toContain('invite');
    expect(root.querySelector('[data-testid="seal"]')).toBeNull();
    expect(root.querySelectorAll('.charm')).toHaveLength(0);
    expect(description()).toBe(`${PHOTO}, e um espaço enorme para o seu nome.`);
  });

  it('o nome aparece enquanto é digitado, e o convite volta se ele for apagado', async () => {
    await open();
    for (const typed of ['A', 'An', 'Ana', 'Ana ', 'Ana e', 'Ana e Bia']) {
      await show({ name: typed });
      expect(giant()).toBe(typed.trim());
      expect(query('[data-testid="giant-name"]').classList).not.toContain('invite');
      expect(description()).toBe(`${PHOTO}, e em letras gigantes: ${typed.trim()}.`);
    }
    await show({ name: '' });
    expect(giant()).toBe(NAME_INVITE);
    await show({ name: null });
    expect(giant()).toBe(NAME_INVITE);
  });

  it.each(['   ', '\t\u00a0\n', '\u200b'])('só espaços (%j) ainda é vazio', async (blank) => {
    await open({ name: blank });
    expect(giant()).toBe(NAME_INVITE);
    expect(query('[data-testid="giant-name"]').classList).toContain('invite');
  });

  it('nome comprido vai em várias linhas, sem espaço sobrando', async () => {
    const name = '  João e Maria /  Família Silva ';
    await open({ name });
    expect(lines()).toEqual(['João e Maria /', 'Família Silva']);
    expect(description()).toContain('João e Maria / Família Silva.');
  });

  it.each(['João', 'Ágata', 'ÇÁÃÊÕ', 'FAMÍLIA CONCEIÇÃO', 'Gigi'])(
    'cada linha guarda a folga dos seus acentos, e só a última a da cedilha ou perna (%s)',
    async (name) => {
      const { lines: rows, above, below } = fitName(name);
      await open({ name });
      const rendered = Array.from(root.querySelectorAll<HTMLElement>('.giant .line'));
      expect(rendered).toHaveLength(rows.length);
      for (const [index, line] of rendered.entries()) {
        expect(Number.parseFloat(line.style.marginTop)).toBeCloseTo(above[index] ?? 0);
        expect(Number.parseFloat(line.style.marginBottom)).toBeCloseTo(
          index === rows.length - 1 ? below : 0,
        );
      }
    },
  );

  it('presente confirmado leva o selo, com o nome em destaque e o casal em festa', async () => {
    await open({ name: 'Ana', tier: tierOf('roots') });
    expect(pose()).toBe('hold');
    await show({ paid: true });
    expect(giant()).toBe('Ana');
    expect(query('[data-testid="seal"]').textContent).toBe('Confirmado');
    expect(pose()).toBe('cheer');
    expect(description()).toBe(`${PHOTO}, e em letras gigantes: Ana.`);
  });

  it.each([null, '', '   '])('confirmado sem nome (%j) vira APOIADOR(A) OFICIAL', async (name) => {
    await open({ name, paid: true });
    expect(GENERIC_NAME).toBe('APOIADOR(A) OFICIAL');
    expect(giant()).toBe(GENERIC_NAME);
    expect(query('[data-testid="giant-name"]').classList).not.toContain('invite');
    expect(root.querySelector('[data-testid="seal"]')).not.toBeNull();
    expect(description()).toBe(`${PHOTO}, e em letras gigantes: ${GENERIC_NAME}.`);
  });

  it('o nome tem o mesmo tamanho em toda faixa de valor, até na zoeira', async () => {
    const long = 'Os padrinhos mais atrasados e animados da história do casal!';
    expect(Array.from(long)).toHaveLength(FRAME_NAME_MAX);
    const seen = new Set<string>();
    await open();
    for (const name of ['', 'Ana', 'João e Maria / Família Silva', long]) {
      await show({ name, tier: null, paid: false });
      const before = [lines(), sizes()];
      expect(lines()).toEqual(fitName(name || NAME_INVITE).lines);
      seen.add(sizes().join(' '));
      for (const tier of QUADRO_TIERS) {
        await show({ tier });
        expect([lines(), sizes()], tier.id).toEqual(before);
      }
      await show({ paid: name !== '' });
      expect([lines(), sizes()]).toEqual(before);
    }
    // O tamanho segue o nome: parado sempre no mesmo, ele não provaria nada acima.
    expect(seen.size).toBe(4);
  });

  it('a chuva de pixels solta na troca de faixa, nunca a cada tecla nem ao abrir', async () => {
    const [roots, hearts] = [tierOf('roots'), tierOf('hearts')];
    await open({ name: 'A', tier: roots });
    expect(PixelBurst.prototype.fire).not.toHaveBeenCalled();
    expect(root.querySelectorAll('pm-pixel-burst i')).toHaveLength(0);

    await show({ name: 'An' });
    await show({ name: 'Ana', tier: roots });
    expect(PixelBurst.prototype.fire).not.toHaveBeenCalled();

    await show({ tier: hearts });
    expect(PixelBurst.prototype.fire).toHaveBeenCalledOnce();
    expect(root.querySelectorAll('pm-pixel-burst i')).toHaveLength(hearts.burst?.count ?? 0);

    await show({ name: 'Ana e Bia' });
    await show({ tier: null });
    expect(PixelBurst.prototype.fire).toHaveBeenCalledOnce();

    await show({ tier: hearts });
    expect(PixelBurst.prototype.fire).toHaveBeenCalledTimes(2);
  });

  it('valor baixo só muda a cara do casal: sem chuva', async () => {
    await open();
    expect(pose()).toBe('hold');
    await show({ tier: tierOf('below') });
    expect(pose()).toBe('surprised');
    expect(query('[data-testid="quadro-preview"]').dataset['tier']).toBe('below');
    expect(root.querySelectorAll('.charm')).toHaveLength(2);
    expect(PixelBurst.prototype.fire).not.toHaveBeenCalled();
    await show({ tier: tierOf('roots') });
    expect(PixelBurst.prototype.fire).toHaveBeenCalledOnce();
  });

  it('chovem os desenhos da faixa, ou quadradinhos quando ela não pede nenhum', async () => {
    await open();
    for (const id of ['roots', 'hearts', 'legendary'] as const) {
      const tier = tierOf(id);
      await show({ tier });
      const pieces = Array.from(root.querySelectorAll('pm-pixel-burst i')).slice(
        -(tier.burst?.count ?? 0),
      );
      const drawings = new Set(
        pieces.flatMap((piece) =>
          Array.from(piece.querySelectorAll('path'), (path) => path.getAttribute('d')),
        ),
      );
      expect(pieces, id).toHaveLength(tier.burst?.count ?? 0);
      expect(drawings, id).toEqual(new Set((tier.burst?.look?.icons ?? []).map(iconPath)));
    }
  });

  it('com movimento reduzido nada chove, e o resto muda igual', async () => {
    vi.stubGlobal('matchMedia', () => Object.assign(new EventTarget(), { matches: true }));
    await open();
    await show({ tier: tierOf('legendary') });
    expect(root.querySelectorAll('pm-pixel-burst i')).toHaveLength(0);
    expect(query('[data-testid="quadro-preview"]').dataset['tier']).toBe('legendary');
    expect(pose()).toBe('cheer');
  });

  it('o fundo só tem gente inventada, nunca quem está na tela', async () => {
    const name = 'Convidado de Verdade';
    await open({ name, paid: true });
    const crowd = query('.crowd').textContent.split(' • ');
    expect(new Set(crowd)).toEqual(new Set(CROWD_NAMES));
    expect(query('.crowd').textContent).not.toContain(name);
  });

  it('para leitor de tela o desenho some e fica só a descrição, com o nome uma vez', async () => {
    await open({ name: 'Ana e Bia' });
    const stage = query('[data-testid="quadro-preview"]');
    expect(stage.getAttribute('aria-hidden')).toBe('true');
    expect(stage.contains(query('.giant'))).toBe(true);
    expect(stage.contains(query('.crowd'))).toBe(true);
    expect(stage.contains(query('.sr-only'))).toBe(false);
    expect(query('.sr-only').closest('[aria-hidden="true"]')).toBeNull();
    expect(description()).toBe(`${PHOTO}, e em letras gigantes: Ana e Bia.`);
  });

  it('nada do nome vira HTML: o texto aparece como foi escrito', async () => {
    const name = '<b>Ana</b> & <img src=x onerror="alert(1)">';
    await open({ name, paid: true });
    const withoutSpaces = (text: string): string => text.replaceAll(' ', '');
    expect(root.querySelector('b, img')).toBeNull();
    expect(withoutSpaces(giant())).toBe(withoutSpaces(name));
    expect(description()).toBe(`${PHOTO}, e em letras gigantes: ${name}.`);
  });
});
