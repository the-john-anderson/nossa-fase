/** Interleaved 2 of 5: cada dígito são 5 elementos, 2 deles largos (`1`). */
const DIGITS = [
  '00110',
  '10001',
  '01001',
  '11000',
  '00101',
  '10100',
  '01100',
  '00011',
  '10010',
  '01010',
] as const;
const START = '0000';
const STOP = '100';
/** Um elemento largo vale três estreitos, como a Febraban pede. */
const WIDE = 3;
/** Margem branca de cada lado, sem a qual o leitor não acha o começo do código. */
const QUIET_ZONE = 10;

export interface BarcodeDrawing {
  /** Largura total em elementos estreitos, com a margem branca dos dois lados. */
  readonly width: number;
  /** Só as barras, com 1 de altura: quem desenha estica. */
  readonly path: string;
}

/** Largura de cada elemento, da esquerda para a direita: barra, espaço, barra, espaço... */
export function barcodeElements(digits: string): readonly number[] {
  if (!/^(?:\d{2})+$/.test(digits)) {
    throw new RangeError('O código de barras precisa de um número par de dígitos.');
  }
  const pairs = digits.match(/\d{2}/g) ?? [];
  return Array.from(START + pairs.map(interleave).join('') + STOP, (element) =>
    element === '1' ? WIDE : 1,
  );
}

export function drawBarcode(digits: string): BarcodeDrawing {
  let x = QUIET_ZONE;
  let path = '';
  barcodeElements(digits).forEach((size, index) => {
    if (index % 2 === 0) {
      path += `M${x} 0h${size}v1h-${size}z`;
    }
    x += size;
  });
  return { width: x + QUIET_ZONE, path };
}

/** O primeiro dígito do par vai nas barras, e o segundo, nos espaços entre elas. */
function interleave(pair: string): string {
  const [bars = '', spaces = ''] = Array.from(pair, (digit) => DIGITS[Number(digit)] ?? '');
  return Array.from(bars, (bar, index) => bar + spaces.charAt(index)).join('');
}
