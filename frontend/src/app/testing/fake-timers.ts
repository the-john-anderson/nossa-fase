import { engine } from 'animejs';

/**
 * No jsdom 31, o RenderingScheduler agenda quadros, foco e estilos num único `setTimeout` de
 * 16,67 ms. Desmontar o relógio falso com esse timer pendente deixa o agendador preso num ID
 * descartado, travando `requestAnimationFrame` no resto do worker (inclusive em outros arquivos
 * quando `isolate` está desligado).
 *
 * Pausar o motor do Anime.js antes de avançar um quadro impede que ele reagende um novo frame
 * enquanto o `performance.now()` real ainda não avançou; depois de devolver o relógio real,
 * o motor volta a rodar normalmente.
 */
export function restoreRealTimers(): void {
  if (!vi.isFakeTimers()) {
    return;
  }
  const wasPaused = engine.paused;
  engine.pause();
  vi.advanceTimersByTime(20);
  vi.useRealTimers();
  if (!wasPaused) {
    engine.resume();
  }
}
