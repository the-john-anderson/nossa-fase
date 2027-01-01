import { DOCUMENT, isPlatformBrowser } from '@angular/common';
import { inject, PLATFORM_ID, Service } from '@angular/core';

import { COUPLE_FRAME, COUPLE_PALETTE, JOHN, LAILA } from '../../shared/art/couple-sprites';
import { paintPixels, type PixelRows } from '../../shared/art/pixel-art';
import { WORLD } from '../../shared/art/world-palette';
import { fitName, GENERIC_NAME, NAME_LINE_HEIGHT, nameHeight, tidyName } from './quadro-name';
import { CROWD_NAMES, WEDDING_DATE } from './quadro-scene';

export const SOUVENIR_FILE = 'quadro-john-e-laila.png';
/** Retrato 4:5, bom para a galeria do celular e para os Stories. */
export const SOUVENIR_SIZE = { width: 1080, height: 1350 } as const;

/** Um pixel do desenho. Tudo que não é letra cai nesta grade. */
const PX = 6;
const FONT = '"Jersey 10", ui-monospace, monospace';
const PAPER = { x: 66, y: 66, width: 948, height: 1218 } as const;
const PHOTO = { x: 260, y: 156, width: 560, height: 432 } as const;
/** Pixels da tela por pixel dos noivos. */
const COUPLE_SCALE = 8;
/** O download lê o endereço depois do clique: soltá-lo na hora cancelaria o arquivo no Safari. */
const RELEASE_MS = 60_000;

const DUSK = [
  '#5c3478',
  '#74407a',
  '#8d4b7b',
  '#a5537c',
  '#c65a7c',
  '#e07a6c',
  '#f5985f',
  '#ffb25c',
];
const HEART: PixelRows = ['.##.##.', '#######', '#######', '.#####.', '..###..', '...#...'];

type Brush = CanvasRenderingContext2D;

/** A lembrança do quadro em PNG, desenhada no aparelho do convidado: nada sobe para o servidor. */
@Service()
export class QuadroSouvenir {
  private readonly document = inject(DOCUMENT);
  private readonly isBrowser = isPlatformBrowser(inject(PLATFORM_ID));

  /** `name` é o texto do convidado, ou `null`. Rejeita se o navegador não gerar a imagem. */
  async download(name: string | null): Promise<void> {
    if (!this.isBrowser) {
      return;
    }
    const shown = tidyName(name ?? '') || GENERIC_NAME;
    // Sem esperar a fonte, o canvas escreveria com a do sistema. Se ela não vier, vai a do sistema.
    await this.document.fonts.load(`${PX}px ${FONT}`, shown).catch(() => []);
    const url = URL.createObjectURL(await this.paint(shown));
    const link = this.document.createElement('a');
    link.href = url;
    link.download = SOUVENIR_FILE;
    link.click();
    setTimeout(() => {
      URL.revokeObjectURL(url);
    }, RELEASE_MS);
  }

  private async paint(name: string): Promise<Blob> {
    const canvas = this.document.createElement('canvas');
    Object.assign(canvas, SOUVENIR_SIZE);
    const brush = brushOf(canvas);
    paintFrame(brush);
    paintCrowd(brush);
    paintPolaroid(brush, this.couple());
    paintName(brush, name);
    const blob = await new Promise<Blob | null>((resolve) => {
      canvas.toBlob(resolve, 'image/png');
    });
    if (!blob) {
      throw new Error('O navegador não gerou o PNG do quadro.');
    }
    return blob;
  }

  /** Os noivos em tamanho natural: cada pixel deles vira um só, e o carimbo os amplia sem borrar. */
  private couple(): HTMLCanvasElement {
    const canvas = this.document.createElement('canvas');
    canvas.width = COUPLE_FRAME.width * 2;
    canvas.height = COUPLE_FRAME.height;
    const brush = brushOf(canvas);
    paintPixels(brush, JOHN.cheer, COUPLE_PALETTE);
    paintPixels(brush, LAILA.cheer, COUPLE_PALETTE, COUPLE_FRAME.width);
    return canvas;
  }
}

function brushOf(canvas: HTMLCanvasElement): Brush {
  const brush = canvas.getContext('2d');
  if (!brush) {
    throw new Error('Este navegador não tem Canvas 2D.');
  }
  brush.imageSmoothingEnabled = false;
  return brush;
}

function fill(
  brush: Brush,
  color: string,
  x: number,
  y: number,
  width: number,
  height: number,
): void {
  brush.fillStyle = color;
  brush.fillRect(x, y, width, height);
}

/** Tábuas com veio: na horizontal em cima e embaixo, na vertical dos lados. */
function paintFrame(brush: Brush): void {
  const { width, height } = SOUVENIR_SIZE;
  const board = PAPER.x - 2 * PX;
  fill(brush, WORLD.ink, 0, 0, width, height);
  fill(brush, WORLD.wood, PX, PX, width - 2 * PX, height - 2 * PX);
  for (let line = 0; line < board; line += 3 * PX) {
    const color = line % (6 * PX) === 0 ? '#b87a4a' : '#7d4829';
    const near = PX + line;
    fill(brush, color, PX, near, width - 2 * PX, PX);
    fill(brush, color, PX, height - near - PX, width - 2 * PX, PX);
    fill(brush, color, near, PAPER.y, PX, PAPER.height);
    fill(brush, color, width - near - PX, PAPER.y, PX, PAPER.height);
  }
  fill(brush, WORLD.ink, PAPER.x - PX, PAPER.y - PX, PAPER.width + 2 * PX, PAPER.height + 2 * PX);
  fill(brush, WORLD.wall, PAPER.x, PAPER.y, PAPER.width, PAPER.height);
}

function paintCrowd(brush: Brush): void {
  const lineHeight = 7 * PX;
  brush.save();
  brush.beginPath();
  brush.rect(PAPER.x, PAPER.y, PAPER.width, PAPER.height);
  brush.clip();
  brush.font = `32px ${FONT}`;
  brush.textAlign = 'center';
  brush.textBaseline = 'middle';
  brush.fillStyle = WORLD.woodDark;
  brush.globalAlpha = 0.42;
  for (let row = 0; row * lineHeight < PAPER.height; row++) {
    // Cada linha começa em outro nome e passa das bordas dos dois lados.
    const start = (row * 5) % CROWD_NAMES.length;
    const names = [...CROWD_NAMES.slice(start), ...CROWD_NAMES.slice(0, start)].slice(0, 9);
    brush.fillText(names.join(' • '), SOUVENIR_SIZE.width / 2, PAPER.y + (row + 0.5) * lineHeight);
  }
  brush.restore();
}

function paintPolaroid(brush: Brush, couple: HTMLCanvasElement): void {
  const { x, y, width, height } = PHOTO;
  const border = 5 * PX;
  const caption = 17 * PX;
  const outer = { width: width + 2 * border, height: height + border + caption };
  brush.save();
  brush.globalAlpha = 0.35;
  fill(brush, WORLD.ink, x - border, y - border + 2 * PX, outer.width, outer.height);
  brush.restore();
  fill(
    brush,
    WORLD.ink,
    x - border - PX,
    y - border - PX,
    outer.width + 2 * PX,
    outer.height + 2 * PX,
  );
  fill(brush, '#fffdf7', x - border, y - border, outer.width, outer.height);

  const band = height / DUSK.length;
  for (const [index, color] of DUSK.entries()) {
    fill(brush, color, x, y + index * band, width, band);
  }
  fill(brush, '#3f8a45', x, y + height - 4 * PX, width, 4 * PX);
  brush.drawImage(
    couple,
    x + (width - couple.width * COUPLE_SCALE) / 2,
    y + height - couple.height * COUPLE_SCALE,
    couple.width * COUPLE_SCALE,
    couple.height * COUPLE_SCALE,
  );
  const heart = { '#': '#ff93b4' };
  brush.save();
  brush.scale(PX, PX);
  paintPixels(brush, HEART, heart, x / PX + 3, y / PX + 3);
  paintPixels(brush, HEART, heart, (x + width) / PX - 10, y / PX + 3);
  brush.restore();

  brush.font = `88px ${FONT}`;
  brush.textAlign = 'center';
  brush.textBaseline = 'middle';
  brush.fillStyle = '#2a1e3d';
  brush.fillText(WEDDING_DATE, SOUVENIR_SIZE.width / 2, y + height + caption / 2);
}

/** A faixa atravessa a moldura de ponta a ponta: de tão grande, o nome não cabe no quadro. */
function paintName(brush: Brush, name: string): void {
  const { width } = SOUVENIR_SIZE;
  const room = width * 0.92;
  const fit = fitName(name);
  const { lines, size, above } = fit;
  brush.font = `${size * room}px ${FONT}`;
  // A tabela de larguras não conhece as letras de outros alfabetos: aqui dá para medir de verdade.
  const widest = Math.max(...lines.map((line) => brush.measureText(line).width));
  const fontSize = size * room * Math.min(1, room / widest);
  const height = snap(nameHeight(fit) * fontSize + 6 * PX);
  const top = snap(1004 - height / 2);

  brush.save();
  brush.globalAlpha = 0.45;
  fill(brush, WORLD.ink, 0, top + height, width, 2 * PX);
  brush.restore();
  fill(brush, WORLD.ink, 0, top - PX, width, height + 2 * PX);
  fill(brush, WORLD.roofRed, 0, top, width, height);
  fill(brush, WORLD.roofRedDark, 0, top + snap(height / 2), width, height - snap(height / 2));

  brush.font = `${fontSize}px ${FONT}`;
  brush.textAlign = 'center';
  brush.textBaseline = 'alphabetic';
  brush.fillStyle = '#ffe08a';
  let lineTop = top + 3 * PX;
  for (const [index, line] of lines.entries()) {
    lineTop += (above[index] ?? 0) * fontSize;
    // As maiúsculas ocupam 0,68 do corpo da letra: assim elas ficam no meio da linha.
    const baseline = lineTop + (NAME_LINE_HEIGHT / 2 + 0.34) * fontSize;
    stampText(brush, line, width / 2, baseline, Math.max(3, fontSize * 0.03));
    lineTop += NAME_LINE_HEIGHT * fontSize;
  }
}

/** Contorno duro de tinta por sombras: um emoji ganha a silhueta, e não oito cópias dele mesmo. */
function stampText(brush: Brush, text: string, x: number, y: number, outline: number): void {
  brush.save();
  brush.shadowColor = WORLD.ink;
  brush.shadowBlur = 0;
  for (const [left, down] of [
    [-1, -1],
    [0, -1],
    [1, -1],
    [-1, 0],
    [1, 0],
    [-1, 2],
    [0, 2],
    [1, 2],
  ] as const) {
    brush.shadowOffsetX = left * outline;
    brush.shadowOffsetY = down * outline;
    brush.fillText(text, x, y);
  }
  brush.restore();
}

function snap(length: number): number {
  return Math.round(length / PX) * PX;
}
