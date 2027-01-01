import { readFileSync } from 'node:fs';
import { inflateSync } from 'node:zlib';

import {
  fitName,
  FRAME_NAME_MAX,
  NAME_BAND_RATIO,
  NAME_LINE_HEIGHT,
  nameHeight,
  tidyName,
} from './quadro-name';

/** Uma letra do arquivo da fonte. `top` e `bottom` são até onde a tinta vai, da linha de base. */
interface Glyph {
  readonly advance: number;
  readonly top: number;
  readonly bottom: number;
}

interface Font {
  readonly glyphs: ReadonlyMap<string, Glyph>;
  readonly ascent: number;
  readonly descent: number;
}

/** Lê um WOFF. As medidas saem em relação ao corpo da letra, já com o `size-adjust` do CSS. */
function readFont(path: string, sizeAdjust: number): Font {
  const file = readFileSync(path);
  const tables = new Map<string, Buffer>();
  for (let index = 0; index < file.readUInt16BE(12); index++) {
    const entry = 44 + index * 20;
    const start = file.readUInt32BE(entry + 4);
    const stored = file.subarray(start, start + file.readUInt32BE(entry + 8));
    const isPacked = stored.length < file.readUInt32BE(entry + 12);
    tables.set(file.toString('latin1', entry, entry + 4), isPacked ? inflateSync(stored) : stored);
  }
  const table = (tag: string): Buffer => {
    const found = tables.get(tag);
    if (!found) {
      throw new Error(`A fonte não tem a tabela ${tag}`);
    }
    return found;
  };
  const head = table('head');
  const hhea = table('hhea');
  const scale = sizeAdjust / head.readUInt16BE(18);

  const lastMetric = hhea.readUInt16BE(34) - 1;
  const hasLongOffsets = head.readInt16BE(50) === 1;
  const outlineAt = (glyph: number): number =>
    hasLongOffsets
      ? table('loca').readUInt32BE(glyph * 4)
      : table('loca').readUInt16BE(glyph * 2) * 2;
  const measureGlyph = (glyph: number): Glyph => {
    const outline = outlineAt(glyph);
    const isBlank = outline === outlineAt(glyph + 1);
    return {
      advance: table('hmtx').readUInt16BE(Math.min(glyph, lastMetric) * 4) * scale,
      top: isBlank ? 0 : table('glyf').readInt16BE(outline + 8) * scale,
      bottom: isBlank ? 0 : table('glyf').readInt16BE(outline + 4) * scale,
    };
  };

  const cmap = table('cmap');
  const map = cmap.readUInt32BE(8);
  if (cmap.readUInt16BE(map) !== 4) {
    throw new Error('Formato de cmap desconhecido');
  }
  const glyphs = new Map<string, Glyph>();
  const segments = cmap.readUInt16BE(map + 6) / 2;
  for (let segment = 0; segment < segments; segment++) {
    const field = (column: number): number => map + 14 + (column * segments + segment) * 2;
    const last = cmap.readUInt16BE(field(0));
    const first = cmap.readUInt16BE(field(1) + 2);
    const delta = cmap.readUInt16BE(field(2) + 2);
    const offset = cmap.readUInt16BE(field(3) + 2);
    for (let code = first; code <= last && code !== 0xffff; code++) {
      const glyph =
        offset === 0
          ? (code + delta) & 0xffff
          : cmap.readUInt16BE(field(3) + 2 + offset + (code - first) * 2);
      glyphs.set(String.fromCodePoint(code), measureGlyph(glyph));
    }
  }
  return {
    glyphs,
    ascent: hhea.readInt16BE(4) * scale,
    descent: -hhea.readInt16BE(6) * scale,
  };
}

const FONT = readFont(
  'node_modules/@fontsource/jersey-10/files/jersey-10-latin-400-normal.woff',
  Number(/size-adjust: (\d+)%/.exec(readFileSync('src/styles/fonts.css', 'utf8'))?.[1]) / 100,
);
/** Da linha de base até o alto e o pé da linha de texto, como o navegador a centraliza. */
const TO_TOP = (NAME_LINE_HEIGHT + FONT.ascent - FONT.descent) / 2;
const TO_BOTTOM = NAME_LINE_HEIGHT - TO_TOP;
/** O contorno das letras e o respiro da faixa no maior corpo, de quadro-preview.css. */
const OUTLINE = { top: 0.03, bottom: 0.06 };
const BREATHING = 0.04;

const splitter = new Intl.Segmenter('pt-BR', { granularity: 'grapheme' });
const lettersOf = (text: string): readonly string[] =>
  Array.from(splitter.segment(text), ({ segment }) => segment);

/** Largura de verdade de uma linha no corpo 1. O que a fonte do site não tem vem da do aparelho. */
function measure(line: string): number {
  return lettersOf(line).reduce((total, letter) => {
    const [code = ''] = letter;
    const glyph = FONT.glyphs.get(code);
    if (glyph) {
      return total + glyph.advance;
    }
    if (/\p{Extended_Pictographic}|\p{Regional_Indicator}/u.test(letter)) {
      return total + 1.37;
    }
    return total + (code < '\u1100' ? 0.7 : 1);
  }, 0);
}

/** Quanto a tinta das letras do site passa do alto e do pé da linha: acento, cedilha, rabicho. */
function spill(line: string): {
  readonly over: number;
  readonly under: number;
  readonly topExtent: number;
  readonly bottomExtent: number;
} {
  const glyphs = lettersOf(line).flatMap((letter) => FONT.glyphs.get(letter) ?? []);
  const topExtent = Math.max(-Infinity, ...glyphs.map(({ top }) => top + OUTLINE.top - TO_TOP));
  const bottomExtent = Math.max(
    -Infinity,
    ...glyphs.map(({ bottom }) => OUTLINE.bottom - bottom - TO_BOTTOM),
  );
  return {
    over: Math.max(0, topExtent),
    under: Math.max(0, bottomExtent),
    topExtent,
    bottomExtent,
  };
}

const withoutSpaces = (text: string): string => text.replaceAll(' ', '');

/** O que vale para qualquer nome: nada some, nada passa da faixa e nenhuma letra fica miúda. */
function expectToFit(name: string): void {
  const fit = fitName(name);
  const { lines, size, above, below } = fit;
  expect(withoutSpaces(lines.join(''))).toBe(withoutSpaces(name.normalize('NFC')));
  expect(size, name).toBeGreaterThan(0.06);
  expect(Math.max(...lines.map(measure)) * size, name).toBeLessThanOrEqual(1);
  expect(nameHeight(fit) * size, name).toBeLessThanOrEqual(NAME_BAND_RATIO);
  expect(above).toHaveLength(lines.length);
  for (const [index, line] of lines.entries()) {
    if (index === 0) {
      expect(spill(line).over, name).toBeLessThanOrEqual((above[0] ?? 0) + BREATHING);
    } else {
      const previous = spill(lines[index - 1] ?? '').bottomExtent;
      const current = spill(line).topExtent;
      // Entre duas linhas, a tinta (e o contorno) da de cima nunca encontra a da de baixo.
      expect(previous + current, name).toBeLessThanOrEqual(above[index] ?? 0);
    }
  }
  expect(spill(lines.at(-1) ?? '').under, name).toBeLessThanOrEqual(below + BREATHING);
}

const FAMILY = '👨‍👩‍👧‍👦';
const FLAG = '🇧🇷';
const THUMB = '👍🏽';
/** Um til em cima do x: o Unicode não tem essa letra pronta. */
const LOOSE_ACCENT = 'x\u0303';

const WORDS = [
  'Ana',
  'João',
  'Conceição',
  'e',
  'Família',
  'Vasconcellos',
  'Tio',
  'MARIA',
  'Müller',
  'da',
  'Mesa',
  '302',
  'Wanderley',
  'WILLIAM',
  'Zé',
  'Montenegro',
  'Jr.',
  'Ângela',
  'Íris',
  'mamma',
];
const SIGNS = ['/', '&', '+', '-', '•', '❤️'];

/** Nomes de toda largura até o limite, com um sinal solto entre duas palavras quaisquer. */
const NAMES = WORDS.flatMap((_, first) => {
  const guests = [...WORDS.slice(first), ...WORDS.slice(0, first)];
  return guests.flatMap((_, last) =>
    Array.from({ length: last }, (_, place) =>
      guests
        .slice(0, last + 1)
        .toSpliced(place + 1, 0, SIGNS[(first + place) % SIGNS.length] ?? '')
        .join(' '),
    ),
  );
}).filter((name) => Array.from(name).length <= FRAME_NAME_MAX);

describe('tidyName', () => {
  it.each([
    ['  Tio   Carlos  ', 'Tio Carlos'],
    ['Ana\r\ne\tBia', 'Ana e Bia'],
    ['Ana\u00a0e\u2003Bia\u3000', 'Ana e Bia'],
    ['Ana\u2800Bia', 'Ana Bia'],
    ['Ana\u3164Bia', 'Ana Bia'],
    ['Ana\uffa0Bia', 'Ana Bia'],
    ['João\u202eairaM', 'JoãoairaM'],
    ['João\u200bMaria', 'JoãoMaria'],
    ['Ana\u034fBia', 'AnaBia'],
    ['a\u200db', 'ab'],
    ['João'.normalize('NFD'), 'João'],
    ['João e Maria / Família Silva', 'João e Maria / Família Silva'],
    ['302', '302'],
    [' ❤️ ', '❤️'],
    [`Ana ${FAMILY} Bia`, `Ana ${FAMILY} Bia`],
    ['👩‍⚕️', '👩‍⚕️'],
    ['&', '&'],
  ])('%j vira %j', (typed, tidy) => {
    expect(tidyName(typed)).toBe(tidy);
  });

  it.each([
    '',
    '   ',
    '\t\n',
    '\u00a0',
    '\u200b',
    '\u202e',
    '\u034f',
    '\u2800',
    '\u3164',
    '\uffa0',
    ' \u200d \ufe0f ',
    '\u0301',
  ])('%j não tem nada que se veja: conta como vazio', (typed) => {
    expect(tidyName(typed)).toBe('');
  });
});

describe('fitName', () => {
  it('nome curto fica em uma linha só e enche a faixa de alto a baixo', () => {
    for (const name of ['Ana', 'Jô', 'Li']) {
      const { lines, size } = fitName(name);
      expect(lines).toEqual([name]);
      expect(size * NAME_LINE_HEIGHT).toBeGreaterThan(0.85 * NAME_BAND_RATIO);
      expectToFit(name);
    }
  });

  it('o exemplo do campo quebra depois da barra', () => {
    expect(fitName('João e Maria / Família Silva').lines).toEqual([
      'João e Maria /',
      'Família Silva',
    ]);
  });

  it('as linhas ficam parecidas, sem sobrar uma palavrinha na última', () => {
    expect(fitName('Tio Carlos e Tia Ana').lines).toEqual(['Tio Carlos', 'e Tia Ana']);
    expect(fitName('Turma do Fundão da Firma').lines).toEqual(['Turma do', 'Fundão', 'da Firma']);
  });

  it('espaços sobrando não mudam nada', () => {
    expect(fitName('  Tio  Carlos \n e Tia Ana ')).toEqual(fitName('Tio Carlos e Tia Ana'));
  });

  it('quanto maior o nome, menor a letra', () => {
    const longest = 'Os padrinhos mais atrasados e animados da história do casal!';
    expect(Array.from(longest)).toHaveLength(FRAME_NAME_MAX);
    const names = ['Ana', 'Ana e Bia', 'Tio Carlos e Tia Ana', 'Maria Eduarda de Sá', longest];
    const sizes = names.map((name) => fitName(name).size);
    expect(sizes).toEqual([...new Set(sizes)].sort((a, b) => b - a));
  });

  it('acento, cedilha, perna e emoji abrem espaço na faixa, que cortaria a ponta deles', () => {
    const plain = fitName('Ana');
    expect(plain).toMatchObject({ above: [0], below: 0 });
    expect(nameHeight(plain)).toBeCloseTo(NAME_LINE_HEIGHT);

    for (const name of [
      'João',
      'Ágata',
      'Íris',
      'ÇÁÃÊÕ',
      'FAMÍLIA CONCEIÇÃO',
      'Ñ',
      '👍',
      'Ana 👍',
    ]) {
      expectToFit(name);
      expect(fitName(name).above[0], name).toBeGreaterThan(0);
    }
    expect(fitName('Ágata').above[0]).toBeGreaterThan(fitName('João').above[0] ?? 0);

    for (const name of ['Gigi', 'Ágata', 'Graça', 'Ç', 'ÇÁÃÊÕ', 'FAMÍLIA CONCEIÇÃO', '👍']) {
      expectToFit(name);
      expect(fitName(name).below, name).toBeGreaterThan(0);
    }
    expect(fitName('ÇÁÃÊÕ').below).toBeGreaterThan(fitName('Gigi').below);

    const family = fitName('FAMÍLIA CONCEIÇÃO');
    const [first = 0, second = 0] = family.above;
    expect(first).toBeGreaterThan(second);
    expect(second).toBeGreaterThan(0);
    expect(nameHeight(family)).toBeCloseTo(
      family.lines.length * NAME_LINE_HEIGHT + first + second + family.below,
    );
    expect(nameHeight(fitName('ÇÁÃÊÕ'))).toBeGreaterThan(nameHeight(fitName('João')));
    expect(nameHeight(fitName('João'))).toBeGreaterThan(nameHeight(plain));
  });

  it('cedilha em uma linha abre folga antes do acento da linha de baixo', () => {
    for (const name of ['Tia Graça / Tio João', 'Graça / Ágata', 'Conceição de Assunção']) {
      expectToFit(name);
      const { lines, above } = fitName(name);
      expect(lines.length, name).toBeGreaterThan(1);
      expect(above[1], name).toBeGreaterThan(0);
    }
  });

  it('vazio devolve sem linhas e altura zero', () => {
    expect(fitName('   ')).toMatchObject({ lines: [], above: [], below: 0 });
    expect(nameHeight(fitName(''))).toBe(0);
  });

  it('em nome comum, cada palavra fica inteira e nenhuma linha começa por um sinal solto', () => {
    expect(NAMES.length).toBeGreaterThan(500);
    expect(NAMES.some((name) => Array.from(name).length === FRAME_NAME_MAX)).toBe(true);
    for (const name of NAMES) {
      expectToFit(name);
      const { lines } = fitName(name);
      expect(lines.join(' ')).toBe(name);
      expect(
        lines.filter((line) => !/^[\p{L}\p{N}]/u.test(line)),
        name,
      ).toEqual([]);
    }
  });

  it('nenhuma letra do teclado passa da faixa, medida na fonte do site', () => {
    const keyboard =
      'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789' +
      'ÁÀÂÃÄÉÊËÍÏÓÔÕÖÚÜÇÑáàâãäéêëíïóôõöúüçñªº' +
      '!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~´¨°§£¢';
    for (const letter of keyboard) {
      expect(FONT.glyphs.has(letter), letter).toBe(true);
      expectToFit(letter);
      expectToFit(letter.repeat(FRAME_NAME_MAX));
      expectToFit(`${letter} `.repeat(FRAME_NAME_MAX / 2).trim());
    }
  });

  it('uma palavra enorme é partida em linhas parecidas, em vez de sumir de tão pequena', () => {
    const word = 'Pneumoultramicroscopicossilicovulcanoconiótico';
    expectToFit(word);
    const { lines, size } = fitName(word);
    expect(size).toBeGreaterThan(0.08);
    expect(lines).toHaveLength(2);
    const [first = '', second = ''] = lines;
    expect(Math.abs(measure(first) - measure(second))).toBeLessThan(1);
    expectToFit(`${word} e Maria`);
  });

  it.each([
    ['emoji de família', `${FAMILY.repeat(8)}😀😀😀😀`],
    ['bandeira', FLAG.repeat(30)],
    ['emoji com tom de pele', THUMB.repeat(30)],
    ['acento sem letra pronta', LOOSE_ACCENT.repeat(30)],
  ])('%s nunca é partido ao meio', (_, name) => {
    expectToFit(name);
    const { lines } = fitName(name);
    expect(lines.length).toBeGreaterThan(1);
    expect(lines.flatMap(lettersOf)).toEqual(lettersOf(name));
  });

  it('emoji no meio do nome não atrapalha a quebra', () => {
    expectToFit(`Família Silva ${FAMILY} e Souza ${FLAG}`);
    expect(fitName(`Família Silva ${FAMILY}`).lines.at(-1)).toBe(`Silva ${FAMILY}`);
  });

  it('acento decomposto, como alguns teclados mandam, dá o mesmo nome', () => {
    const name = 'João e Conceição';
    const decomposed = name.normalize('NFD');
    expect(decomposed).not.toBe(name);
    expect(fitName(decomposed)).toEqual(fitName(name));
  });

  it.each([
    'Александр и Мария',
    'Ελένη & Γιώργος',
    'محمد و فاطمة',
    'דוד ומרים',
    'สมชาย และ สมหญิง',
    '김철수와 이영희',
    '山田太郎と佐藤花子',
    '字'.repeat(FRAME_NAME_MAX),
  ])('%s: letras de outra escrita também cabem', (name) => {
    expectToFit(name);
  });
});
