-- Histórico de disparos via WhatsApp Meta Cloud API (Fase 4).

CREATE TABLE whatsapp_messages (
    id UUID PRIMARY KEY,
    family_id UUID NOT NULL REFERENCES guest_families (id) ON DELETE CASCADE,
    member_id UUID NOT NULL REFERENCES guest_members (id) ON DELETE CASCADE,
    round_id UUID REFERENCES rsvp_rounds (id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    template_name TEXT NOT NULL CHECK (
        template_name IN (
            'convite_inicial',
            'lembrete_rodada',
            'vespera_qrcode',
            'alerta_acompanhante_recusado'
        )
    ),
    phone TEXT NOT NULL CHECK (phone ~ '^[0-9]{10,11}$'),
    trigger_type TEXT NOT NULL CHECK (
        trigger_type IN ('manual_campaign', 'auto_companion_declined', 'eve_qr_code')
    ),
    meta_message_id TEXT CONSTRAINT whatsapp_messages_meta_message_id_key UNIQUE
        CHECK (meta_message_id IS NULL OR char_length(meta_message_id) BETWEEN 1 AND 160),
    status TEXT NOT NULL CHECK (status IN ('queued', 'sent', 'delivered', 'read', 'failed')),
    error_detail TEXT CHECK (error_detail IS NULL OR char_length(error_detail) <= 500)
) WITH (autovacuum_vacuum_threshold = 0, autovacuum_analyze_threshold = 0);

-- Índices das chaves estrangeiras e da listagem paginada no painel.
CREATE INDEX whatsapp_messages_family_id_idx
    ON whatsapp_messages (family_id, created_at DESC, id DESC);
CREATE INDEX whatsapp_messages_member_id_idx
    ON whatsapp_messages (member_id, created_at DESC, id DESC);
CREATE INDEX whatsapp_messages_round_id_idx
    ON whatsapp_messages (round_id);
CREATE INDEX whatsapp_messages_created_at_idx
    ON whatsapp_messages (created_at DESC, id DESC);

-- Telefone e detalhe de erro não entram nas amostras estatísticas do planejador.
ALTER TABLE whatsapp_messages
    ALTER COLUMN phone SET STATISTICS 0,
    ALTER COLUMN error_detail SET STATISTICS 0;
