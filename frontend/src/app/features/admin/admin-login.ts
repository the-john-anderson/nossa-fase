import {
  afterNextRender,
  Component,
  type ElementRef,
  inject,
  Injector,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { toApiError } from '../../core/api/api-error';
import { type AdminMe } from '../../core/api/models';
import { Button, Icon } from '../../shared';
import { EMAIL } from '../mochila/email';

type Step = 'email' | 'code';

/**
 * Entrada no painel com código de 6 dígitos por e-mail (sem cadastro).
 * Usa um único `<input autocomplete="one-time-code" inputmode="numeric">` para colagem e autofill.
 */
@Component({
  selector: 'app-admin-login',
  imports: [Button, Icon],
  templateUrl: './admin-login.html',
  styleUrl: './admin-login.css',
})
export class AdminLogin {
  readonly authenticated = output<AdminMe>();

  private readonly api = inject(ApiClient);
  private readonly injector = inject(Injector);
  private readonly codeInput = viewChild<ElementRef<HTMLInputElement>>('codeInput');
  private readonly emailInput = viewChild<ElementRef<HTMLInputElement>>('emailInput');

  protected readonly step = signal<Step>('email');
  protected readonly email = signal('');
  protected readonly code = signal('');
  protected readonly busy = signal(false);
  protected readonly resending = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly status = signal<string | null>(null);

  protected onEmailInput(event: Event): void {
    this.email.set((event.target as HTMLInputElement).value);
    this.error.set(null);
  }

  protected onCodeInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const digits = input.value.replace(/\D/g, '').slice(0, 6);
    if (input.value !== digits) {
      input.value = digits;
    }
    this.code.set(digits);
    this.error.set(null);
  }

  protected async askCode(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    const address = this.email().trim();
    if (!EMAIL.test(address)) {
      this.error.set('Informe um e-mail válido.');
      this.emailInput()?.nativeElement.focus();
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    this.status.set(null);
    try {
      await this.api.requestAdminCode(address);
      this.email.set(address);
      this.code.set('');
      this.step.set('code');
      this.status.set(
        'Se este e-mail estiver autorizado, enviamos um código de 6 dígitos. Confira sua caixa de entrada e o spam.',
      );
      this.focusControl(this.codeInput);
    } catch (cause) {
      this.error.set(toApiError(cause).message);
    } finally {
      this.busy.set(false);
    }
  }

  protected async resend(): Promise<void> {
    if (this.resending() || this.busy()) {
      return;
    }
    this.resending.set(true);
    this.error.set(null);
    try {
      await this.api.requestAdminCode(this.email().trim());
      this.code.set('');
      this.status.set('Novo código solicitado. Use o mais recente que chegar no seu e-mail.');
      this.focusControl(this.codeInput);
    } catch (cause) {
      this.error.set(toApiError(cause).message);
    } finally {
      this.resending.set(false);
    }
  }

  protected backToEmail(): void {
    this.step.set('email');
    this.code.set('');
    this.error.set(null);
    this.status.set(null);
    this.focusControl(this.emailInput);
  }

  protected async verify(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    const digits = this.code().trim();
    if (!/^\d{6}$/.test(digits)) {
      this.error.set('Digite os 6 números do código enviado por e-mail.');
      this.codeInput()?.nativeElement.focus();
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const me = await this.api.verifyAdminCode(this.email().trim(), digits);
      this.authenticated.emit(me);
    } catch (cause) {
      this.error.set(toApiError(cause).message);
      this.focusControl(this.codeInput);
    } finally {
      this.busy.set(false);
    }
  }

  private focusControl(target: () => ElementRef<HTMLInputElement> | undefined): void {
    afterNextRender(
      () => {
        target()?.nativeElement.focus();
      },
      { injector: this.injector },
    );
  }
}
