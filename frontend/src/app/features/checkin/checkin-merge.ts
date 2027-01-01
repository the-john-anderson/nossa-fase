import {
  type CheckinEvent,
  type CheckinSnapshot,
  type CheckinSnapshotFamily,
  type CheckinSnapshotMember,
  type SyncCheckinEventInput,
} from '../../core/api/models';

export const MAX_SYNC_BATCH_SIZE = 25;

export interface CheckinViewState {
  readonly families: readonly CheckinSnapshotFamily[];
  readonly exceptionalEntries: readonly CheckinEvent[];
  readonly checkedInCount: number;
  readonly expectedConfirmedCount: number;
  readonly totalInvitedCount: number;
}

interface MemberEventStamp {
  readonly checkedIn: boolean;
  readonly occurredAt: string;
  readonly eventId: string;
}

function isNewerEvent(
  candidateOccurredAt: string,
  candidateEventId: string,
  currentOccurredAt: string | null,
  currentEventId: string,
): boolean {
  if (currentOccurredAt === null) {
    return true;
  }
  const candidateMs = Date.parse(candidateOccurredAt);
  const currentMs = Date.parse(currentOccurredAt);
  if (candidateMs !== currentMs) {
    return candidateMs > currentMs;
  }
  return candidateEventId > currentEventId;
}

/**
 * Combina o snapshot baixado do servidor com eventos sincronizados de outros aparelhos e a fila
 * pendente local, usando exatamente a mesma regra de resolução de conflito do servidor:
 * vence o maior `(occurred_at, event_id)` por `member_id`.
 */
export function buildCheckinViewState(
  snapshot: CheckinSnapshot,
  deltaEvents: readonly CheckinEvent[],
  pendingEvents: readonly SyncCheckinEventInput[],
): CheckinViewState {
  const memberState = new Map<string, MemberEventStamp>();
  for (const family of snapshot.families) {
    for (const member of family.members) {
      if (member.last_event_at !== null) {
        memberState.set(member.id, {
          checkedIn: member.checked_in,
          occurredAt: member.last_event_at,
          eventId: '',
        });
      }
    }
  }

  const exceptionalById = new Map<string, CheckinEvent>();
  for (const entry of snapshot.exceptional_entries) {
    exceptionalById.set(entry.event_id, entry);
  }

  const applyMemberEvent = (
    memberId: string,
    checkedIn: boolean,
    occurredAt: string,
    eventId: string,
  ): void => {
    const current = memberState.get(memberId);
    if (
      current === undefined ||
      isNewerEvent(occurredAt, eventId, current.occurredAt, current.eventId)
    ) {
      memberState.set(memberId, { checkedIn, occurredAt, eventId });
    }
  };

  for (const event of deltaEvents) {
    if (event.action === 'exceptional_entry') {
      exceptionalById.set(event.event_id, event);
    } else if (event.member_id !== null) {
      applyMemberEvent(
        event.member_id,
        event.action === 'check_in',
        event.occurred_at,
        event.event_id,
      );
    }
  }

  for (const pending of pendingEvents) {
    if (pending.action === 'exceptional_entry' && pending.exceptional_name !== null) {
      exceptionalById.set(pending.event_id, {
        event_id: pending.event_id,
        family_id: null,
        member_id: null,
        action: 'exceptional_entry',
        exceptional_name: pending.exceptional_name,
        exceptional_notes: pending.exceptional_notes,
        device_id: pending.device_id,
        operator_label: snapshot.operator_label,
        occurred_at: pending.occurred_at,
        synced_at: pending.occurred_at,
      });
    } else if (pending.member_id !== null) {
      applyMemberEvent(
        pending.member_id,
        pending.action === 'check_in',
        pending.occurred_at,
        pending.event_id,
      );
    }
  }

  let checkedInCount = 0;
  let expectedConfirmedCount = 0;
  let totalInvitedCount = 0;

  const families: CheckinSnapshotFamily[] = snapshot.families.map((family) => {
    const members: CheckinSnapshotMember[] = family.members.map((member) => {
      const latest = memberState.get(member.id);
      const checkedIn = latest?.checkedIn ?? member.checked_in;
      const lastEventAt = latest?.occurredAt ?? member.last_event_at;
      if (family.list_status === 'invited') {
        totalInvitedCount += 1;
        if (member.rsvp_status === 'confirmed') {
          expectedConfirmedCount += 1;
        }
      }
      if (checkedIn) {
        checkedInCount += 1;
      }
      return {
        ...member,
        checked_in: checkedIn,
        last_event_at: lastEventAt,
      };
    });
    return { ...family, members };
  });

  const exceptionalEntries = [...exceptionalById.values()].sort((a, b) =>
    b.occurred_at.localeCompare(a.occurred_at),
  );

  return {
    families,
    exceptionalEntries,
    checkedInCount,
    expectedConfirmedCount,
    totalInvitedCount,
  };
}

export function normalizeSearch(value: string): string {
  return value
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase()
    .trim();
}

export function filterFamilies(
  families: readonly CheckinSnapshotFamily[],
  rawQuery: string,
): readonly CheckinSnapshotFamily[] {
  const query = normalizeSearch(rawQuery);
  if (!query) {
    return families;
  }
  const digits = query.replace(/\D/g, '');
  return families.filter((family) => {
    if (
      normalizeSearch(family.label).includes(query) ||
      normalizeSearch(family.group_name).includes(query) ||
      normalizeSearch(family.invite_code).includes(query)
    ) {
      return true;
    }
    return family.members.some((member) => {
      if (normalizeSearch(member.full_name).includes(query)) {
        return true;
      }
      if (digits.length >= 3 && member.phone?.includes(digits)) {
        return true;
      }
      return false;
    });
  });
}

export async function sha256Hex(value: string): Promise<string> {
  const data = new TextEncoder().encode(value);
  const digest = await globalThis.crypto.subtle.digest('SHA-256', data);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

/**
 * Localiza uma família offline a partir do conteúdo lido no QR Code (`NF1:<token>`) ou do código
 * legível de 8 caracteres (ou URL completa `/convite?c=CODIGO`).
 */
export async function matchQrOrCode(
  families: readonly CheckinSnapshotFamily[],
  rawInput: string,
): Promise<CheckinSnapshotFamily | null> {
  const trimmed = rawInput.trim();
  if (!trimmed) {
    return null;
  }
  if (trimmed.startsWith('NF1:')) {
    const hashed = await sha256Hex(trimmed);
    return families.find((family) => family.qr_code_hash === hashed) ?? null;
  }
  const codeFromUrl = /[?&]c=([A-Za-z0-9]+)/i.exec(trimmed)?.[1];
  const normalizedCode = (codeFromUrl ?? trimmed).replace(/[\s-]+/g, '').toUpperCase();
  const byCode = families.find((family) => family.invite_code.toUpperCase() === normalizedCode);
  if (byCode !== undefined) {
    return byCode;
  }
  const directHash = await sha256Hex(`NF1:${trimmed}`);
  return families.find((family) => family.qr_code_hash === directHash) ?? null;
}

export function formatPinDisplay(pin: string): string {
  const digits = pin.replace(/\D/g, '');
  if (digits.length === 8) {
    return `${digits.slice(0, 4)}-${digits.slice(4)}`;
  }
  return pin;
}
