import jsQR from 'jsqr';

interface DetectedBarcode {
  readonly rawValue?: string;
}

interface BarcodeDetectorLike {
  detect(source: HTMLVideoElement): Promise<readonly DetectedBarcode[]>;
}

type BarcodeDetectorConstructor = new (options?: {
  readonly formats?: readonly string[];
}) => BarcodeDetectorLike;

type GlobalWithBarcodeDetector = typeof globalThis & {
  readonly BarcodeDetector?: BarcodeDetectorConstructor;
};

const SCAN_INTERVAL_MS = 250;

export type QrScanEngine = 'barcode-detector' | 'jsqr';

/**
 * Lê QR Codes da câmera traseira usando `BarcodeDetector` nativo quando disponível e `jsQR` como
 * fallback em canvas offscreen. Roda em intervalo controlado sem loop quadro a quadro no Angular.
 */
export class QrCameraScanner {
  private stream: MediaStream | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private scanning = false;
  private canvas: HTMLCanvasElement | null = null;
  private detector: BarcodeDetectorLike | null = null;
  /** Muda a cada `stop`: quem ainda esperava a permissão descobre que foi cancelado. */
  private generation = 0;

  /** Devolve `null` se o leitor for fechado antes de a câmera abrir. */
  async start(
    video: HTMLVideoElement,
    onCode: (rawValue: string) => void,
  ): Promise<QrScanEngine | null> {
    this.stop(video);
    const generation = this.generation;
    try {
      return await this.open(video, onCode, generation);
    } catch (error) {
      if (generation !== this.generation) {
        return null;
      }
      throw error;
    }
  }

  private async open(
    video: HTMLVideoElement,
    onCode: (rawValue: string) => void,
    generation: number,
  ): Promise<QrScanEngine | null> {
    const mediaDevices = navigator.mediaDevices as MediaDevices | undefined;
    if (!mediaDevices) {
      throw new Error('Este navegador não oferece acesso à câmera.');
    }
    const stream = await mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' } },
      audio: false,
    });
    if (generation !== this.generation) {
      for (const track of stream.getTracks()) {
        track.stop();
      }
      return null;
    }
    this.stream = stream;
    video.srcObject = stream;
    video.playsInline = true;
    video.muted = true;
    await video.play();
    if (generation !== this.generation) {
      return null;
    }

    const ctor = (globalThis as GlobalWithBarcodeDetector).BarcodeDetector;
    let engine: QrScanEngine = 'jsqr';
    if (ctor !== undefined) {
      try {
        this.detector = new ctor({ formats: ['qr_code'] });
        engine = 'barcode-detector';
      } catch {
        this.detector = null;
      }
    }

    this.timer = setInterval(() => {
      void this.tick(video, onCode);
    }, SCAN_INTERVAL_MS);

    return engine;
  }

  stop(video?: HTMLVideoElement | null): void {
    this.generation += 1;
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
    this.scanning = false;
    this.detector = null;
    if (this.stream !== null) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    if (video) {
      video.pause();
      video.srcObject = null;
    }
  }

  private async tick(video: HTMLVideoElement, onCode: (rawValue: string) => void): Promise<void> {
    if (
      this.scanning ||
      video.readyState < 2 ||
      video.videoWidth === 0 ||
      video.videoHeight === 0
    ) {
      return;
    }
    this.scanning = true;
    try {
      const value = await this.decodeFrame(video);
      if (value) {
        onCode(value);
      }
    } finally {
      this.scanning = false;
    }
  }

  private async decodeFrame(video: HTMLVideoElement): Promise<string | null> {
    if (this.detector !== null) {
      try {
        const found = await this.detector.detect(video);
        const raw = found[0]?.rawValue?.trim();
        if (raw) {
          return raw;
        }
      } catch {
        // Alguns navegadores anunciam BarcodeDetector sem suporte real ao vídeo: cai para jsQR.
        this.detector = null;
      }
    }
    return this.decodeWithJsQr(video);
  }

  private decodeWithJsQr(video: HTMLVideoElement): string | null {
    if (typeof document === 'undefined') {
      return null;
    }
    this.canvas ??= document.createElement('canvas');
    this.canvas.width = video.videoWidth;
    this.canvas.height = video.videoHeight;
    const context = this.canvas.getContext('2d', { willReadFrequently: true });
    if (context === null) {
      return null;
    }
    context.drawImage(video, 0, 0, this.canvas.width, this.canvas.height);
    const frame = context.getImageData(0, 0, this.canvas.width, this.canvas.height);
    const result = jsQR(frame.data, frame.width, frame.height, { inversionAttempts: 'dontInvert' });
    const text = result?.data.trim() ?? '';
    return text.length > 0 ? text : null;
  }
}
