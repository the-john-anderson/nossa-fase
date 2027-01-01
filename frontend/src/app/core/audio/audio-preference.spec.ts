import { TestBed } from '@angular/core/testing';

import { AudioPreference, MUSIC_MUTED_KEY, MUTED_KEY } from './audio-preference';

describe('AudioPreference na página que nasce muda', () => {
  let preference: AudioPreference;

  const choice = (): boolean[] => [preference.muted(), preference.musicMuted()];
  const saved = (): (string | null)[] =>
    [MUTED_KEY, MUSIC_MUTED_KEY].map((key) => localStorage.getItem(key));

  beforeEach(() => {
    localStorage.clear();
    preference = TestBed.inject(AudioPreference);
  });

  it('cala sem gravar nada, e na saída volta a escolha do site', () => {
    preference.setQuiet(true);
    expect(choice()).toEqual([true, false]);
    preference.setQuiet(false);
    expect(choice()).toEqual([false, false]);
    expect(saved()).toEqual([null, null]);
  });

  it('o que o convidado muda ali vale entre as telas da área, e só nesta passagem', () => {
    preference.toggleMusic();
    preference.setQuiet(true);
    preference.toggleMute();
    preference.toggleMusic();
    expect(choice()).toEqual([false, false]);
    // De /quadro para /quadro/pedido/:id, a casca pede de novo.
    preference.setQuiet(true);
    expect(choice()).toEqual([false, false]);

    preference.setQuiet(false);
    expect(choice()).toEqual([false, true]);
    expect(saved()).toEqual([null, '1']);
    preference.setQuiet(true);
    expect(choice()).toEqual([true, true]);
  });

  it('a escolha guardada, que chega depois do primeiro desenho, não liga o som ali', () => {
    localStorage.setItem(MUTED_KEY, '0');
    localStorage.setItem(MUSIC_MUTED_KEY, '1');
    preference.setQuiet(true);
    preference.restore();
    expect(choice()).toEqual([true, true]);
    preference.setQuiet(false);
    expect(choice()).toEqual([false, true]);
  });
});
