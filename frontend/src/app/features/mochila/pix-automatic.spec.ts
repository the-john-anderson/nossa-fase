import { cents } from '../../core/money/money';
import { jokesIn } from '../../testing/serious-text';
import {
  canUsePixAutomatic,
  pixAutomaticAmounts,
  pixAutomaticEndMonth,
  pixAutomaticOptions,
} from './pix-automatic';

describe('pix-automatic', () => {
  describe('pixAutomaticAmounts', () => {
    it.each([
      [60_000, 6, 10_000, 10_000],
      [10_000, 3, 3334, 3333],
      [10_000, 6, 1670, 1666],
      [1001, 2, 501, 500],
      [37_000, 3, 12_334, 12_333],
    ])(
      'total %i em %ix: 1ª de %i e demais de %i, somando exatamente o total',
      (total, count, first, rest) => {
        const result = pixAutomaticAmounts(cents(total), count);
        expect(result).toEqual({ first: cents(first), rest: cents(rest) });
        expect(result.first + result.rest * (count - 1)).toBe(total);
      },
    );

    it('rejeita menos de 2 parcelas ou número não inteiro', () => {
      expect(() => pixAutomaticAmounts(cents(10_000), 1)).toThrow(RangeError);
      expect(() => pixAutomaticAmounts(cents(10_000), 0)).toThrow(RangeError);
      expect(() => pixAutomaticAmounts(cents(10_000), 2.5)).toThrow(RangeError);
    });
  });

  describe('canUsePixAutomatic e pixAutomaticOptions', () => {
    it('abaixo de 2x o piso devolve lista vazia', () => {
      expect(canUsePixAutomatic(cents(999), cents(500), 12)).toBe(false);
      expect(pixAutomaticOptions(cents(999), cents(500), 12)).toEqual([]);
      expect(canUsePixAutomatic(cents(10_000), cents(500), 1)).toBe(false);
      expect(pixAutomaticOptions(cents(10_000), cents(500), 1)).toEqual([]);
    });

    it('respeita o piso por parcela e o teto máximo', () => {
      expect(pixAutomaticOptions(cents(1000), cents(500), 12).map((o) => o.count)).toEqual([2]);
      expect(pixAutomaticOptions(cents(2500), cents(500), 12).map((o) => o.count)).toEqual([
        2, 3, 4, 5,
      ]);
      expect(pixAutomaticOptions(cents(100_000), cents(500), 12).map((o) => o.count)).toEqual([
        2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
      ]);
      expect(pixAutomaticOptions(cents(100), cents(0), 4).map((o) => o.count)).toEqual([2, 3, 4]);
    });

    it('formata divisões exatas e com resto de centavos sem texto informal', () => {
      const options = pixAutomaticOptions(cents(10_000), cents(500), 6);
      const two = options.find((o) => o.count === 2);
      const three = options.find((o) => o.count === 3);
      const four = options.find((o) => o.count === 4);
      const six = options.find((o) => o.count === 6);

      expect(two).toEqual({
        count: 2,
        first: cents(5000),
        rest: cents(5000),
        label: '2x de R$\u00a050,00 (sem juros)',
        uneven: false,
      });
      expect(three).toEqual({
        count: 3,
        first: cents(3334),
        rest: cents(3333),
        label: '3x — 1ª de R$\u00a033,34 + 2x de R$\u00a033,33',
        uneven: true,
      });
      expect(four?.label).toBe('4x de R$\u00a025,00 (sem juros)');
      expect(six?.label).toBe('6x — 1ª de R$\u00a016,70 + 5x de R$\u00a016,66');
      for (const option of options) {
        expect(jokesIn(option.label)).toEqual([]);
      }
    });
  });

  describe('pixAutomaticEndMonth', () => {
    it.each([
      ['2026-12-31T15:00:00Z', 3, '02/2027'],
      ['2026-01-31T15:00:00Z', 2, '02/2026'],
      ['2026-01-01T01:00:00Z', 2, '01/2026'],
      ['2026-05-15T15:00:00Z', 12, '04/2027'],
    ])('em %s com %ix termina em %s', (iso, count, expected) => {
      expect(pixAutomaticEndMonth(count, new Date(iso))).toBe(expected);
    });

    it('rejeita contagem inválida', () => {
      expect(() => pixAutomaticEndMonth(1)).toThrow(RangeError);
    });
  });
});
