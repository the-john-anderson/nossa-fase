import { isPlatformBrowser } from '@angular/common';
import { DOCUMENT, inject, PLATFORM_ID, Service, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { toApiError } from '../../core/api/api-error';
import { type Decoded, matching, object, oneOf } from '../../core/api/decode';
import { isFinalStatus, type OrderView } from '../../core/api/models';
import { BrowserStorage } from '../../core/platform/browser-storage';
import { PaymentAttempts } from '../../core/state/payment-attempt.store';

export const QUADRO_ORDER_KEY = 'nossafase.quadro.pedido';
export const QUADRO_ATTEMPT_KEY = 'nossafase.quadro.tentativa';

const storedDecoder = object({
  version: oneOf(['1']),
  order_id: matching(/^[\da-f-]{36}$/i, 'UUID'),
});

/** O que está escrito nos campos, do jeito que o convidado deixou. */
export interface QuadroDraft {
  readonly amount: string;
  readonly frameName: string;
}

/** A tentativa em aberto do quadro. A da Mochila tem outra gaveta. */
@Service()
export class QuadroAttemptStore extends PaymentAttempts {
  constructor() {
    super(QUADRO_ATTEMPT_KEY);
  }
}

/**
 * O presente do quadro em montagem e o último pedido enviado. Vive à parte da Mochila: nada daqui a
 * lê nem muda. O valor e o nome ficam só em memória; no armazenamento vai só o id do pedido, para o
 * convidado voltar ao Pix depois de fechar a aba.
 */
@Service()
export class QuadroSessionStore {
  private readonly storage = inject(BrowserStorage);
  private readonly api = inject(ApiClient);
  private readonly attempts = inject(QuadroAttemptStore);

  readonly amount = signal('');
  readonly frameName = signal('');

  private readonly orderIdState = signal<string | null>(null);
  /** Pedido enviado por este navegador e ainda sem desfecho visto. */
  readonly orderId = this.orderIdState.asReadonly();
  /** O que foi com o pedido. Se os campos já mudaram, são de outro presente. */
  private sent: QuadroDraft | null = null;

  constructor() {
    this.readStored();
    if (isPlatformBrowser(inject(PLATFORM_ID))) {
      // Um pedido feito em outra aba também conta: sem o aviso, o convidado pagaria de novo nesta.
      inject(DOCUMENT).defaultView?.addEventListener('storage', (event) => {
        if (event.key === QUADRO_ORDER_KEY || event.key === null) {
          this.sent = null;
          this.readStored();
        }
      });
    }
  }

  draft(): QuadroDraft {
    return { amount: this.amount(), frameName: this.frameName() };
  }

  /** `sent` é o rascunho da hora do envio: os campos podem ter mudado até a resposta. */
  track(orderId: string, sent: QuadroDraft): void {
    const stored: Decoded<typeof storedDecoder> = { version: '1', order_id: orderId };
    this.sent = sent;
    this.orderIdState.set(orderId);
    this.storage.write(QUADRO_ORDER_KEY, JSON.stringify(stored));
  }

  /** Pergunta ao servidor pelo pedido guardado. Devolve o pedido se ele acabou de se encerrar. */
  async check(): Promise<OrderView | null> {
    const id = this.orderId();
    if (id === null) {
      return null;
    }
    try {
      const order = await this.api.getOrder(id);
      return this.settle(order) ? order : null;
    } catch (cause) {
      if (toApiError(cause).kind === 'not-found') {
        this.forget(id);
      }
      return null;
    }
  }

  /**
   * Encerra o acompanhamento de um pedido em estado final. Pago, o próximo presente começa em branco.
   * Nos outros casos o valor e o nome ficam, para tentar de novo. Devolve se era o pedido guardado.
   */
  settle(order: Pick<OrderView, 'id' | 'status'>): boolean {
    if (this.orderId() !== order.id || !isFinalStatus(order.status)) {
      return false;
    }
    const { sent } = this;
    this.discard(order.id);
    if (
      order.status === 'paid' &&
      sent?.amount === this.amount() &&
      sent.frameName === this.frameName()
    ) {
      this.clearFields();
    }
    return true;
  }

  forget(orderId: string): void {
    if (this.orderId() === orderId) {
      this.sent = null;
      this.orderIdState.set(null);
      this.storage.write(QUADRO_ORDER_KEY, '');
    }
  }

  /** Além de esquecer, faz o próximo envio, mesmo idêntico, ser um pedido novo. */
  discard(orderId: string): void {
    this.forget(orderId);
    this.attempts.forgetPlaced();
  }

  /** "Fazer outro presente": outra pessoa pode estar com o mesmo celular na mão. */
  startOver(orderId: string): void {
    this.discard(orderId);
    this.clearFields();
  }

  private clearFields(): void {
    this.amount.set('');
    this.frameName.set('');
  }

  private readStored(): void {
    this.orderIdState.set(parseStored(this.storage.read(QUADRO_ORDER_KEY)));
  }
}

function parseStored(text: string | null): string | null {
  if (!text) {
    return null;
  }
  try {
    return storedDecoder(JSON.parse(text), '').order_id;
  } catch {
    return null;
  }
}
