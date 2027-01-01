import { cents } from '../../core/money/money';
import { QUADRO_MIN, QUADRO_TIERS, type QuadroTierId, tierFor } from './quadro-tiers';

const EDGES: readonly (readonly [string, number, QuadroTierId])[] = [
  ['0,01', 1, 'below'],
  ['4,99', 499, 'below'],
  ['5,00', 500, 'roots'],
  ['49,99', 4_999, 'roots'],
  ['50,00', 5_000, 'hearts'],
  ['149,99', 14_999, 'hearts'],
  ['150,00', 15_000, 'party'],
  ['499,99', 49_999, 'party'],
  ['500,00', 50_000, 'boss'],
  ['999,99', 99_999, 'boss'],
  ['1.000,00', 100_000, 'legendary'],
  ['50.000,00', 5_000_000, 'legendary'],
];

const reactionTo = (amount: number): string | undefined => tierFor(cents(amount))?.reaction;

describe('faixas de valor do quadro', () => {
  it.each(EDGES)('R$ %s cai na faixa certa', (_, amount, id) => {
    expect(tierFor(cents(amount))?.id).toBe(id);
  });

  it('sem valor, ou com zero, ninguém reage', () => {
    expect(tierFor(null)).toBeNull();
    expect(tierFor(cents(0))).toBeNull();
  });

  it('o menor presente é R$ 5,00, onde acaba a zoeira', () => {
    expect(QUADRO_MIN).toBe(500);
    expect(tierFor(QUADRO_MIN)?.id).not.toBe('below');
    expect(tierFor(cents(QUADRO_MIN - 1))?.id).toBe('below');
  });

  it('cada faixa tem a sua fala, e nenhuma se repete', () => {
    const reactions = QUADRO_TIERS.map(({ reaction }) => reaction.trim());
    expect(reactions).toHaveLength(6);
    expect(reactions).not.toContain('');
    expect(new Set(reactions).size).toBe(reactions.length);
  });

  it('as falas do valor baixo e de R$ 1.000 são as que o casal escolheu', () => {
    expect(reactionTo(200)).toBe(
      'Por nós, até R$ 1 já entrava no quadro — mas o site de pagamento faz bico abaixo de R$ 5,00!',
    );
    expect(reactionTo(100_000)).toBe(
      'Lendário! Já estamos escolhendo o melhor lugar da sala pra esse quadro!',
    );
  });

  it('nenhuma fala toca nos assuntos que o site evita', () => {
    for (const { reaction } of QUADRO_TIERS) {
      expect(reaction).not.toMatch(/av[oóôõ]|div[oó]rc|separa|pens[aã]o/i);
    }
  });

  it('quanto maior a faixa, maior a chuva de pixels; valor baixo não tem festa', () => {
    const [below, ...accepted] = QUADRO_TIERS.map(({ burst }) => burst);
    expect(below).toBeNull();
    const pieces = accepted.map((burst) => burst?.count ?? 0);
    expect(pieces[0]).toBeGreaterThan(0);
    expect(pieces).toEqual([...new Set(pieces)].sort((a, b) => a - b));
  });
});
