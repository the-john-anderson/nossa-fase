import {
  array,
  boolean,
  type Decoded,
  integer,
  matching,
  nullable,
  object,
  oneOf,
  string,
} from './decode';

const DECIMAL_STR = matching(/^-?\d{1,6}\.\d{2}$/, 'número decimal');
const WEIGHT_STR = matching(/^(?:[01]\.\d{2}|2\.00)$/, 'peso decimal');

export const guestListStatus = oneOf(['invited', 'waitlist', 'archived']);
export const ageBracket = oneOf(['baby', 'child', 'adult']);
export const addedBy = oneOf(['admin', 'head_of_family']);
export const rsvpStatus = oneOf(['pending', 'confirmed', 'declined']);
export const dressCodeRole = oneOf(['bride', 'bridesmaids', 'groomsmen', 'groom']);

export type GuestListStatus = Decoded<typeof guestListStatus>;
export type AgeBracket = Decoded<typeof ageBracket>;
export type AddedBy = Decoded<typeof addedBy>;
export type RsvpStatus = Decoded<typeof rsvpStatus>;
export type DressCodeRole = Decoded<typeof dressCodeRole>;

export const eventSettingsDecoder = object({
  target_capacity: integer(1, 10000),
  weight_adult: WEIGHT_STR,
  weight_child: WEIGHT_STR,
  weight_baby: WEIGHT_STR,
  age_label_baby: string,
  age_label_child: string,
  age_label_adult: string,
  updated_at: string,
});

export const rsvpRoundDecoder = object({
  id: string,
  name: string,
  sort_order: integer(1),
  is_active: boolean,
  created_at: string,
});

export const adminRoundsDecoder = object({
  rounds: array(rsvpRoundDecoder),
});

export const adminGuestMemberDecoder = object({
  id: string,
  family_id: string,
  full_name: string,
  phone: nullable(string),
  age_bracket: ageBracket,
  is_head: boolean,
  added_by: addedBy,
  rsvp_status: rsvpStatus,
  last_confirmed_round_id: nullable(string),
  last_responded_at: nullable(string),
  dietary_restrictions: nullable(string),
  whatsapp_opt_out: boolean,
  created_at: string,
  updated_at: string,
});

export const adminGuestFamilyDecoder = object({
  id: string,
  invite_code: string,
  label: string,
  list_status: guestListStatus,
  priority: integer(1, 4),
  group_name: string,
  max_slots: integer(1, 30),
  internal_notes: nullable(string),
  promoted_at: nullable(string),
  created_at: string,
  updated_at: string,
  members: array(adminGuestMemberDecoder),
});

export const adminGuestsListDecoder = object({
  families: array(adminGuestFamilyDecoder),
  active_round: rsvpRoundDecoder,
  settings: eventSettingsDecoder,
});

const bracketCounts = object({
  confirmed: integer(0),
  pending: integer(0),
  declined: integer(0),
});

export const guestSummaryDecoder = object({
  target_capacity: integer(1),
  buffet_confirmed_slots: DECIMAL_STR,
  buffet_pending_slots: DECIMAL_STR,
  buffet_committed_slots: DECIMAL_STR,
  buffet_remaining_slots: DECIMAL_STR,
  physical_confirmed: integer(0),
  physical_pending: integer(0),
  physical_declined: integer(0),
  physical_total: integer(0),
  adult: bracketCounts,
  child: bracketCounts,
  baby: bracketCounts,
  awaiting_reconfirmation: integer(0),
  waitlist_families: integer(0),
  waitlist_people: integer(0),
  active_round: rsvpRoundDecoder,
});

export const buyerPromoteDecoder = object({
  buyer_id: string,
  linked_family_id: string,
  family: adminGuestFamilyDecoder,
});

export const importRowErrorDecoder = object({
  row: integer(1),
  field: string,
  message: string,
});

export const importPreviewDecoder = object({
  rows_checked: integer(0),
  new_families: integer(0),
  updated_families: integer(0),
  new_members: integer(0),
  updated_members: integer(0),
  errors: array(importRowErrorDecoder),
});

export const importCommitDecoder = object({
  rows_checked: integer(0),
  new_families: integer(0),
  updated_families: integer(0),
  new_members: integer(0),
  updated_members: integer(0),
});

export const eventInfoDecoder = object({
  venue_name: string,
  address: string,
  event_date: string,
  start_time: string,
  end_time: string,
  timezone: string,
  maps: object({
    google_maps_url: string,
    waze_url: string,
    uber_url: string,
    nine_nine_url: string,
  }),
  instagram: object({
    handle: string,
    profile_url: string,
    embed_url: string,
  }),
  parking: object({
    description: string,
    spots: nullable(integer(1)),
  }),
  transit: array(object({ mode: string, name: string, distance: string })),
  hotels: array(
    object({
      name: string,
      address: string,
      phone: string,
      price_range: nullable(string),
    }),
  ),
  dress_code: object({
    style: string,
    summary: string,
    reserved_colors: array(
      object({
        role: dressCodeRole,
        label: string,
        color_name: string,
        hex: string,
      }),
    ),
  }),
  rules: array(string),
  planner: object({
    name: string,
    whatsapp_phone: string,
    whatsapp_url: string,
  }),
});

export const inviteMemberDecoder = object({
  id: string,
  full_name: string,
  phone: nullable(string),
  age_bracket: ageBracket,
  is_head: boolean,
  rsvp_status: rsvpStatus,
  last_confirmed_round_id: nullable(string),
  last_responded_at: nullable(string),
  dietary_restrictions: nullable(string),
});

export const inviteSessionDecoder = object({
  family: object({
    id: string,
    invite_code: string,
    label: string,
    max_slots: integer(1, 30),
    members: array(inviteMemberDecoder),
  }),
  active_round: rsvpRoundDecoder,
  age_labels: object({
    baby: string,
    child: string,
    adult: string,
  }),
  event_info: eventInfoDecoder,
});

export type EventSettings = Decoded<typeof eventSettingsDecoder>;
export type RsvpRound = Decoded<typeof rsvpRoundDecoder>;
export type AdminRounds = Decoded<typeof adminRoundsDecoder>;
export type AdminGuestMember = Decoded<typeof adminGuestMemberDecoder>;
export type AdminGuestFamily = Decoded<typeof adminGuestFamilyDecoder>;
export type AdminGuestsList = Decoded<typeof adminGuestsListDecoder>;
export type GuestSummary = Decoded<typeof guestSummaryDecoder>;
export type BuyerPromoteView = Decoded<typeof buyerPromoteDecoder>;
export type ImportPreview = Decoded<typeof importPreviewDecoder>;
export type ImportCommitResult = Decoded<typeof importCommitDecoder>;
export type EventInfo = Decoded<typeof eventInfoDecoder>;
export type InviteMember = Decoded<typeof inviteMemberDecoder>;
export type InviteSession = Decoded<typeof inviteSessionDecoder>;

export interface EventSettingsUpdateRequest {
  readonly target_capacity: number;
  readonly weight_adult: string;
  readonly weight_child: string;
  readonly weight_baby: string;
  readonly age_label_baby: string;
  readonly age_label_child: string;
  readonly age_label_adult: string;
}

export interface CreateRsvpRoundRequest {
  readonly name: string;
  readonly activate: boolean;
}

export interface CreateGuestMemberRequest {
  readonly full_name: string;
  readonly phone: string | null;
  readonly age_bracket: AgeBracket;
  readonly is_head: boolean;
  readonly dietary_restrictions?: string | null;
}

export interface UpdateGuestMemberRequest {
  readonly full_name: string;
  readonly phone: string | null;
  readonly age_bracket: AgeBracket;
  readonly is_head: boolean;
  readonly rsvp_status: RsvpStatus;
  readonly dietary_restrictions: string | null;
  readonly whatsapp_opt_out: boolean;
}

export interface CreateGuestFamilyRequest {
  readonly label: string;
  readonly list_status: GuestListStatus;
  readonly priority: number;
  readonly group_name: string;
  readonly max_slots: number;
  readonly internal_notes: string | null;
  readonly members: readonly CreateGuestMemberRequest[];
}

export interface UpdateGuestFamilyRequest {
  readonly label: string;
  readonly list_status: GuestListStatus;
  readonly priority: number;
  readonly group_name: string;
  readonly max_slots: number;
  readonly internal_notes: string | null;
}

export interface PromoteBuyerRequest {
  readonly list_status: 'invited' | 'waitlist';
  readonly priority: number;
  readonly group_name: string;
  readonly max_slots: number;
  readonly internal_notes?: string | null;
}

export interface MemberRsvpRequest {
  readonly member_id: string;
  readonly rsvp_status: 'confirmed' | 'declined';
  readonly dietary_restrictions: string | null;
}

export interface CompanionRequest {
  readonly full_name: string;
  readonly age_bracket: AgeBracket;
  readonly phone: string | null;
  readonly dietary_restrictions: string | null;
}

export interface SubmitRsvpRequest {
  readonly actor_member_id: string | null;
  readonly responses: readonly MemberRsvpRequest[];
  readonly new_companions: readonly CompanionRequest[];
}
