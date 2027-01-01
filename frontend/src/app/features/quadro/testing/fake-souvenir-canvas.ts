/** Onde a tinta caiu, em pixels do canvas. */
export interface Box {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

export interface PaintedRect extends Box {
  readonly color: string;
}

interface Point {
  readonly x: number;
  readonly y: number;
}

/** Um `fillText`. A caixa é a das letras, do topo das maiúsculas ou acentos à cedilha ou perna. */
export interface PaintedText extends Box {
  readonly text: string;
  readonly fontSize: number;
  readonly baseline: number;
  /** Quanto a sombra, que faz o contorno, sai do lugar das letras. */
  readonly shadow: Point;
  /** O recorte que valia na hora. `null` se o texto podia ir até a borda da imagem. */
  readonly clip: Box | null;
}

/** Um `drawImage`: o que foi carimbado, quantas vezes maior e se o navegador podia borrar. */
export interface PaintedImage extends Box {
  readonly source: FakeBrush;
  readonly zoom: Point;
  readonly smooth: boolean;
}

/** O canvas que virou imagem, com tudo o que foi pintado nele. */
export interface Picture {
  readonly width: number;
  readonly height: number;
  readonly type: string | undefined;
  readonly brush: FakeBrush;
}

export interface Download {
  readonly file: string;
  /** `null` se o endereço do link já não levava a nenhuma imagem na hora do clique. */
  readonly picture: Picture | null;
}

/** Medidos no arquivo da Jersey 10, no corpo 1: maiúsculas, acentos, pernas e cedilha. */
const CAPITALS = 0.67;
const SMALL_ACCENT = 0.87;
const CAPITAL_ACCENT = 1;
const LEGS = 0.14;
const CEDILLA = 0.27;

/** Até onde a tinta vai acima e abaixo da linha de base no corpo 1. */
function inkBounds(text: string): readonly [number, number] {
  let above = CAPITALS;
  let below = 0;
  for (const letter of text) {
    if ((letter.codePointAt(0) ?? 0) > 0xff) {
      above = Math.max(above, CAPITAL_ACCENT);
      below = Math.max(below, CEDILLA);
      continue;
    }
    if (/[\u0300-\u030a]/.test(letter.normalize('NFD'))) {
      above = Math.max(above, /\p{Lu}/u.test(letter) ? CAPITAL_ACCENT : SMALL_ACCENT);
    }
    if (/ç/i.test(letter)) {
      below = Math.max(below, CEDILLA);
    } else if (/[gjpqyýÿQ,;(){}|/_]/.test(letter)) {
      below = Math.max(below, LEGS);
    }
  }
  return [above, below];
}

/** O que `save()` guarda e `restore()` devolve. */
const STATE = [
  'fillStyle',
  'globalAlpha',
  'imageSmoothingEnabled',
  'font',
  'textAlign',
  'textBaseline',
  'shadowColor',
  'shadowBlur',
  'shadowOffsetX',
  'shadowOffsetY',
  'zoom',
  'clipped',
] as const;

/** Contexto 2D de mentira: anota a tinta e respeita `save`, `restore`, `scale` e `clip`. */
export class FakeBrush {
  readonly rects: PaintedRect[] = [];
  readonly texts: PaintedText[] = [];
  readonly images: PaintedImage[] = [];

  fillStyle = '#000000';
  globalAlpha = 1;
  imageSmoothingEnabled = true;
  font = '10px sans-serif';
  textAlign: CanvasTextAlign = 'start';
  textBaseline: CanvasTextBaseline = 'alphabetic';
  shadowColor = 'transparent';
  shadowBlur = 0;
  shadowOffsetX = 0;
  shadowOffsetY = 0;

  zoom: Point = { x: 1, y: 1 };
  clipped: Box | null = null;

  private path: Box | null = null;
  private readonly saved: object[] = [];

  constructor(private readonly letterWidth: () => number) {}

  save(): void {
    this.saved.push(Object.fromEntries(STATE.map((key) => [key, this[key]])));
  }

  restore(): void {
    Object.assign(this, this.saved.pop());
  }

  scale(x: number, y: number): void {
    this.zoom = { x: this.zoom.x * x, y: this.zoom.y * y };
  }

  beginPath(): void {
    this.path = null;
  }

  rect(x: number, y: number, width: number, height: number): void {
    this.path = this.place(x, y, width, height);
  }

  clip(): void {
    this.clipped = this.path;
  }

  fillRect(x: number, y: number, width: number, height: number): void {
    this.rects.push({ ...this.place(x, y, width, height), color: this.fillStyle });
  }

  drawImage(
    image: HTMLCanvasElement,
    x: number,
    y: number,
    width = image.width,
    height = image.height,
  ): void {
    const source = brushes.get(image);
    if (!source) {
      throw new Error('Carimbaram um canvas em que ninguém pintou.');
    }
    this.images.push({
      ...this.place(x, y, width, height),
      source,
      zoom: { x: width / image.width, y: height / image.height },
      smooth: this.imageSmoothingEnabled,
    });
  }

  measureText(text: string): Pick<TextMetrics, 'width'> {
    return { width: Array.from(text).length * this.letterWidth() * this.fontSize() };
  }

  fillText(text: string, x: number, y: number): void {
    const fontSize = this.fontSize();
    const { width } = this.measureText(text);
    const left = x - width * { left: 0, start: 0, center: 0.5, right: 1, end: 1 }[this.textAlign];
    const [above, below] = this.textBaseline === 'alphabetic' ? inkBounds(text) : [0.5, 0.5];
    this.texts.push({
      text,
      fontSize,
      baseline: y,
      left,
      top: y - above * fontSize,
      right: left + width,
      bottom: y + below * fontSize,
      shadow: { x: this.shadowOffsetX, y: this.shadowOffsetY },
      clip: this.clipped,
    });
  }

  /** O navegador ignora em silêncio uma fonte mal escrita, e o texto sairia do tamanho errado. */
  private fontSize(): number {
    const size = Number(/^([\d.]+)px /.exec(this.font)?.[1]);
    if (!(size > 0)) {
      throw new Error(`Fonte que o canvas não entende: "${this.font}".`);
    }
    return size;
  }

  private place(x: number, y: number, width: number, height: number): Box {
    const { x: across, y: down } = this.zoom;
    return {
      left: x * across,
      top: y * down,
      right: (x + width) * across,
      bottom: (y + height) * down,
    };
  }
}

const brushes = new WeakMap<HTMLCanvasElement, FakeBrush>();

/**
 * O ateliê da lembrança, do canvas ao arquivo baixado. O jsdom não desenha, não tem
 * `document.fonts` e não baixa nada, então aqui tudo isso é anotado.
 */
export class FakeSouvenirStudio {
  /** Largura de cada letra no corpo 1. Quem mede de verdade é o navegador; aqui, o teste escolhe. */
  letterWidth = 0.54;
  readonly downloads: Download[] = [];
  /** Endereços temporários que ainda seguram uma imagem na memória do celular. */
  readonly held = new Map<string, Picture>();
  readonly loadFont = vi.fn<(font: string, text: string) => Promise<readonly FontFace[]>>();

  install(): void {
    const { downloads, held } = this;
    const pictures = new WeakMap<object, Picture>();
    const letterWidth = (): number => this.letterWidth;
    let count = 0;

    this.loadFont.mockResolvedValue([]);
    Object.defineProperty(document, 'fonts', {
      configurable: true,
      value: { load: this.loadFont },
    });
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (
      this: HTMLCanvasElement,
    ) {
      const brush = brushes.get(this) ?? new FakeBrush(letterWidth);
      brushes.set(this, brush);
      return brush as unknown as RenderingContext;
    });
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (
      this: HTMLCanvasElement,
      done,
      type,
    ) {
      const brush = brushes.get(this);
      const blob = new Blob(['png']);
      if (brush) {
        pictures.set(blob, { width: this.width, height: this.height, type, brush });
      }
      done(blob);
    });
    vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
      const picture = pictures.get(blob);
      const url = `blob:lembranca/${++count}`;
      if (picture) {
        held.set(url, picture);
      }
      return url;
    });
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url) => {
      held.delete(url);
    });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloads.push({ file: this.download, picture: held.get(this.href) ?? null });
    });
  }

  uninstall(): void {
    Reflect.deleteProperty(document, 'fonts');
    vi.restoreAllMocks();
  }
}
