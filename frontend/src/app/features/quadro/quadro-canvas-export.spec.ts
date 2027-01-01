import { PLATFORM_ID } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { COUPLE_FRAME } from '../../shared/art/couple-sprites';
import { WORLD } from '../../shared/art/world-palette';
import { restoreRealTimers } from '../../testing/fake-timers';
import { QuadroSouvenir } from './quadro-canvas-export';
import { FRAME_NAME_MAX } from './quadro-name';
import { CROWD_NAMES } from './quadro-scene';
import {
  type Box,
  FakeSouvenirStudio,
  type PaintedText,
  type Picture,
} from './testing/fake-souvenir-canvas';

const DATE = '29/05/2027';
const BETWEEN_NAMES = ' • ';
/** Do mais curto aos que ocupam as 60 letras do campo. */
const NAMES: readonly (readonly [string, string])[] = [
  ['um apelido', 'Zé'],
  ['com til', 'João'],
  ['maiúscula acentuada com perna', 'Ágata'],
  ['acentos e cedilha', 'ÇÁÃÊÕ'],
  ['duas linhas com acentos e cedilha', 'FAMÍLIA CONCEIÇÃO'],
  ['cedilha sobre acento', 'Graça / Ágata'],
  ['letras com perna', 'Gigi'],
  ['uma família inteira', 'Família Albuquerque Cavalcanti / Maria Fernanda e João Pedro'],
  ['uma palavra sem fim', 'W'.repeat(FRAME_NAME_MAX)],
  ['só emojis', '💍'.repeat(FRAME_NAME_MAX)],
  ['letras que a fonte do site não tem', '花'.repeat(FRAME_NAME_MAX)],
];

interface Reading {
  readonly date: readonly PaintedText[];
  readonly crowd: readonly PaintedText[];
  /** Tudo o que não é a data nem o fundo. O contorno escreve a mesma linha várias vezes. */
  readonly name: readonly PaintedText[];
  /** O mesmo, sem repetir, de cima para baixo. */
  readonly lines: readonly PaintedText[];
}

function read({ brush }: Picture): Reading {
  const date = brush.texts.filter(({ text }) => text === DATE);
  const crowd = brush.texts.filter(({ text }) => text.includes(BETWEEN_NAMES));
  const name = brush.texts.filter((text) => !date.includes(text) && !crowd.includes(text));
  const lines = new Map(name.map((text) => [text.baseline, text]));
  return {
    date,
    crowd,
    name,
    lines: Array.from(lines.values()).sort((above, below) => above.baseline - below.baseline),
  };
}

const textOf = (lines: readonly PaintedText[]): string => lines.map(({ text }) => text).join(' ');

/** A faixa vermelha do nome, que é pintada em dois tons. */
function ribbonOf({ brush }: Picture): Box {
  const red = brush.rects.filter(({ color }) =>
    [WORLD.roofRed, WORLD.roofRedDark].some((tone) => tone === color),
  );
  return {
    left: Math.min(...red.map(({ left }) => left)),
    top: Math.min(...red.map(({ top }) => top)),
    right: Math.max(...red.map(({ right }) => right)),
    bottom: Math.max(...red.map(({ bottom }) => bottom)),
  };
}

describe('lembrança do quadro em PNG', () => {
  let studio: FakeSouvenirStudio;

  const download = (name: string | null): Promise<void> =>
    TestBed.inject(QuadroSouvenir).download(name);

  async function save(name: string | null): Promise<Picture> {
    await download(name);
    const picture = studio.downloads.at(-1)?.picture;
    if (!picture) {
      throw new Error('Nenhuma imagem foi baixada.');
    }
    return picture;
  }

  beforeEach(() => {
    studio = new FakeSouvenirStudio();
    studio.install();
  });

  afterEach(() => {
    restoreRealTimers();
    studio.uninstall();
  });

  it('baixa um PNG de 1080 por 1350, com o nome do casal no arquivo', async () => {
    const picture = await save('Tio Carlos e Tia Ana');
    expect(studio.downloads.map(({ file }) => file)).toEqual(['quadro-john-e-laila.png']);
    expect(picture).toMatchObject({ width: 1080, height: 1350, type: 'image/png' });
  });

  it('escreve a data, o nome em linhas e, no fundo, só gente inventada', async () => {
    const { date, crowd, lines } = read(await save('João e Maria / Família Silva'));
    expect(date).toHaveLength(1);
    expect(lines.map(({ text }) => text)).toEqual(['João e Maria /', 'Família Silva']);
    const strangers = crowd
      .flatMap(({ text }) => text.split(BETWEEN_NAMES))
      .filter((name) => !CROWD_NAMES.includes(name));
    expect(crowd.length).toBeGreaterThan(20);
    expect(strangers).toEqual([]);
  });

  it.each([null, '', ' \n '])('sem nome (%j), vai o título genérico', async (name) => {
    expect(textOf(read(await save(name)).lines)).toBe('APOIADOR(A) OFICIAL');
  });

  it('o nome é gigante perto dos nomes do fundo', async () => {
    const { crowd, lines } = read(await save('Tio Carlos e Tia Ana'));
    const small = Math.max(...crowd.map(({ fontSize }) => fontSize));
    for (const { fontSize } of lines) {
      expect(fontSize).toBeGreaterThan(5 * small);
    }
  });

  it.each(NAMES)('cabe inteiro na faixa: %s', async (_, name) => {
    // Letra estreita, como a da fonte do site, ou larga, como a que o aparelho escolher.
    for (const letterWidth of [0.54, 1.6]) {
      studio.letterWidth = letterWidth;
      const picture = await save(name);
      const { date, name: written, lines } = read(picture);
      const ribbon = ribbonOf(picture);

      expect(textOf(lines).replaceAll(' ', '')).toBe(name.replaceAll(' ', ''));
      for (const { left, top, right, bottom, shadow } of written) {
        expect(left + Math.min(0, shadow.x)).toBeGreaterThanOrEqual(0);
        expect(right + Math.max(0, shadow.x)).toBeLessThanOrEqual(picture.width);
        expect(top + Math.min(0, shadow.y)).toBeGreaterThanOrEqual(ribbon.top);
        expect(bottom + Math.max(0, shadow.y)).toBeLessThanOrEqual(ribbon.bottom);
      }
      for (const [index, line] of lines.slice(1).entries()) {
        expect(line.top).toBeGreaterThan(lines[index]?.bottom ?? Infinity);
      }
      // A faixa vai de ponta a ponta, sem tapar a data nem sair por baixo.
      expect([ribbon.left, ribbon.right]).toEqual([0, picture.width]);
      expect(ribbon.top).toBeGreaterThan(date[0]?.bottom ?? Infinity);
      expect(ribbon.bottom).toBeLessThan(picture.height);
    }
  });

  it('acentos e pernas aumentam a faixa e deslocam a linha para não cortar nada', async () => {
    const plain = await save('Ana');
    const accented = await save('João');
    const tail = await save('Gigi');
    const [plainLine] = read(plain).lines;
    const [accentLine] = read(accented).lines;
    const [tailLine] = read(tail).lines;
    expect(accentLine?.fontSize).toBeCloseTo(plainLine?.fontSize ?? 0);
    expect(tailLine?.fontSize).toBeCloseTo(plainLine?.fontSize ?? 0);
    const heightOf = (box: Box): number => box.bottom - box.top;
    expect(heightOf(ribbonOf(accented))).toBeGreaterThan(heightOf(ribbonOf(plain)));
    expect(heightOf(ribbonOf(tail))).toBeGreaterThan(heightOf(ribbonOf(plain)));
    expect((accentLine?.baseline ?? 0) - ribbonOf(accented).top).toBeGreaterThan(
      (plainLine?.baseline ?? 0) - ribbonOf(plain).top,
    );
    expect(ribbonOf(tail).bottom - (tailLine?.baseline ?? 0)).toBeGreaterThan(
      ribbonOf(plain).bottom - (plainLine?.baseline ?? 0),
    );
  });

  it('os nomes do fundo param no papel, e o do convidado passa por cima da moldura', async () => {
    const picture = await save('Tio Carlos e Tia Ana');
    const paper = picture.brush.rects.find(({ color }) => color === WORLD.wall);
    const { crowd, name } = read(picture);
    expect(paper?.left).toBeGreaterThan(0);
    for (const { clip } of crowd) {
      expect({ color: WORLD.wall, ...clip }).toEqual(paper);
    }
    expect(name.filter(({ clip }) => clip !== null)).toEqual([]);
  });

  it('amplia os dois noivos por um número inteiro e sem borrar', async () => {
    const picture = await save('Ana');
    const [couple, ...others] = picture.brush.images;
    if (!couple) {
      throw new Error('Os noivos não estão na foto.');
    }
    expect(others).toEqual([]);
    expect(couple.smooth).toBe(false);
    expect(couple.zoom.x).toBeGreaterThan(1);
    expect(Number.isInteger(couple.zoom.x)).toBe(true);
    expect(couple.zoom.y).toBe(couple.zoom.x);
    expect(couple.bottom).toBeLessThan(read(picture).date[0]?.top ?? 0);
    // John na metade da esquerda, Laila na da direita.
    const halves = couple.source.rects.map(({ left }) => Math.floor(left / COUPLE_FRAME.width));
    expect(new Set(halves)).toEqual(new Set([0, 1]));
  });

  it('espera a letra do site chegar antes de desenhar', async () => {
    const font = Promise.withResolvers<readonly FontFace[]>();
    studio.loadFont.mockReturnValue(font.promise);
    const done = download('Nina e Téo');
    await new Promise((resolve) => setTimeout(resolve));
    expect(studio.loadFont).toHaveBeenCalledExactlyOnceWith(
      expect.stringContaining('"Jersey 10"'),
      expect.stringContaining('Nina e Téo'),
    );
    expect(HTMLCanvasElement.prototype.getContext).not.toHaveBeenCalled();
    expect(studio.downloads).toEqual([]);

    font.resolve([]);
    await done;
    expect(studio.downloads).toHaveLength(1);
  });

  it('se a letra não vier, a lembrança sai com a do aparelho', async () => {
    studio.loadFont.mockRejectedValue(new Error('sem rede'));
    expect(textOf(read(await save('Ana')).lines)).toBe('Ana');
  });

  it('segura a imagem até o navegador ler o arquivo, e depois solta a memória', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    await download('Ana');
    expect(studio.downloads).toHaveLength(1);
    // O Safari lê o endereço só depois do clique.
    vi.advanceTimersByTime(5000);
    expect(studio.held.size).toBe(1);
    vi.advanceTimersByTime(5 * 60_000);
    expect(studio.held.size).toBe(0);
  });

  it('no mesmo celular, a lembrança do segundo não traz o nome do primeiro', async () => {
    await save('Tio Carlos');
    expect(textOf(read(await save('Dona Neide')).lines)).toBe('Dona Neide');
    expect(studio.downloads).toHaveLength(2);
  });

  it.each([
    [
      'sem Canvas 2D',
      (): void => {
        vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(null);
      },
    ],
    [
      'sem memória para o PNG',
      (): void => {
        vi.mocked(HTMLCanvasElement.prototype.toBlob).mockImplementation((done) => {
          done(null);
        });
      },
    ],
  ])('%s: rejeita e não baixa nada', async (_, breakBrowser) => {
    breakBrowser();
    await expect(download('Ana')).rejects.toThrow();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    expect(studio.downloads).toEqual([]);
  });

  it('fora do navegador não tenta desenhar', async () => {
    TestBed.overrideProvider(PLATFORM_ID, { useValue: 'server' });
    await download('Ana');
    expect(studio.loadFont).not.toHaveBeenCalled();
    expect(HTMLCanvasElement.prototype.getContext).not.toHaveBeenCalled();
    expect(studio.downloads).toEqual([]);
  });
});
