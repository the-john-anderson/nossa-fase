import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
  type TestRequest,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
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

  it('desliga a câmera liberada depois de o leitor ser fechado', async () => {
    const scanner = new QrCameraScanner();
    const video = document.createElement('video');
    vi.spyOn(video, 'pause').mockReturnValue(undefined);
    const play = vi.spyOn(video, 'play').mockResolvedValue(undefined);
    const stopTrack = vi.fn();
    const stream = { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream;
    const permission = Promise.withResolvers<MediaStream>();
    const interval = vi.spyOn(globalThis, 'setInterval');
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: () => permission.promise },
    });
    try {
      const starting = scanner.start(video, () => undefined);
      scanner.stop(video);
      permission.resolve(stream);
      expect(await starting).toBeNull();
      expect(stopTrack).toHaveBeenCalledOnce();
      expect(play).not.toHaveBeenCalled();
      expect(interval).not.toHaveBeenCalled();

      // Fechado já com a imagem chegando: o play() interrompido também não vira erro na tela.
      const playing = Promise.withResolvers<undefined>();
      play.mockReturnValue(playing.promise);
      const restarting = scanner.start(video, () => undefined);
      await vi.waitFor(() => {
        expect(play).toHaveBeenCalledOnce();
      });
      scanner.stop(video);
      playing.reject(new Error('interrompido'));
      expect(await restarting).toBeNull();
      expect(stopTrack).toHaveBeenCalledTimes(2);
      expect(interval).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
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
      delta_truncated: false,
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

  interface Opened {
    readonly fixture: ComponentFixture<Checkin>;
    readonly root: HTMLElement;
    readonly settle: () => Promise<void>;
  }

  /** Abre a recepção com a lista já salva no aparelho e responde à sincronização da abertura. */
  async function openWithSnapshot(snap: CheckinSnapshot): Promise<Opened> {
    await storage.saveSnapshot(snap, snap.server_time);
    const fixture = TestBed.createComponent(Checkin);
    const settle = async (): Promise<void> => {
      await flushMicrotasks();
      await fixture.whenStable();
      fixture.detectChanges();
    };
    await settle();
    answerSync(nextSync());
    await settle();
    return { fixture, root: fixture.nativeElement as HTMLElement, settle };
  }

  function nextSync(): TestRequest {
    return http.expectOne({ method: 'POST', url: '/api/checkin/sync' });
  }

  function sentEvents(request: TestRequest): readonly SyncCheckinEventInput[] {
    return (request.request.body as { readonly events: readonly SyncCheckinEventInput[] }).events;
  }

  function answerSync(request: TestRequest, truncated = false): void {
    const events = sentEvents(request);
    request.flush({
      accepted_ids: events.map((event) => event.event_id),
      delta_events: truncated
        ? []
        : events.map((event) => ({
            ...event,
            operator_label: 'Equipe Recepção',
            synced_at: '2027-05-29T18:20:00Z',
          })),
      delta_truncated: truncated,
      server_time: '2027-05-29T18:20:00Z',
    });
  }

  function refuse(request: TestRequest): void {
    request.flush(
      {
        type: 'urn:nossafase:error:unauthorized',
        title: 'Não autorizado',
        status: 401,
        detail: 'Entre com o PIN.',
      },
      { status: 401, statusText: 'Unauthorized' },
    );
  }

  function textOf(root: HTMLElement, testId: string): string | undefined {
    return root.querySelector(`[data-testid="${testId}"]`)?.textContent.trim();
  }

  function toggle(root: HTMLElement, memberId: string): void {
    root
      .querySelector<HTMLInputElement>(`[data-testid="checkin-list-toggle-${memberId}"]`)
      ?.dispatchEvent(new Event('change'));
  }

  function click(root: HTMLElement, testId: string): void {
    root.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)?.click();
  }

  it('envia também quem foi marcado com uma sincronização em voo', async () => {
    const { root, settle } = await openWithSnapshot(await makeSnapshot());

    toggle(root, HEAD_ID);
    await settle();
    const first = nextSync();
    toggle(root, COMP_ID);
    await settle();
    expect(textOf(root, 'checkin-pending-count')).toBe('2');

    answerSync(first);
    await settle();
    expect(textOf(root, 'checkin-count-present')).toBe('2');
    expect(textOf(root, 'checkin-pending-count')).toBe('1');

    const second = nextSync();
    expect(sentEvents(second).map((event) => event.member_id)).toEqual([COMP_ID]);
    answerSync(second);
    await settle();
    expect(textOf(root, 'checkin-pending-count')).toBe('0');
    expect(textOf(root, 'checkin-count-present')).toBe('2');
    expect((await storage.load()).pendingEvents).toEqual([]);
  });

  it('com o PIN vencido, pede outro sem perder a fila e envia depois de entrar', async () => {
    const snap = await makeSnapshot();
    const { root, settle } = await openWithSnapshot(snap);

    toggle(root, HEAD_ID);
    await settle();
    refuse(nextSync());
    await settle();
    expect(textOf(root, 'checkin-pending-count')).toBe('1');
    const pinInput = root.querySelector<HTMLInputElement>('[data-testid=checkin-pin-input]');
    expect(pinInput).not.toBeNull();

    if (pinInput) {
      pinInput.value = '87654321';
      pinInput.dispatchEvent(new Event('input'));
    }
    root
      .querySelector<HTMLFormElement>('[data-testid=checkin-pin-form]')
      ?.dispatchEvent(new Event('submit'));
    await settle();
    http.expectOne({ method: 'POST', url: '/api/checkin/auth' }).flush({
      pin_id: FAM_ID,
      operator_label: 'Equipe Recepção',
      expires_at: '2027-05-30T18:00:00Z',
    });
    await settle();
    http.expectOne('/api/checkin/snapshot').flush(snap);
    await settle();

    const resent = nextSync();
    expect(sentEvents(resent).map((event) => event.member_id)).toEqual([HEAD_ID]);
    answerSync(resent);
    await settle();
    expect(root.querySelector('[data-testid=checkin-pin-form]')).toBeNull();
    expect(root.querySelector('[data-testid=checkin-sync-error]')).toBeNull();
    expect(textOf(root, 'checkin-pending-count')).toBe('0');
    expect(textOf(root, 'checkin-count-present')).toBe('1');
  });

  it('ao sair, tenta enviar a fila e só apaga o que sobrou depois de confirmar', async () => {
    const { root, settle } = await openWithSnapshot(await makeSnapshot());
    window.dispatchEvent(new Event('offline'));
    toggle(root, HEAD_ID);
    toggle(root, COMP_ID);
    await settle();

    click(root, 'checkin-logout');
    await settle();
    expect(textOf(root, 'checkin-leave-text')).toContain('2 registros ainda não foram enviados');
    click(root, 'checkin-leave-cancel');
    await settle();
    expect((await storage.load()).pendingEvents).toHaveLength(2);

    window.dispatchEvent(new Event('online'));
    await settle();
    nextSync().error(new ProgressEvent('timeout'));
    await settle();
    click(root, 'checkin-logout');
    await settle();
    nextSync().error(new ProgressEvent('timeout'));
    await settle();
    expect(textOf(root, 'checkin-pending-count')).toBe('2');

    click(root, 'checkin-leave-confirm');
    await settle();
    http
      .expectOne({ method: 'POST', url: '/api/checkin/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(root.querySelector('[data-testid=checkin-pin-form]')).not.toBeNull();
    expect((await storage.load()).pendingEvents).toEqual([]);
  });

  it('ao sair com a sincronização em voo, não grava nada de volta no aparelho', async () => {
    const { root, settle } = await openWithSnapshot(await makeSnapshot());
    click(root, 'checkin-sync-now');
    await settle();
    const inFlight = nextSync();
    click(root, 'checkin-logout');
    await settle();
    http
      .expectOne({ method: 'POST', url: '/api/checkin/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    answerSync(inFlight);
    await settle();
    expect(await storage.load()).toMatchObject({ snapshot: null, lastSyncAt: null });
  });

  it('ao sair, tira a lista da tela e do aparelho sem esperar a resposta do servidor', async () => {
    const { root, settle } = await openWithSnapshot(await makeSnapshot());
    click(root, 'checkin-logout');
    await settle();
    const leaving = http.expectOne({ method: 'POST', url: '/api/checkin/logout' });
    expect(root.querySelector(`[data-testid="checkin-list-toggle-${HEAD_ID}"]`)).toBeNull();
    expect(await storage.load()).toMatchObject({ snapshot: null, pendingEvents: [] });
    leaving.flush(null, { status: 204, statusText: 'No Content' });
    await settle();
  });

  it('ao sair com a lista sendo atualizada, ela não volta para o aparelho', async () => {
    const snap = await makeSnapshot();
    const { root, settle } = await openWithSnapshot(snap);
    click(root, 'checkin-refresh-list');
    await settle();
    const inFlight = http.expectOne({ method: 'GET', url: '/api/checkin/snapshot' });
    click(root, 'checkin-logout');
    await settle();
    http
      .expectOne({ method: 'POST', url: '/api/checkin/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    inFlight.flush(snap);
    await settle();
    expect((await storage.load()).snapshot).toBeNull();
    expect(root.querySelector('[data-testid=checkin-pin-form]')).not.toBeNull();
  });

  it('desfaz a chegada marcada por um aparelho com o relógio adiantado', async () => {
    const ahead = new Date(Date.now() + 20 * 60_000).toISOString();
    const snap = await makeSnapshot();
    const { root, settle } = await openWithSnapshot({
      ...snap,
      families: snap.families.map((family) => ({
        ...family,
        members: family.members.map((member) =>
          member.id === HEAD_ID ? { ...member, checked_in: true, last_event_at: ahead } : member,
        ),
      })),
    });
    expect(textOf(root, 'checkin-count-present')).toBe('1');

    toggle(root, HEAD_ID);
    await settle();
    const undo = nextSync();
    expect(sentEvents(undo)[0]?.action).toBe('undo_check_in');
    expect(Date.parse(sentEvents(undo)[0]?.occurred_at ?? '')).toBe(Date.parse(ahead) + 1);
    answerSync(undo);
    await settle();
    expect(textOf(root, 'checkin-count-present')).toBe('0');
  });

  it('baixa a lista inteira quando o servidor avisa que o delta foi cortado', async () => {
    const snap = await makeSnapshot();
    const { root, settle } = await openWithSnapshot(snap);
    click(root, 'checkin-sync-now');
    await settle();
    answerSync(nextSync(), true);
    await settle();
    http.expectOne('/api/checkin/snapshot').flush({
      ...snap,
      server_time: '2027-05-29T19:00:00Z',
      families: snap.families.map((family) => ({
        ...family,
        members: family.members.map((member) => ({
          ...member,
          checked_in: true,
          last_event_at: '2027-05-29T18:30:00Z',
        })),
      })),
    });
    await settle();
    expect(textOf(root, 'checkin-count-present')).toBe('3');
    expect((await storage.load()).lastSyncAt).toBe('2027-05-29T19:00:00Z');
  });

  it('avisa da fila parada e tenta de novo sozinho, no intervalo e ao voltar para a tela', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    try {
      const { fixture, root, settle } = await openWithSnapshot(await makeSnapshot());
      toggle(root, HEAD_ID);
      await settle();
      nextSync().error(new ProgressEvent('timeout'));
      await settle();
      expect(textOf(root, 'checkin-sync-stalled')).toContain('Não foi possível enviar');

      vi.advanceTimersByTime(30_000);
      await settle();
      nextSync().error(new ProgressEvent('timeout'));
      await settle();

      document.dispatchEvent(new Event('visibilitychange'));
      await settle();
      answerSync(nextSync());
      await settle();
      expect(textOf(root, 'checkin-pending-count')).toBe('0');
      expect(root.querySelector('[data-testid=checkin-sync-stalled]')).toBeNull();

      fixture.destroy();
      vi.advanceTimersByTime(60_000);
      document.dispatchEvent(new Event('visibilitychange'));
      http.expectNone('/api/checkin/sync');
    } finally {
      vi.useRealTimers();
    }
  });

  it('anuncia o aplicativo da recepção só enquanto a tela está aberta', async () => {
    const { fixture } = await openWithSnapshot(await makeSnapshot());
    expect(document.head.querySelector('link[rel=manifest]')?.getAttribute('href')).toBe(
      '/manifest.webmanifest',
    );
    fixture.destroy();
    expect(document.head.querySelector('link[rel=manifest]')).toBeNull();
  });
});
