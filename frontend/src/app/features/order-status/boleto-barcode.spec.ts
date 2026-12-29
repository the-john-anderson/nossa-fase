import { barcodeElements, drawBarcode } from './boleto-barcode';

const BARCODE = '00193373700000001000500940144816060680935031';
/** Peso de cada elemento na norma: a soma dos dois largos dá o dígito, e 11 é o zero. */
const WEIGHTS = [1, 2, 4, 7, 0];

/** Lê os elementos como um leitor faria, sem usar a tabela de quem desenha. */
function read(elements: readonly number[]): string {
  const data = elements.slice(4, -3);
  let digits = '';
  for (let pair = 0; pair < data.length; pair += 10) {
    for (const offset of [0, 1]) {
      const sizes = WEIGHTS.map((_, position) => data[pair + position * 2 + offset]);
      expect(sizes.filter((size) => size === 3)).toHaveLength(2);
      const sum = WEIGHTS.reduce(
        (total, weight, position) => total + (sizes[position] === 3 ? weight : 0),
        0,
      );
      digits += sum === 11 ? '0' : String(sum);
    }
  }
  return digits;
}

describe('código de barras do boleto', () => {
  it('intercala o par: o primeiro dígito nas barras e o segundo nos espaços', () => {
    // 1 = 10001 nas barras, 2 = 01001 nos espaços.
    expect(barcodeElements('12')).toEqual([
      ...[1, 1, 1, 1],
      ...[3, 1, 1, 3, 1, 1, 1, 1, 3, 3],
      ...[3, 1, 1],
    ]);
  });

  it.each([BARCODE, '01234567890987654321', '55667788990011223344'])(
    '%s: lê de volta',
    (digits) => {
      expect(read(barcodeElements(digits))).toBe(digits);
    },
  );

  it('44 dígitos ocupam 405 elementos estreitos, mais 10 de margem de cada lado', () => {
    const { width, path } = drawBarcode(BARCODE);
    expect(width).toBe(425);
    const bars = path.split('M').slice(1);
    // 2 no início, 5 por par de dígitos e 2 no fim.
    expect(bars).toHaveLength(2 + 22 * 5 + 2);
    expect(bars[0]).toBe('10 0h1v1h-1z');
    expect(bars.at(-2)).toBe('410 0h3v1h-3z');
    expect(bars.at(-1)).toBe('414 0h1v1h-1z');
  });

  it.each(['123', '', '12a4'])('recusa "%s"', (digits) => {
    expect(() => barcodeElements(digits)).toThrow(RangeError);
  });
});
