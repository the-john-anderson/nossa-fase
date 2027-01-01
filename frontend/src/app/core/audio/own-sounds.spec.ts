import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Button } from '../../shared';
import { AudioService } from './audio-service';
import { OWN_SOUNDS } from './own-sounds';
import { SilentAudio } from './silent-audio';

/** Como a ficha do produto: escolhe o som do próprio botão. */
@Component({
  imports: [Button],
  viewProviders: [OWN_SOUNDS],
  template: `<button pmButton type="button" (click)="audio.play('add-to-bag')">Pôr</button>`,
})
class Host {
  readonly audio = inject(AudioService);
}

describe('OWN_SOUNDS', () => {
  function open(): { host: Host; root: HTMLElement; site: SilentAudio } {
    TestBed.configureTestingModule({
      providers: [{ provide: AudioService, useExisting: SilentAudio }],
    });
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    return {
      host: fixture.componentInstance,
      root: fixture.nativeElement as HTMLElement,
      site: TestBed.inject(SilentAudio),
    };
  }

  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('cala só o clique que o botão de dentro tocaria dobrado', () => {
    const { root, site } = open();
    const play = vi.spyOn(site, 'play');
    root.querySelector('button')?.click();
    expect(play.mock.calls).toEqual([['add-to-bag']]);
  });

  it('o resto é o som do site: as mesmas escolhas, a mesma trilha e a mesma página muda', () => {
    const { host, site } = open();
    const { audio } = host;
    const calls = (['preload', 'playCoin', 'setScene', 'setQuiet'] as const).map((method) =>
      vi.spyOn(site, method),
    );
    audio.preload();
    audio.playCoin(120);
    audio.setScene('shop');
    audio.setQuiet(true);
    expect(calls.map(({ mock }) => mock.calls)).toEqual([[[]], [[120]], [['shop']], [[true]]]);
    expect([audio.muted(), site.muted()]).toEqual([true, true]);

    audio.setQuiet(false);
    audio.powerOn();
    audio.toggleMusic();
    expect([audio.unlocked(), audio.musicMuted(), site.musicMuted()]).toEqual([true, true, true]);
    audio.toggleMute();
    expect([audio.muted(), site.muted()]).toEqual([true, true]);
  });
});
