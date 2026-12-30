import {
  Component,
  computed,
  DestroyRef,
  type ElementRef,
  inject,
  signal,
  viewChild,
} from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import {
  type AgeBracket,
  type CheckinEvent,
  type CheckinSnapshot,
  type CheckinSnapshotFamily,
  type CheckinSnapshotMember,
  type RsvpStatus,
  type SyncCheckinEventInput,
} from '../../core/api/models';
import { FullDatePipe } from '../../core/dates/dates';
import { Button, Dialog, Snackbar } from '../../shared';
import { maskPhone } from '../mochila/br-documents';
import { CHECKIN_STORAGE } from './checkin-db';
import {
  buildCheckinViewState,
  filterFamilies,
  matchQrOrCode,
  MAX_SYNC_BATCH_SIZE,
} from './checkin-merge';
import { QrCameraScanner, type QrScanEngine } from './qr-scanner';

const AGE_LABELS: Readonly<Record<AgeBracket, string>> = {
  adult: 'Adulto',
  child: 'Criança',
  baby: 'Bebê',
};

const RSVP_LABELS: Readonly<Record<RsvpStatus, string>> = {
  confirmed: 'Confirmado',
  pending: 'Pendente',
  declined: 'Recusou presença',
};

@Component({
  selector: 'app-checkin',
  imports: [Button, Dialog, FullDatePipe],
  templateUrl: './checkin.html',
  styleUrl: './checkin.css',
})
export class Checkin {
  private readonly api = inject(ApiClient);
  private readonly storage = inject(CHECKIN_STORAGE);
  private readonly snackbar = inject(Snackbar);
  private readonly destroyRef = inject(DestroyRef);
  private readonly scanner = new QrCameraScanner();

  private readonly videoRef = viewChild<ElementRef<HTMLVideoElement>>('scannerVideo');

  protected readonly initializing = signal(true);
  protected readonly isOnline = signal(typeof navigator === 'undefined' ? true : navigator.onLine);
  protected readonly deviceId = signal('');
  protected readonly snapshot = signal<CheckinSnapshot | null>(null);
  protected readonly deltaEvents = signal<readonly CheckinEvent[]>([]);
  protected readonly pendingEvents = signal<readonly SyncCheckinEventInput[]>([]);
  protected readonly lastSyncAt = signal<string | null>(null);

  // Autenticação por PIN
  protected readonly pinInput = signal('');
  protected readonly authenticating = signal(false);
  protected readonly authError = signal<string | null>(null);

  // Operação na recepção
  protected readonly syncing = signal(false);
  protected readonly refreshing = signal(false);
  protected readonly syncError = signal<string | null>(null);
  protected readonly searchQuery = signal('');
  protected readonly manualCode = signal('');
  protected readonly selectedFamilyId = signal<string | null>(null);
  protected readonly qrNotFoundMessage = signal<string | null>(null);

  // Câmera QR
  protected readonly cameraOpen = signal(false);
  protected readonly cameraError = signal<string | null>(null);
  protected readonly cameraEngine = signal<QrScanEngine | null>(null);

  // Modal de entrada excepcional
  protected readonly exceptionalOpen = signal(false);
  protected readonly exceptionalName = signal('');
  protected readonly exceptionalNotes = signal('');
  protected readonly exceptionalError = signal<string | null>(null);

  protected readonly viewState = computed(() => {
    const snap = this.snapshot();
    if (snap === null) {
      return null;
    }
    return buildCheckinViewState(snap, this.deltaEvents(), this.pendingEvents());
  });

  protected readonly filteredFamilies = computed(() => {
    const state = this.viewState();
    if (state === null) {
      return [];
    }
    return filterFamilies(state.families, this.searchQuery());
  });

  protected readonly selectedFamily = computed<CheckinSnapshotFamily | null>(() => {
    const state = this.viewState();
    const id = this.selectedFamilyId();
    if (state === null || id === null) {
      return null;
    }
    return state.families.find((family) => family.id === id) ?? null;
  });

  protected readonly pendingCount = computed(() => this.pendingEvents().length);

  protected readonly ageLabel = (bracket: AgeBracket): string => AGE_LABELS[bracket];
  protected readonly rsvpLabel = (status: RsvpStatus): string => RSVP_LABELS[status];
  protected readonly formatPhone = (phone: string | null): string =>
    phone ? maskPhone(phone) : '';

  protected onPinInput(event: Event): void {
    this.pinInput.set((event.target as HTMLInputElement).value);
  }

  protected onManualCodeInput(event: Event): void {
    this.manualCode.set((event.target as HTMLInputElement).value);
  }

  protected onSearchInput(event: Event): void {
    this.searchQuery.set((event.target as HTMLInputElement).value);
  }

  protected onExceptionalNameInput(event: Event): void {
    this.exceptionalName.set((event.target as HTMLInputElement).value);
  }

  protected onExceptionalNotesInput(event: Event): void {
    this.exceptionalNotes.set((event.target as HTMLTextAreaElement).value);
  }

  private lastScannedCode = '';
  private lastScannedAt = 0;

  constructor() {
    if (typeof window !== 'undefined') {
      const onOnline = (): void => {
        this.isOnline.set(true);
        if (this.snapshot() !== null) {
          void this.syncNow(true);
        }
      };
      const onOffline = (): void => {
        this.isOnline.set(false);
      };
      window.addEventListener('online', onOnline);
      window.addEventListener('offline', onOffline);
      this.destroyRef.onDestroy(() => {
        window.removeEventListener('online', onOnline);
        window.removeEventListener('offline', onOffline);
        this.stopCamera();
      });
    } else {
      this.destroyRef.onDestroy(() => {
        this.stopCamera();
      });
    }
    void this.bootstrap();
  }

  private async bootstrap(): Promise<void> {
    try {
      const cached = await this.storage.load();
      this.deviceId.set(cached.deviceId);
      this.deltaEvents.set(cached.deltaEvents);
      this.pendingEvents.set(cached.pendingEvents);
      this.lastSyncAt.set(cached.lastSyncAt);
      if (cached.snapshot !== null) {
        this.snapshot.set(cached.snapshot);
        if (this.isOnline()) {
          void this.syncNow(true);
        }
        return;
      }
      if (this.isOnline()) {
        try {
          const fresh = await this.api.getCheckinSnapshot();
          await this.storeFreshSnapshot(fresh);
        } catch {
          // Sem sessão ativa: mostra tela de PIN.
        }
      }
    } finally {
      this.initializing.set(false);
    }
  }

  protected async submitPin(event: Event): Promise<void> {
    event.preventDefault();
    const digits = this.pinInput().replace(/[\s-]+/g, '');
    if (!/^\d{8}$/.test(digits)) {
      this.authError.set('Digite os 8 números do PIN gerado no painel.');
      return;
    }
    this.authenticating.set(true);
    this.authError.set(null);
    try {
      await this.api.authCheckin(digits);
      const fresh = await this.api.getCheckinSnapshot();
      await this.storeFreshSnapshot(fresh);
      this.pinInput.set('');
      this.snackbar.show('Lista carregada para uso offline.');
    } catch (error) {
      this.authError.set(this.describeAuthError(toApiError(error)));
    } finally {
      this.authenticating.set(false);
    }
  }

  protected async refreshSnapshot(): Promise<void> {
    if (!this.isOnline()) {
      this.snackbar.show('Sem conexão no momento. Usando a cópia offline.');
      return;
    }
    this.refreshing.set(true);
    this.syncError.set(null);
    try {
      if (this.pendingEvents().length > 0) {
        await this.syncNow(true);
      }
      const fresh = await this.api.getCheckinSnapshot();
      await this.storeFreshSnapshot(fresh);
      this.snackbar.show('Lista de convidados atualizada.');
    } catch (error) {
      this.handleApiError(toApiError(error));
    } finally {
      this.refreshing.set(false);
    }
  }

  protected async syncNow(silent = false): Promise<void> {
    if (this.syncing() || this.snapshot() === null) {
      return;
    }
    if (!this.isOnline()) {
      if (!silent) {
        this.snackbar.show('Sem internet. As marcações continuam salvas neste aparelho.');
      }
      return;
    }
    this.syncing.set(true);
    this.syncError.set(null);
    try {
      let queue = [...this.pendingEvents()];
      let since = this.lastSyncAt();
      const mergedDeltas = new Map(this.deltaEvents().map((item) => [item.event_id, item]));
      let latestServerTime = since ?? new Date().toISOString();

      do {
        const chunk = queue.slice(0, MAX_SYNC_BATCH_SIZE);
        const result = await this.api.syncCheckin({ events: chunk, since });
        latestServerTime = result.server_time;
        since = result.server_time;

        if (result.accepted_ids.length > 0) {
          await this.storage.removePendingEvents(result.accepted_ids);
          const accepted = new Set(result.accepted_ids);
          queue = queue.filter((item) => !accepted.has(item.event_id));
        }
        for (const delta of result.delta_events) {
          mergedDeltas.set(delta.event_id, delta);
        }
        // Evita loop infinito se o servidor não reconhecer algum evento inesperado.
        if (chunk.length > 0 && result.accepted_ids.length === 0) {
          break;
        }
      } while (queue.length > 0);

      const deltasList = [...mergedDeltas.values()];
      await this.storage.saveDeltaEvents(deltasList, latestServerTime);
      this.pendingEvents.set(queue);
      this.deltaEvents.set(deltasList);
      this.lastSyncAt.set(latestServerTime);

      if (!silent) {
        this.snackbar.show('Sincronização concluída.');
      }
    } catch (error) {
      this.handleApiError(toApiError(error), silent);
    } finally {
      this.syncing.set(false);
    }
  }

  protected async toggleMember(
    family: CheckinSnapshotFamily,
    member: CheckinSnapshotMember,
  ): Promise<void> {
    const nextAction = member.checked_in ? 'undo_check_in' : 'check_in';
    const event: SyncCheckinEventInput = {
      event_id: globalThis.crypto.randomUUID(),
      action: nextAction,
      family_id: family.id,
      member_id: member.id,
      exceptional_name: null,
      exceptional_notes: null,
      device_id: this.deviceId() || 'checkin-device',
      occurred_at: new Date().toISOString(),
    };
    await this.enqueueAndSync(event);
    this.snackbar.show(
      nextAction === 'check_in'
        ? `Chegada registrada: ${member.full_name}.`
        : `Check-in desfeito: ${member.full_name}.`,
    );
  }

  protected openExceptionalDialog(prefillName = ''): void {
    this.exceptionalName.set(prefillName);
    this.exceptionalNotes.set('');
    this.exceptionalError.set(null);
    this.exceptionalOpen.set(true);
  }

  protected closeExceptionalDialog(): void {
    this.exceptionalOpen.set(false);
  }

  protected async submitExceptional(event: Event): Promise<void> {
    event.preventDefault();
    const name = this.exceptionalName().trim();
    const notes = this.exceptionalNotes().trim();
    if (!name) {
      this.exceptionalError.set('Informe o nome completo de quem chegou.');
      return;
    }
    const payload: SyncCheckinEventInput = {
      event_id: globalThis.crypto.randomUUID(),
      action: 'exceptional_entry',
      family_id: null,
      member_id: null,
      exceptional_name: name,
      exceptional_notes: notes || null,
      device_id: this.deviceId() || 'checkin-device',
      occurred_at: new Date().toISOString(),
    };
    await this.enqueueAndSync(payload);
    this.exceptionalOpen.set(false);
    this.qrNotFoundMessage.set(null);
    this.snackbar.show(`Entrada excepcional registrada: ${name}.`);
  }

  protected async submitManualCode(event: Event): Promise<void> {
    event.preventDefault();
    await this.lookupCode(this.manualCode());
    this.manualCode.set('');
  }

  protected async lookupCode(raw: string): Promise<void> {
    const state = this.viewState();
    const cleaned = raw.trim();
    if (state === null || !cleaned) {
      return;
    }
    const found = await matchQrOrCode(state.families, cleaned);
    if (found !== null) {
      this.selectedFamilyId.set(found.id);
      this.qrNotFoundMessage.set(null);
      this.stopCamera();
      this.snackbar.show(`Família localizada: ${found.label}.`);
      return;
    }
    this.selectedFamilyId.set(null);
    this.qrNotFoundMessage.set(
      'QR Code ou código não encontrado na lista baixada. Confirme com a cerimonialista ou faça o registro de entrada excepcional.',
    );
  }

  protected async toggleCamera(): Promise<void> {
    if (this.cameraOpen()) {
      this.stopCamera();
      return;
    }
    this.cameraError.set(null);
    this.cameraOpen.set(true);
    // Aguarda o template montar o elemento <video> no próximo microtask/frame.
    await new Promise<void>((resolve) => {
      setTimeout(resolve, 0);
    });
    const video = this.videoRef()?.nativeElement;
    if (!video) {
      this.cameraOpen.set(false);
      this.cameraError.set('Elemento de vídeo indisponível.');
      return;
    }
    try {
      const engine = await this.scanner.start(video, (rawValue) => {
        const now = Date.now();
        if (rawValue === this.lastScannedCode && now - this.lastScannedAt < 2500) {
          return;
        }
        this.lastScannedCode = rawValue;
        this.lastScannedAt = now;
        void this.lookupCode(rawValue);
      });
      this.cameraEngine.set(engine);
    } catch (error) {
      this.stopCamera();
      this.cameraError.set(
        error instanceof Error
          ? error.message
          : 'Não foi possível abrir a câmera. Verifique a permissão ou use a busca manual.',
      );
    }
  }

  protected stopCamera(): void {
    this.scanner.stop(this.videoRef()?.nativeElement ?? null);
    this.cameraOpen.set(false);
    this.cameraEngine.set(null);
  }

  protected selectFamily(familyId: string): void {
    this.selectedFamilyId.set(familyId);
    this.qrNotFoundMessage.set(null);
  }

  protected clearSelection(): void {
    this.selectedFamilyId.set(null);
  }

  protected async logout(): Promise<void> {
    this.stopCamera();
    if (this.isOnline()) {
      try {
        await this.api.logoutCheckin();
      } catch {
        // Limpa estado local mesmo sem rede.
      }
    }
    await this.storage.clearAll();
    this.snapshot.set(null);
    this.deltaEvents.set([]);
    this.pendingEvents.set([]);
    this.lastSyncAt.set(null);
    this.selectedFamilyId.set(null);
    this.qrNotFoundMessage.set(null);
    this.syncError.set(null);
  }

  private async enqueueAndSync(event: SyncCheckinEventInput): Promise<void> {
    await this.storage.enqueueEvent(event);
    this.pendingEvents.update((list) => [...list, event]);
    if (this.isOnline()) {
      void this.syncNow(true);
    }
  }

  private async storeFreshSnapshot(fresh: CheckinSnapshot): Promise<void> {
    await this.storage.saveSnapshot(fresh, fresh.server_time);
    this.snapshot.set(fresh);
    this.deltaEvents.set([]);
    this.lastSyncAt.set(fresh.server_time);
  }

  private describeAuthError(error: ApiError): string {
    if (error.kind === 'unauthorized') {
      return 'PIN inválido, expirado ou revogado. Solicite um novo PIN no painel.';
    }
    if (error.kind === 'rate-limited') {
      return 'Muitas tentativas seguidas. Aguarde alguns instantes e tente de novo.';
    }
    return error.message;
  }

  private handleApiError(error: ApiError, silent = false): void {
    if (error.kind === 'unauthorized') {
      this.syncError.set(
        'O PIN desta sessão expirou ou foi revogado. Entre novamente com um PIN ativo para sincronizar.',
      );
      return;
    }
    if (!silent) {
      this.syncError.set(error.message);
    }
  }
}
