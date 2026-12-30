import { DOCUMENT, isPlatformBrowser } from '@angular/common';
import { inject, PLATFORM_ID, Service, signal } from '@angular/core';

import { BrowserStorage } from '../platform/browser-storage';

export const GUEST_SESSION_STORAGE_KEY = 'nossafase.convite';

/**
 * Sinal leve no navegador para mostrar o atalho "Meu Convite & Info" depois que o convidado
 * valida seu código em /convite. Não guarda nome, telefone, código nem dados do evento.
 * O estado salvo entra em `restore()`, depois da hidratação.
 */
@Service()
export class GuestSessionStore {
  private readonly storage = inject(BrowserStorage);
  private readonly window = inject(DOCUMENT).defaultView;
  private readonly isBrowser = isPlatformBrowser(inject(PLATFORM_ID));
  private readonly active = signal(false);
  private readonly restored = signal(false);

  readonly hasInvite = this.active.asReadonly();

  restore(): void {
    if (!this.isBrowser || this.restored()) {
      return;
    }
    this.readFromStorage();
    this.restored.set(true);
    this.window?.addEventListener('storage', (event) => {
      if (event.key === GUEST_SESSION_STORAGE_KEY || event.key === null) {
        this.readFromStorage();
      }
    });
  }

  markActive(): void {
    this.active.set(true);
    this.storage.write(GUEST_SESSION_STORAGE_KEY, '1');
  }

  clear(): void {
    this.active.set(false);
    this.storage.remove(GUEST_SESSION_STORAGE_KEY);
  }

  private readFromStorage(): void {
    this.active.set(this.storage.read(GUEST_SESSION_STORAGE_KEY) === '1');
  }
}
