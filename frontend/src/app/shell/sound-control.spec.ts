import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { AudioService } from '../core/audio/audio-service';
import { SilentAudio } from '../core/audio/silent-audio';
import { type IconName } from '../shared';
import { iconPath } from '../shared/ui/icon-paths';
import { SoundControl } from './sound-control';

describe('SoundControl', () => {
  let fixture: ComponentFixture<SoundControl>;
  let root: HTMLElement;
  let audio: AudioService;

  function open(quiet = false): void {
    TestBed.configureTestingModule({
      providers: [{ provide: AudioService, useExisting: SilentAudio }],
    });
    audio = TestBed.inject(AudioService);
    audio.setQuiet(quiet);
    fixture = TestBed.createComponent(SoundControl);
    root = fixture.nativeElement as HTMLElement;
    fixture.detectChanges();
  }

  function button(name: string): HTMLButtonElement {
    const found = Array.from(root.querySelectorAll('button')).find(
      ({ textContent }) => textContent === name,
    );
    if (!found) {
      throw new Error(`Não achei "${name}"`);
    }
    return found;
  }

  function press(name: string): void {
    button(name).click();
    fixture.detectChanges();
  }

  const pressed = (): (string | null)[] =>
    ['Mudo', 'Música'].map((name) => button(name).getAttribute('aria-pressed'));

  const drawn = (): (string | null | undefined)[] =>
    ['Mudo', 'Música'].map((name) => button(name).querySelector('path')?.getAttribute('d'));

  const icons = (...names: IconName[]): string[] => names.map((name) => iconPath(name));

  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('é uma região com nome e dois botões de verdade, na ordem do Tab', () => {
    open();
    expect(root.querySelector('section')?.getAttribute('aria-label')).toBe('Som');
    const buttons = Array.from(root.querySelectorAll('button'));
    expect(buttons.map(({ textContent, type }) => [textContent, type])).toEqual([
      ['Mudo', 'button'],
      ['Música', 'button'],
    ]);
    for (const control of buttons) {
      control.focus();
      expect(document.activeElement).toBe(control);
    }
  });

  it('o Mudo cala tudo, trava a Música e devolve o que estava ligado', () => {
    open();
    expect(pressed()).toEqual(['false', 'true']);
    expect(drawn()).toEqual(icons('sound', 'music'));

    button('Mudo').focus();
    press('Mudo');
    expect(pressed()).toEqual(['true', 'false']);
    expect(drawn()).toEqual(icons('mute', 'music-off'));
    expect(button('Música').disabled).toBe(true);
    // O botão clicado continua lá, com o foco: dá para desfazer na mesma tecla.
    expect(document.activeElement).toBe(button('Mudo'));

    press('Mudo');
    expect(pressed()).toEqual(['false', 'true']);
    expect(button('Música').disabled).toBe(false);
  });

  it('a Música cala só a trilha e continua desligada depois de um Mudo', () => {
    open();
    press('Música');
    expect(pressed()).toEqual(['false', 'false']);
    expect(drawn()).toEqual(icons('sound', 'music-off'));
    expect([audio.muted(), audio.musicMuted()]).toEqual([false, true]);

    press('Mudo');
    press('Mudo');
    expect(pressed()).toEqual(['false', 'false']);
  });

  it('confirma com um clique depois de trocar, para soar ao ligar e calar ao desligar', () => {
    open();
    const heard: (string | boolean)[][] = [];
    vi.spyOn(audio, 'play').mockImplementation((effect) => {
      heard.push([effect, audio.muted(), audio.musicMuted()]);
    });
    press('Mudo');
    press('Mudo');
    press('Música');
    expect(heard).toEqual([
      ['click', true, false],
      ['click', false, false],
      ['click', false, true],
    ]);
  });

  it('numa página que nasce muda já aparece apertado, e um toque liga o som ali', () => {
    open(true);
    expect(pressed()).toEqual(['true', 'false']);
    expect(button('Música').disabled).toBe(true);
    press('Mudo');
    expect(pressed()).toEqual(['false', 'true']);
  });
});
