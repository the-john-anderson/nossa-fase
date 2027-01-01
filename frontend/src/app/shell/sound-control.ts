import { Component, computed, inject } from '@angular/core';

import { AudioService } from '../core/audio/audio-service';
import { Icon } from '../shared';

/** Os dois botões de som do site: Mudo cala tudo e Música cala só a trilha. */
@Component({
  selector: 'app-sound-control',
  imports: [Icon],
  template: `
    <section class="pill audio" aria-label="Som">
      <button type="button" class="mute" [attr.aria-pressed]="audio.muted()" (click)="toggleMute()">
        <pm-icon [name]="audio.muted() ? 'mute' : 'sound'" /><span class="sr-only">Mudo</span>
      </button>
      <button
        type="button"
        class="music"
        [attr.aria-pressed]="musicOn()"
        [disabled]="audio.muted()"
        (click)="toggleMusic()"
      >
        <pm-icon [name]="musicOn() ? 'music' : 'music-off'" /><span class="sr-only">Música</span>
      </button>
    </section>
  `,
  styleUrls: ['./pill.css', './sound-control.css'],
})
export class SoundControl {
  protected readonly audio = inject(AudioService);
  protected readonly musicOn = computed(() => !this.audio.muted() && !this.audio.musicMuted());

  protected toggleMute(): void {
    this.audio.toggleMute();
    this.audio.play('click');
  }

  protected toggleMusic(): void {
    this.audio.toggleMusic();
    this.audio.play('click');
  }
}
