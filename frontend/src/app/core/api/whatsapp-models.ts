import { array, type Decoded, integer, nullable, object, oneOf, string } from './decode';

export const whatsappTemplate = oneOf([
  'convite_inicial',
  'lembrete_rodada',
  'vespera_qrcode',
  'alerta_acompanhante_recusado',
]);
export const whatsappCampaignTemplate = oneOf([
  'convite_inicial',
  'lembrete_rodada',
  'vespera_qrcode',
]);
export const whatsappTriggerType = oneOf([
  'manual_campaign',
  'auto_companion_declined',
  'eve_qr_code',
]);
export const whatsappMessageStatus = oneOf(['queued', 'sent', 'delivered', 'read', 'failed']);
export const whatsappRecipientFilter = oneOf(['all_invited', 'pending_in_round', 'confirmed']);
export const whatsappProviderKind = oneOf(['mock', 'meta']);

export type WhatsAppTemplate = Decoded<typeof whatsappTemplate>;
export type WhatsAppCampaignTemplate = Decoded<typeof whatsappCampaignTemplate>;
export type WhatsAppTriggerType = Decoded<typeof whatsappTriggerType>;
export type WhatsAppMessageStatus = Decoded<typeof whatsappMessageStatus>;
export type WhatsAppRecipientFilter = Decoded<typeof whatsappRecipientFilter>;
export type WhatsAppProviderKind = Decoded<typeof whatsappProviderKind>;

export const whatsappMessageDecoder = object({
  id: string,
  family_id: string,
  member_id: string,
  round_id: nullable(string),
  family_label: string,
  member_name: string,
  template_name: whatsappTemplate,
  phone: string,
  trigger_type: whatsappTriggerType,
  meta_message_id: nullable(string),
  status: whatsappMessageStatus,
  error_detail: nullable(string),
  created_at: string,
  updated_at: string,
});

export const adminWhatsAppMessagesDecoder = object({
  provider: whatsappProviderKind,
  messages: array(whatsappMessageDecoder),
  next_before: nullable(string),
});

export const dispatchWhatsAppResultDecoder = object({
  template_name: whatsappTemplate,
  trigger_type: whatsappTriggerType,
  round_id: string,
  targeted: integer(0),
  sent: integer(0),
  failed: integer(0),
  skipped_declined: integer(0),
  skipped_opt_out: integer(0),
  skipped_no_phone: integer(0),
});

export type WhatsAppMessage = Decoded<typeof whatsappMessageDecoder>;
export type AdminWhatsAppMessagesPage = Decoded<typeof adminWhatsAppMessagesDecoder>;
export type DispatchWhatsAppResult = Decoded<typeof dispatchWhatsAppResultDecoder>;

export interface DispatchWhatsAppRequest {
  readonly template_name: WhatsAppCampaignTemplate;
  readonly recipient_filter: WhatsAppRecipientFilter;
  readonly include_qr_image_header?: boolean;
}
