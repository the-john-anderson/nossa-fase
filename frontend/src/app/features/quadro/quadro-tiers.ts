import { cents, type Cents } from '../../core/money/money';
import { type BurstLook, type IconName } from '../../shared';
import { type CouplePose } from '../../shared/ui/couple';

/** Menor presente do quadro: o Asaas não cobra menos do que isso. */
export const QUADRO_MIN = cents(500);

export type QuadroTierId = 'below' | 'roots' | 'hearts' | 'party' | 'boss' | 'legendary';

/** Quantos pedaços voam, até onde e com que cara. */
export interface TierBurst {
  readonly count: number;
  readonly spread: number;
  readonly look?: BurstLook;
}

/** Como o quadro reage a um valor. O tamanho do nome nunca entra aqui: é o mesmo para todos. */
export interface QuadroTier {
  readonly id: QuadroTierId;
  /** Menor valor da faixa. */
  readonly from: Cents;
  readonly reaction: string;
  readonly pose: CouplePose;
  /** Enfeites dos dois lados da foto: contam a reação também a quem reduziu o movimento. */
  readonly charms: readonly [IconName, IconName];
  /** Sem chuva de pixels, a faixa não é de festa. */
  readonly burst: TierBurst | null;
}

const HEARTS: BurstLook = {
  colors: ['var(--md-tertiary)', 'var(--md-primary)', 'var(--md-inverse-surface)'],
  icons: ['heart', 'star'],
};
const GOLD: BurstLook = {
  colors: ['#ffd23f', '#fff3b8', '#d99a1c'],
  icons: ['star', 'crown', 'coin'],
};

/** Da menor para a maior. */
export const QUADRO_TIERS: readonly QuadroTier[] = [
  {
    id: 'below',
    from: cents(1),
    reaction:
      'Por nós, até R$ 1 já entrava no quadro — mas o site de pagamento faz bico abaixo de R$ 5,00!',
    pose: 'surprised',
    charms: ['alert', 'alert'],
    burst: null,
  },
  {
    id: 'roots',
    from: QUADRO_MIN,
    reaction: 'Presente raiz! Já garante seu nome gigante na nossa parede.',
    pose: 'hold',
    charms: ['heart', 'heart'],
    burst: { count: 14, spread: 130 },
  },
  {
    id: 'hearts',
    from: cents(5_000),
    reaction: 'Golpe crítico de carinho! Nosso coração acabou de subir de nível.',
    pose: 'front',
    charms: ['heart', 'star'],
    burst: { count: 22, spread: 160, look: HEARTS },
  },
  {
    id: 'party',
    from: cents(15_000),
    reaction: 'Festa na mesa! A pista abriu e a gente já está dançando por sua causa.',
    pose: 'cheer',
    charms: ['music', 'star'],
    burst: { count: 32, spread: 190 },
  },
  {
    id: 'boss',
    from: cents(50_000),
    reaction: 'Nível chefe desbloqueado! Sua mesa acaba de virar área VIP da festa.',
    pose: 'cheer',
    charms: ['crown', 'music'],
    burst: { count: 44, spread: 230 },
  },
  {
    id: 'legendary',
    from: cents(100_000),
    reaction: 'Lendário! Já estamos escolhendo o melhor lugar da sala pra esse quadro!',
    pose: 'cheer',
    charms: ['crown', 'crown'],
    burst: { count: 56, spread: 260, look: GOLD },
  },
];

/** A faixa de um valor, ou `null` enquanto não há valor nenhum. */
export function tierFor(amount: Cents | null): QuadroTier | null {
  return amount === null ? null : (QUADRO_TIERS.findLast(({ from }) => from <= amount) ?? null);
}
