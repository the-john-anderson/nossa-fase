import { cents } from '../../core/money/money';
import { canSplit, evenShare, maskAmount, splitProblem, splitTotal } from './card-split';

const MIN = cents(500);

describe('divisão entre dois cartões', () => {
  it.each([
    ['', ''],
    ['0,00', ''],
    ['1', '0,01'],
    ['0,012', '0,12'],
    ['16000', '160,00'],
    ['160,0', '16,00'],
    ['1.234,567', '12.345,67'],
    ['R$ 200,50', '200,50'],
    ['99999999999', '9.999.999,99'],
  ])('máscara: %j vira %j', (typed, masked) => {
    expect(maskAmount(typed)).toBe(masked);
  });

  it.each([1000, 1001, 32_000, 99_999])('a metade de %i centavos é inteira', (total) => {
    const first = evenShare(cents(total));
    expect(Number.isInteger(first)).toBe(true);
    expect(total - first * 2).toBe(total % 2);
  });

  it.each([
    ['200,00', [20_000, 12_000]],
    ['', [0, 32_000]],
    ['999,00', [32_000, 0]],
  ])('com %j no primeiro, as partes sempre somam o total', (typed, parts) => {
    expect(splitTotal(cents(32_000), typed)).toEqual(parts);
  });

  it('o mínimo vale para os dois lados', () => {
    const problem = (typed: string): string | null => splitProblem(cents(32_000), MIN, typed);
    expect(problem('5,00')).toBeNull();
    expect(problem('315,00')).toBeNull();
    expect(problem('4,99')).toContain('pelo menos R$\u00a05,00');
    expect(problem('315,01')).toContain('a R$\u00a0315,00');
    expect(problem('')).toBe('Informe o valor do primeiro cartão.');
  });

  it('abaixo de dois mínimos não há o que dividir', () => {
    expect([canSplit(cents(999), MIN), canSplit(cents(1000), MIN)]).toEqual([false, true]);
    expect(splitProblem(cents(999), MIN, '4,99')).toContain('pelo menos R$\u00a010,00');
  });
});
