import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { vi } from 'vitest';

import { type CheckinSnapshot, type SyncCheckinEventInput } from '../../core/api/models';
import { AudioService } from '../../core/audio/audio-service';
import { SilentAudio } from '../../core/audio/silent-audio';
import { Checkin } from './checkin';
import { CHECKIN_STORAGE, MemoryCheckinStorage } from './checkin-db';
import {
  buildCheckinViewState,
  filterFamilies,
  formatPinDisplay,
  matchQrOrCode,
  sha256Hex,
} from './checkin-merge';
import { QrCameraScanner } from './qr-scanner';

const FAM_ID = '0198a5b2-1111-7000-8000-000000000010';
const HEAD_ID = '0198a5b2-1111-7000-8000-000000000011';
const COMP_ID = '0198a5b2-1111-7000-8000-000000000012';
const WAIT_FAM_ID = '0198a5b2-1111-7000-8000-000000000020';
const WAIT_MEM_ID = '0198a5b2-1111-7000-8000-000000000021';
const QR_TOKEN = 'tok_checkin_demo_1234567890abcdef';

async function makeSnapshot(): Promise<CheckinSnapshot> {
  const qrHash = await sha256Hex(`NF1:${QR_TOKEN}`);
  return {
    server_time: '2027-05-29T18:00:00Z',
    operator_label: 'Equipe Recepção',
    families: [
      {
        id: FAM_ID,
        invite_code: 'ABCD2345',
        qr_code_hash: qrHash,
        label: 'Família Souza',
        list_status: 'invited',
        group_name: 'Amigos',
        max_slots: 2,
        members: [
          {
            id: HEAD_ID,
            full_name: 'Ana Souza',
            phone: '21999991111',
            age_bracket: 'adult',
            is_head: true,
            rsvp_status: 'confirmed',
            dietary_restrictions: 'Sem lactose',
            checked_in: false,
            last_event_at: null,
          },
          {
            id: COMP_ID,
            full_name: 'Carlos Souza',
            phone: '21999992222',
            age_bracket: 'adult',
            is_head: false,
            rsvp_status: 'declined',
            dietary_restrictions: null,
            checked_in: false,
            last_event_at: null,
          },
        ],
      },
      {
        id: WAIT_FAM_ID,
        invite_code: 'EFGH6789',
        qr_code_hash: '0'.repeat(64),
        label: 'Família Espera',
        list_status: 'waitlist',
        group_name: 'Trabalho',
        max_slots: 1,
        members: [
          {
            id: WAIT_MEM_ID,
            full_name: 'Bruno Espera',
            phone: '21988887777',
            age_bracket: 'adult',
            is_head: true,
            rsvp_status: 'pending',
            dietary_restrictions: null,
            checked_in: false,
            last_event_at: null,
          },
        ],
      },
    ],
    exceptional_entries: [],
  };
}

describe('checkin-merge', () => {
  it('resolve conflitos pelo último occurred_at e combina fila offline com deltas', async () => {
    const snap = await makeSnapshot();
    const pending: SyncCheckinEventInput[] = [
      {
        event_id: '0198a5b2-aaaa-7000-8000-000000000001',
        action: 'check_in',
        family_id: FAM_ID,
        member_id: HEAD_ID,
        exceptional_name: null,
        exceptional_notes: null,
        device_id: 'dev-a',
        occurred_at: '2027-05-29T18:10:00Z',
      },
      {
        event_id: '0198a5b2-aaaa-7000-8000-000000000002',
        action: 'exceptional_entry',
        family_id: null,
        member_id: null,
        exceptional_name: 'Tia Lúcia',
        exceptional_notes: 'Autorizada na entrada',
        device_id: 'dev-a',
        occurred_at: '2027-05-29T18:12:00Z',
      },
    ];
    const deltas = [
      {
        event_id: '0198a5b2-bbbb-7000-8000-000000000001',
        family_id: FAM_ID,
        member_id: HEAD_ID,
        action: 'undo_check_in' as const,
        exceptional_name: null,
        exceptional_notes: null,
        device_id: 'dev-b',
        operator_label: 'Equipe Recepção',
        occurred_at: '2027-05-29T18:15:00Z',
        synced_at: '2027-05-29T18:15:05Z',
      },
    ];

    const state = buildCheckinViewState(snap, deltas, pending);
    const souza = state.families[0];
    expect(souza?.members[0]?.checked_in).toBe(false);
    expect(state.checkedInCount).toBe(0);
    expect(state.expectedConfirmedCount).toBe(1);
    expect(state.totalInvitedCount).toBe(2);
    expect(state.exceptionalEntries).toHaveLength(1);
    expect(state.exceptionalEntries[0]?.exceptional_name).toBe('Tia Lúcia');
  });

  it('localiza família offline por QR NF1, código curto, URL e busca por nome/telefone', async () => {
    const snap = await makeSnapshot();
    expect((await matchQrOrCode(snap.families, `NF1:${QR_TOKEN}`))?.id).toBe(FAM_ID);
    expect((await matchQrOrCode(snap.families, 'abcd-2345'))?.id).toBe(FAM_ID);
    expect(
      (await matchQrOrCode(snap.families, 'https://nossafase.live/convite?c=ABCD2345&m=1'))?.id,
    ).toBe(FAM_ID);
    expect(await matchQrOrCode(snap.families, 'NF1:nao-existe')).toBeNull();
    expect(await matchQrOrCode(snap.families, '   ')).toBeNull();

    expect(filterFamilies(snap.families, 'ana')).toHaveLength(1);
    expect(filterFamilies(snap.families, '99991111')).toHaveLength(1);
    expect(filterFamilies(snap.families, 'trabalho')).toHaveLength(1);
    expect(filterFamilies(snap.families, 'inexistente')).toHaveLength(0);
    expect(formatPinDisplay('12345678')).toBe('1234-5678');
    expect(formatPinDisplay('123')).toBe('123');
  });
});

describe('QrCameraScanner', () => {
  it('rejeita com mensagem clara quando mediaDevices não existe e limpa no stop', async () => {
    const scanner = new QrCameraScanner();
    const video = document.createElement('video');
    const original = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices');
    Object.defineProperty(navigator, 'mediaDevices', {
      value: undefined,
      configurable: true,
    });
    try {
      await expect(scanner.start(video, () => undefined)).rejects.toThrow('acesso à câmera');
      scanner.stop(video);
    } finally {
      if (original) {
        Object.defineProperty(navigator, 'mediaDevices', original);
      }
    }
  });
});

describe('Checkin component', () => {
  let http: HttpTestingController;
  let storage: MemoryCheckinStorage;

  beforeEach(() => {
    storage = new MemoryCheckinStorage();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AudioService, useClass: SilentAudio },
        { provide: CHECKIN_STORAGE, useValue: storage },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
  });

  async function flushMicrotasks(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }

  it('autentica com PIN, baixa snapshot, faz check-in offline e sincroniza ao voltar online', async () => {
    const snap = await makeSnapshot();
    const fixture = TestBed.createComponent(Checkin);
    const settle = async (): Promise<void> => {
      await flushMicrotasks();
      await fixture.whenStable();
      fixture.detectChanges();
    };
    await settle();

    // Bootstrap tenta snapshot caso haja cookie; responde 401 -> exibe formulário de PIN.
    http.expectOne('/api/checkin/snapshot').flush(
      {
        type: 'urn:nossafase:error:unauthorized',
        title: 'Não autorizado',
        status: 401,
        detail: 'Entre com o PIN.',
      },
      { status: 401, statusText: 'Unauthorized' },
    );
    await settle();

    const root = fixture.nativeElement as HTMLElement;
    const pinInput = root.querySelector<HTMLInputElement>('[data-testid=checkin-pin-input]');
    expect(pinInput).not.toBeNull();

    // PIN curto acusa erro sem chamar a API.
    if (pinInput) {
      pinInput.value = '123';
      pinInput.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-pin-form]')
      ?.dispatchEvent(new Event('submit'));
    await settle();
    expect(root.querySelector('[data-testid=checkin-auth-error]')?.textContent).toContain(
      '8 números',
    );

    if (pinInput) {
      pinInput.value = '1234-5678';
      pinInput.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-pin-form]')
      ?.dispatchEvent(new Event('submit'));
    await settle();

    const authReq = http.expectOne({ method: 'POST', url: '/api/checkin/auth' });
    expect(authReq.request.body).toEqual({ pin: '12345678' });
    authReq.flush({
      pin_id: FAM_ID,
      operator_label: 'Equipe Recepção',
      expires_at: '2027-05-30T18:00:00Z',
    });
    await settle();
    http.expectOne('/api/checkin/snapshot').flush(snap);
    await settle();

    expect(root.querySelector('[data-testid=checkin-operator]')?.textContent).toContain(
      'Equipe Recepção',
    );

    // Simula queda de conexão (offline) e busca por código inexistente -> alerta de entrada excepcional.
    window.dispatchEvent(new Event('offline'));
    fixture.detectChanges();
    expect(root.querySelector('[data-testid=checkin-connection-status]')?.textContent).toContain(
      'Offline',
    );

    const codeInput = root.querySelector<HTMLInputElement>(
      '[data-testid=checkin-manual-code-input]',
    );
    if (codeInput) {
      codeInput.value = 'NAOEXIST';
      codeInput.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-manual-code-form]')
      ?.dispatchEvent(new Event('submit'));
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(root.querySelector('[data-testid=checkin-not-found-alert]')).not.toBeNull();
    });

    // Agora busca por QR NF1 válido offline.
    if (codeInput) {
      codeInput.value = `NF1:${QR_TOKEN}`;
      codeInput.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-manual-code-form]')
      ?.dispatchEvent(new Event('submit'));
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(root.querySelector('[data-testid=checkin-selected-family]')?.textContent).toContain(
        'Família Souza',
      );
    });

    // Marca chegada de Ana offline -> fica na fila sem chamar API!
    root
      .querySelector<HTMLInputElement>(`[data-testid="checkin-toggle-${HEAD_ID}"]`)
      ?.dispatchEvent(new Event('change'));
    await settle();
    expect(root.querySelector('[data-testid=checkin-count-present]')?.textContent.trim()).toBe('1');
    expect(root.querySelector('[data-testid=checkin-pending-count]')?.textContent.trim()).toBe('1');

    // Registra entrada excepcional offline.
    root.querySelector<HTMLButtonElement>('[data-testid=checkin-open-exceptional]')?.click();
    fixture.detectChanges();
    const excName = root.querySelector<HTMLInputElement>('[data-testid=exceptional-name-input]');
    if (excName) {
      excName.value = 'Primo Rafael';
      excName.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-exceptional-form]')
      ?.dispatchEvent(new Event('submit'));
    await settle();
    expect(root.querySelector('[data-testid=checkin-count-exceptional]')?.textContent.trim()).toBe(
      '1',
    );
    expect(root.querySelector('[data-testid=checkin-pending-count]')?.textContent.trim()).toBe('2');

    // Volta online -> sincronização automática envia os 2 eventos!
    window.dispatchEvent(new Event('online'));
    await settle();
    const syncReq = http.expectOne({ method: 'POST', url: '/api/checkin/sync' });
    const body = syncReq.request.body as { readonly events: readonly SyncCheckinEventInput[] };
    expect(body.events).toHaveLength(2);
    syncReq.flush({
      accepted_ids: body.events.map((e) => e.event_id),
      delta_events: body.events.map((e) => ({
        ...e,
        operator_label: 'Equipe Recepção',
        synced_at: '2027-05-29T18:20:00Z',
      })),
      server_time: '2027-05-29T18:20:00Z',
    });
    await settle();

    expect(root.querySelector('[data-testid=checkin-pending-count]')?.textContent.trim()).toBe('0');
    expect(root.querySelector('[data-testid=checkin-count-present]')?.textContent.trim()).toBe('1');

    // Logout limpa sessão e armazenamento local.
    root.querySelector<HTMLButtonElement>('[data-testid=checkin-logout]')?.click();
    await settle();
    http
      .expectOne({ method: 'POST', url: '/api/checkin/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(root.querySelector('[data-testid=checkin-pin-form]')).not.toBeNull();
  });
});
