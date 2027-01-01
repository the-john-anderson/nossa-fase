import { computed, inject, Service, signal } from '@angular/core';

import { BrowserStorage } from '../platform/browser-storage';

export const MUTED_KEY = 'nossafase.audio.mudo';
export const MUSIC_MUTED_KEY = 'nossafase.audio.sem-musica';

interface QuietChoice {
  readonly muted: boolean;
  /** `null` enquanto o convidado não mexe na música ali: vale a escolha do resto do site. */
  readonly musicMuted: boolean | null;
}

/**
 * Escolhas de som, lembradas entre visitas. O padrão é ligado: só fica mudo quem tocou na pílula
 * de áudio. Qualquer implementação de áudio compartilha estas.
 */
@Service()
export class AudioPreference {
  private readonly storage = inject(BrowserStorage);
  private readonly mutedState = signal(false);
  private readonly musicMutedState = signal(false);
  /** O som de uma página que nasce muda. `null` no resto do site. */
  private readonly quiet = signal<QuietChoice | null>(null);
  readonly muted = computed(() => this.quiet()?.muted ?? this.mutedState());
  readonly musicMuted = computed(() => this.quiet()?.musicMuted ?? this.musicMutedState());

  /** Chamado uma vez pelo app shell, depois da hidratação. */
  restore(): void {
    this.mutedState.set(this.storage.read(MUTED_KEY) === '1');
    this.musicMutedState.set(this.storage.read(MUSIC_MUTED_KEY) === '1');
  }

  /**
   * Página que nasce muda, como a do quadro no salão da festa. O que o convidado ligar nela vale só
   * nela: não é lembrado, e o resto do site volta com a escolha de sempre.
   */
  setQuiet(quiet: boolean): void {
    this.quiet.update((choice) => (quiet ? (choice ?? { muted: true, musicMuted: null }) : null));
  }

  toggleMute(): void {
    const muted = !this.muted();
    const quiet = this.quiet();
    if (quiet) {
      this.quiet.set({ ...quiet, muted });
      return;
    }
    this.mutedState.set(muted);
    this.storage.write(MUTED_KEY, muted ? '1' : '0');
  }

  toggleMusic(): void {
    const musicMuted = !this.musicMuted();
    const quiet = this.quiet();
    if (quiet) {
      this.quiet.set({ ...quiet, musicMuted });
      return;
    }
    this.musicMutedState.set(musicMuted);
    this.storage.write(MUSIC_MUTED_KEY, musicMuted ? '1' : '0');
  }
}
