import { Component, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { type CheckinPin, type CheckinSummary, type IssuedCheckinPin } from '../../core/api/models';
import { FullDatePipe } from '../../core/dates/dates';
import { Button, Snackbar } from '../../shared';
import { formatPinDisplay } from '../checkin/checkin-merge';
import { AdminProblem } from './admin-problem';

@Component({
  selector: 'app-admin-checkin',
  imports: [AdminProblem, Button, FullDatePipe],
  templateUrl: './admin-checkin.html',
  styleUrl: './admin-checkin.css',
})
export class AdminCheckin {
  private readonly api = inject(ApiClient);
  private readonly snackbar = inject(Snackbar);

  protected readonly loading = signal(true);
  protected readonly error = signal<ApiError | null>(null);
  protected readonly pins = signal<readonly CheckinPin[]>([]);
  protected readonly summary = signal<CheckinSummary | null>(null);

  protected readonly labelInput = signal('');
  protected readonly creating = signal(false);
  protected readonly createError = signal<ApiError | null>(null);
  protected readonly issuedPin = signal<IssuedCheckinPin | null>(null);
  protected readonly revokingId = signal<string | null>(null);

  protected readonly formatPin = formatPinDisplay;

  constructor() {
    void this.load();
  }

  protected onLabelInput(event: Event): void {
    this.labelInput.set((event.target as HTMLInputElement).value);
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const [pinsRes, summaryRes] = await Promise.all([
        this.api.getAdminCheckinPins(),
        this.api.getAdminCheckinSummary(),
      ]);
      this.pins.set(pinsRes.pins);
      this.summary.set(summaryRes);
    } catch (error) {
      this.error.set(toApiError(error));
    } finally {
      this.loading.set(false);
    }
  }

  protected async createPin(event: Event): Promise<void> {
    event.preventDefault();
    await this.runCreatePin();
  }

  protected async runCreatePin(): Promise<void> {
    const label = this.labelInput().trim();
    if (!label) {
      return;
    }
    this.creating.set(true);
    this.createError.set(null);
    try {
      const issued = await this.api.createAdminCheckinPin({ label });
      this.issuedPin.set(issued);
      this.labelInput.set('');
      this.pins.update((list) => [issued.record, ...list]);
      this.snackbar.show('PIN temporário gerado (válido por 24 horas).');
    } catch (error) {
      this.createError.set(toApiError(error));
    } finally {
      this.creating.set(false);
    }
  }

  protected async copyIssuedPin(): Promise<void> {
    const issued = this.issuedPin();
    if (!issued) {
      return;
    }
    try {
      await navigator.clipboard.writeText(formatPinDisplay(issued.pin));
      this.snackbar.show('PIN copiado.');
    } catch {
      this.snackbar.show('Não foi possível copiar automaticamente.');
    }
  }

  protected async revokePin(pinId: string): Promise<void> {
    this.revokingId.set(pinId);
    try {
      await this.api.revokeAdminCheckinPin(pinId);
      const now = new Date().toISOString();
      this.pins.update((list) =>
        list.map((item) => (item.id === pinId ? { ...item, revoked_at: now } : item)),
      );
      if (this.issuedPin()?.record.id === pinId) {
        this.issuedPin.set(null);
      }
      this.snackbar.show('PIN revogado.');
    } catch (error) {
      this.error.set(toApiError(error));
    } finally {
      this.revokingId.set(null);
    }
  }

  protected pinStatus(pin: CheckinPin): 'revoked' | 'expired' | 'active' {
    if (pin.revoked_at !== null) {
      return 'revoked';
    }
    return Date.parse(pin.expires_at) <= Date.now() ? 'expired' : 'active';
  }

  protected pinStatusLabel(pin: CheckinPin): string {
    const status = this.pinStatus(pin);
    if (status === 'revoked') {
      return 'Revogado';
    }
    return status === 'expired' ? 'Expirado' : 'Ativo';
  }
}
