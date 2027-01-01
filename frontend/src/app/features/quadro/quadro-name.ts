/** Igual ao limite do servidor. */
export const FRAME_NAME_MAX = 60;
/** O convite no lugar do nome, enquanto o convidado não escreve nada. */
export const NAME_INVITE = 'SEU NOME GIGANTE AQUI';
/** Pago sem nome: nunca o nome civil de quem pagou. */
export const GENERIC_NAME = 'APOIADOR(A) OFICIAL';

/** Altura da faixa do nome, em relação à largura dela. */
export const NAME_BAND_RATIO = 0.46;
/** Distância entre as linhas, em relação ao corpo da letra. */
export const NAME_LINE_HEIGHT = 0.98;

/** Corpos possíveis, em fração da largura da faixa. */
const BIGGEST = 0.42;
const SMALLEST = 0.04;
const STEP = 0.004;
/** Antes de encolher além disto, uma palavra comprida é partida em duas linhas. */
const KEEP_WORDS_ABOVE = 0.09;

export interface NameFit {
  readonly lines: readonly string[];
  /** Corpo da letra, em fração da largura da faixa. */
  readonly size: number;
  /** Folga acima de cada linha e abaixo da última, em relação ao corpo: a faixa cortaria os acentos. */
  readonly above: readonly number[];
  readonly below: number;
}

/** Largura das letras da Jersey 10 no corpo 1, medida no arquivo da fonte. */
const ADVANCES: ReadonlyMap<string, number> = new Map(
  (
    [
      [0.21, "!',.:;I`il|¡´·ÌÍìí"],
      [0.27, ' 1jÎÏîï'],
      [0.34, '()[]{}¨¯'],
      [0.41, '"*/L\\ft'],
      [0.47, '+-04567=?EFJKTkrsy£§°¶¿ÈÉÊËÝ÷ýÿ'],
      [0.54, '$23689ABCDGHOPQRSUVX^_abcdeghnopquvxz~¢ªºÀÁÂÃÄÅÇÒÓÔÕÖ×ÙÚÛÜÞßàáâãäåçèéêëðñòóôõöùúûüþ'],
      [0.61, '<>NYZ¥®ÐÑ'],
      [0.68, 'Mø'],
      [0.74, '&Wmw«»'],
      [0.81, '#%@©Øæ'],
    ] as const
  ).flatMap(([advance, letters]) => Array.from(letters, (letter) => [letter, advance] as const)),
);
/** Letras de outra fonte, que o aparelho escolhe: na dúvida, conta a mais. */
const OTHER_LETTER = 0.8;
const WIDE_LETTER = 1.1;
const EMOJI = 1.4;

/** Quanto cada letra passa da linha dela, em relação ao corpo e já com o contorno. */
const CAPITAL_ACCENT = 0.24;
const SMALL_ACCENT = 0.1;
const CEDILLA = 0.18;
const TAIL = 0.05;
/** O que sobra entre uma linha e a de cima: ali só o acento das maiúsculas pede mais. */
const LINE_GAP = 0.11;

const letters = new Intl.Segmenter('pt-BR', { granularity: 'grapheme' });

const ZWJ = '\u200d';
/** Ocupam lugar na linha sem mostrar nada: quem os usou queria um espaço. */
const BLANKS = /[\u2800\u3164\uffa0]/g;
/** Controles, formatação e bidi, como `clean_frame_name` no servidor. */
const FORBIDDEN_CATEGORY = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Zl}\p{Zp}]/u;
/** Marcas e espaços invisíveis que o Unicode não classifica como formatação. */
const INVISIBLE = new Set([
  0x034f, 0x115f, 0x1160, 0x17b4, 0x17b5, 0x180b, 0x180c, 0x180d, 0x180f, 0x2800, 0x3164, 0xffa0,
  0x1d159,
]);

/** O que o convidado escreveu, sem invisíveis nem espaços sobrando. Vazio se nada aparece. */
export function tidyName(text: string): string {
  // Primeiro os espaços: apagada como controle, a quebra de linha grudaria duas palavras.
  const spaced = text.normalize('NFC').replace(BLANKS, ' ').replace(/\s+/g, ' ').trim();
  const kept = Array.from(spaced).filter((char) => char === ZWJ || !isForbidden(char));
  const joined = kept.filter((char, index) => char !== ZWJ || joinsEmoji(kept, index)).join('');
  const tidy = joined.replace(/\s+/g, ' ').trim().normalize('NFC');
  return /[\p{L}\p{N}\p{P}\p{S}]/u.test(tidy) ? tidy : '';
}

function isForbidden(char: string): boolean {
  const code = char.codePointAt(0) ?? 0;
  if (
    INVISIBLE.has(code) ||
    (code >= 0xfe00 && code <= 0xfe0d) ||
    (code >= 0xe0100 && code <= 0xe01ef)
  ) {
    return true;
  }
  return (
    FORBIDDEN_CATEGORY.test(char) || (/\p{Cn}/u.test(char) && (code < 0x1f000 || code >= 0x1fb00))
  );
}

function joinsEmoji(chars: readonly string[], index: number): boolean {
  let before = index - 1;
  while (before >= 0 && isEmojiModifier(chars[before] ?? '')) {
    before--;
  }
  const prev = chars[before];
  const next = chars[index + 1];
  return before >= 0 && prev !== undefined && next !== undefined && isEmoji(prev) && isEmoji(next);
}

function isEmojiModifier(char: string): boolean {
  const code = char.codePointAt(0) ?? 0;
  return code === 0xfe0e || code === 0xfe0f || (code >= 0x1f3fb && code <= 0x1f3ff);
}

function isEmoji(char: string): boolean {
  const code = char.codePointAt(0) ?? 0;
  return (
    /\p{So}/u.test(char) || char === '↔' || char === '↕' || (code >= 0x1f000 && code < 0x1fb00)
  );
}

/**
 * Quebra e tamanho do nome no quadro. Depende só do texto, nunca do valor do presente, e serve à
 * tela e ao PNG. Conta a largura por tabela porque o servidor, no prerender, não tem como medir.
 */
export function fitName(text: string): NameFit {
  const words = wordsOf(tidyName(text));
  for (let size = BIGGEST; size > SMALLEST; size -= STEP) {
    const room = 1 / size;
    const mayBreak = size <= KEEP_WORDS_ABOVE;
    const greedy = wrap(words, room, mayBreak);
    if (greedy === null || greedy.length * size * NAME_LINE_HEIGHT > NAME_BAND_RATIO) {
      continue;
    }
    const fit = spaced(balance(words, greedy, room, mayBreak), size);
    if (nameHeight(fit) * size <= NAME_BAND_RATIO) {
      return fit;
    }
  }
  return spaced(wrap(words, 1 / SMALLEST, true) ?? [], SMALLEST);
}

/** Altura do nome inteiro, em relação ao corpo da letra. */
export function nameHeight({ lines, above, below }: NameFit): number {
  return above.reduce((total, gap) => total + gap, lines.length * NAME_LINE_HEIGHT + below);
}

function spaced(lines: readonly string[], size: number): NameFit {
  const above = lines.map((line, index) => {
    const over = Math.max(...partsOf(line).map(overTop));
    if (index === 0) {
      return over;
    }
    const prevUnder = Math.max(0, ...partsOf(lines[index - 1] ?? '').map(underBottom));
    if (prevUnder === 0) {
      return Math.max(0, over - LINE_GAP);
    }
    return over === 0 ? Math.max(0, prevUnder - LINE_GAP) : over + prevUnder;
  });
  const below = Math.max(0, ...partsOf(lines.at(-1) ?? '').map(underBottom));
  return { lines, size, above, below };
}

/** Emoji e letra de outra fonte contam como os mais altos. */
function overTop(letter: string): number {
  if (!ADVANCES.has(letter)) {
    return CAPITAL_ACCENT;
  }
  if (!/[\u0300-\u030a]/.test(letter.normalize('NFD'))) {
    return 0;
  }
  return /\p{Lu}/u.test(letter) ? CAPITAL_ACCENT : SMALL_ACCENT;
}

function underBottom(letter: string): number {
  if (!ADVANCES.has(letter) || /ç/i.test(letter)) {
    return CEDILLA;
  }
  return /[gjpqyýÿ,;(){}|/_]/.test(letter) ? TAIL : 0;
}

function partsOf(text: string): string[] {
  return Array.from(letters.segment(text), ({ segment }) => segment);
}

/** Um sinal solto ("João / Maria") fica com a palavra de antes: nenhuma linha começa por ele. */
function wordsOf(text: string): readonly (readonly string[])[] {
  const words: string[][] = [];
  let follows = false;
  for (const word of text.split(' ')) {
    const parts = partsOf(word);
    const sign = !/[\p{L}\p{N}]/u.test(word);
    if (sign && follows) {
      words.at(-1)?.push(' ', ...parts);
    } else {
      words.push(parts);
    }
    follows = !sign;
  }
  return words;
}

/** Enche cada linha até onde cabe. `null` se uma palavra não coube e não podia ser partida. */
function wrap(
  words: readonly (readonly string[])[],
  room: number,
  mayBreak: boolean,
): readonly string[] | null {
  const lines: string[] = [];
  let line = '';
  let used = 0;
  for (const word of words) {
    const width = widthOf(word);
    const gap = line === '' ? 0 : widthOf([' ']);
    if (used + gap + width <= room) {
      line += (gap === 0 ? '' : ' ') + word.join('');
      used += gap + width;
      continue;
    }
    if (width > room && !mayBreak) {
      return null;
    }
    if (line !== '') {
      lines.push(line);
    }
    line = '';
    used = 0;
    for (const letter of word) {
      const advance = widthOf([letter]);
      if (line !== '' && used + advance > room) {
        lines.push(line);
        line = '';
        used = 0;
      }
      line += letter;
      used += advance;
    }
  }
  return line === '' ? lines : [...lines, line];
}

/** Com o mesmo número de linhas, a coluna mais estreita: nenhuma linha sobra com uma palavra só. */
function balance(
  words: readonly (readonly string[])[],
  greedy: readonly string[],
  room: number,
  mayBreak: boolean,
): readonly string[] {
  let best = greedy;
  for (let narrower = room - 0.1; narrower > 0; narrower -= 0.1) {
    const lines = wrap(words, narrower, mayBreak);
    if (lines?.length !== greedy.length) {
      break;
    }
    best = lines;
  }
  return best;
}

function widthOf(text: readonly string[]): number {
  return text.reduce((total, letter) => total + (ADVANCES.get(letter) ?? otherWidth(letter)), 0);
}

function otherWidth(letter: string): number {
  if (/\p{Extended_Pictographic}|\p{Regional_Indicator}/u.test(letter)) {
    return EMOJI;
  }
  return (letter.codePointAt(0) ?? 0) < 0x1100 ? OTHER_LETTER : WIDE_LETTER;
}
