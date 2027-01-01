import { Component, viewChild } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { type JSAnimation } from 'animejs';
import { type MockInstance } from 'vitest';

import { iconPath } from '../ui/icon-paths';
import { Motion } from './motion';
import { PixelBurst } from './pixel-burst';

@Component({ imports: [PixelBurst], template: '<pm-pixel-burst />' })
class Host {
  readonly burst = viewChild.required(PixelBurst);
}

describe('PixelBurst', () => {
  let fixture: ComponentFixture<Host>;
  let play: MockInstance<Motion['play']>;

  async function open(reduced = false): Promise<PixelBurst> {
    vi.stubGlobal('matchMedia', () => Object.assign(new EventTarget(), { matches: reduced }));
    play = vi.spyOn(TestBed.inject(Motion), 'play');
    fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    return fixture.componentInstance.burst();
  }

  const host = (): Element | null =>
    (fixture.nativeElement as HTMLElement).querySelector('pm-pixel-burst');
  const pieces = (): HTMLElement[] => Array.from(host()?.querySelectorAll('i') ?? []);

  function animation(index: number): JSAnimation {
    const result = play.mock.results[index];
    if (result?.type !== 'return' || result.value === null) {
      throw new Error(`A explosão ${index} não animou`);
    }
    return result.value;
  }

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('solta vinte quadrados nas cores da festa, ou a quantidade pedida', async () => {
    const burst = await open();
    burst.fire();
    expect(pieces()).toHaveLength(20);
    expect(new Set(pieces().map(({ style }) => style.background)).size).toBe(5);
    expect(host()?.querySelector('svg')).toBeNull();
    // Enfeite: o leitor de tela não passa por ele.
    expect(host()?.getAttribute('aria-hidden')).toBe('true');
    burst.fire(44, 260);
    expect(pieces()).toHaveLength(64);
  });

  it('usa só as cores e os desenhos pedidos, em rodízio', async () => {
    const burst = await open();
    burst.fire(5, 100, { colors: ['red', 'gold', 'white'], icons: ['heart', 'star'] });
    expect(
      pieces().map((piece) => [piece.style.color, piece.querySelector('path')?.getAttribute('d')]),
    ).toEqual([
      ['red', iconPath('heart')],
      ['gold', iconPath('star')],
      ['white', iconPath('heart')],
      ['red', iconPath('star')],
      ['gold', iconPath('heart')],
    ]);
  });

  it('sem desenhos, a cor pedida pinta os quadrados', async () => {
    const burst = await open();
    burst.fire(3, 100, { colors: ['red', 'gold'], icons: [] });
    expect(pieces().map(({ style }) => style.background)).toEqual(['red', 'gold', 'red']);
  });

  it('cada explosão recolhe só os próprios pedaços quando acaba', async () => {
    const burst = await open();
    burst.fire(3);
    burst.fire(4);
    animation(0).complete();
    expect(pieces()).toHaveLength(4);
    animation(1).complete();
    expect(pieces()).toHaveLength(0);
  });

  it('para a animação que ainda corre quando a tela sai', async () => {
    const burst = await open();
    burst.fire();
    burst.fire();
    fixture.destroy();
    expect([animation(0).cancelled, animation(1).cancelled]).toEqual([true, true]);
  });

  it('com movimento reduzido não solta nada', async () => {
    const burst = await open(true);
    burst.fire(30);
    expect(pieces()).toHaveLength(0);
    expect(play).not.toHaveBeenCalled();
  });
});
