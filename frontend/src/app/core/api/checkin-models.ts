import { array, boolean, type Decoded, integer, nullable, object, oneOf, string } from './decode';
import { ageBracket, guestListStatus, rsvpStatus } from './guest-models';

export const checkinAction = oneOf(['check_in', 'undo_check_in', 'exceptional_entry']);
export type CheckinAction = Decoded<typeof checkinAction>;

export const checkinPinDecoder = object({
  id: string,
  label: string,
  created_by_email: string,
  created_at: string,
  expires_at: string,
  revoked_at: nullable(string),
});

export const issuedCheckinPinDecoder = object({
  pin: string,
  record: checkinPinDecoder,
});

export const adminCheckinPinsDecoder = object({
  pins: array(checkinPinDecoder),
});

export const checkinSessionDecoder = object({
  pin_id: string,
  operator_label: string,
  expires_at: string,
});

export const checkinEventDecoder = object({
  event_id: string,
  family_id: nullable(string),
  member_id: nullable(string),
  action: checkinAction,
  exceptional_name: nullable(string),
  exceptional_notes: nullable(string),
  device_id: string,
  operator_label: string,
  occurred_at: string,
  synced_at: string,
});

export const checkinSnapshotMemberDecoder = object({
  id: string,
  full_name: string,
  phone: nullable(string),
  age_bracket: ageBracket,
  is_head: boolean,
  rsvp_status: rsvpStatus,
  dietary_restrictions: nullable(string),
  checked_in: boolean,
  last_event_at: nullable(string),
});

export const checkinSnapshotFamilyDecoder = object({
  id: string,
  invite_code: string,
  qr_code_hash: string,
  label: string,
  list_status: guestListStatus,
  group_name: string,
  max_slots: integer(1),
  members: array(checkinSnapshotMemberDecoder),
});

export const checkinSnapshotDecoder = object({
  server_time: string,
  operator_label: string,
  families: array(checkinSnapshotFamilyDecoder),
  exceptional_entries: array(checkinEventDecoder),
});

export const checkinSyncResultDecoder = object({
  accepted_ids: array(string),
  delta_events: array(checkinEventDecoder),
  delta_truncated: boolean,
  server_time: string,
});

export const checkinSummaryDecoder = object({
  checked_in_members: integer(0),
  expected_confirmed_members: integer(0),
  total_invited_members: integer(0),
  exceptional_count: integer(0),
  exceptional_entries: array(checkinEventDecoder),
  recent_events: array(checkinEventDecoder),
});

export type CheckinPin = Decoded<typeof checkinPinDecoder>;
export type IssuedCheckinPin = Decoded<typeof issuedCheckinPinDecoder>;
export type AdminCheckinPins = Decoded<typeof adminCheckinPinsDecoder>;
export type CheckinSession = Decoded<typeof checkinSessionDecoder>;
export type CheckinEvent = Decoded<typeof checkinEventDecoder>;
export type CheckinSnapshotMember = Decoded<typeof checkinSnapshotMemberDecoder>;
export type CheckinSnapshotFamily = Decoded<typeof checkinSnapshotFamilyDecoder>;
export type CheckinSnapshot = Decoded<typeof checkinSnapshotDecoder>;
export type CheckinSyncResult = Decoded<typeof checkinSyncResultDecoder>;
export type CheckinSummary = Decoded<typeof checkinSummaryDecoder>;

export interface CreateCheckinPinRequest {
  readonly label: string;
}

export interface SyncCheckinEventInput {
  readonly event_id: string;
  readonly action: CheckinAction;
  readonly family_id: string | null;
  readonly member_id: string | null;
  readonly exceptional_name: string | null;
  readonly exceptional_notes: string | null;
  readonly device_id: string;
  readonly occurred_at: string;
}

export interface SyncCheckinBatchRequest {
  readonly events: readonly SyncCheckinEventInput[];
  readonly since: string | null;
}
