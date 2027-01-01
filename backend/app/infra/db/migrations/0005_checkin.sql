-- Check-in offline por QR Code na recepção: PINs temporários e eventos idempotentes (Fase 5).

CREATE TABLE checkin_pins (
    id UUID PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    pin_hash TEXT NOT NULL CONSTRAINT checkin_pins_pin_hash_key UNIQUE CHECK (char_length(pin_hash) = 64),
    label TEXT NOT NULL CHECK (char_length(label) BETWEEN 1 AND 80),
    created_by_email TEXT NOT NULL CHECK (
        created_by_email = lower(created_by_email) AND char_length(created_by_email) BETWEEN 3 AND 254
    ),
    CHECK (expires_at > created_at)
) WITH (autovacuum_vacuum_threshold = 0, autovacuum_analyze_threshold = 0);

CREATE TABLE checkin_events (
    event_id UUID PRIMARY KEY,
    family_id UUID REFERENCES guest_families (id) ON DELETE SET NULL,
    member_id UUID REFERENCES guest_members (id) ON DELETE SET NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    action TEXT NOT NULL CHECK (action IN ('check_in', 'undo_check_in', 'exceptional_entry')),
    exceptional_name TEXT CHECK (exceptional_name IS NULL OR char_length(exceptional_name) BETWEEN 1 AND 120),
    exceptional_notes TEXT CHECK (exceptional_notes IS NULL OR char_length(exceptional_notes) <= 300),
    device_id TEXT NOT NULL CHECK (char_length(device_id) BETWEEN 1 AND 80),
    operator_label TEXT NOT NULL CHECK (char_length(operator_label) BETWEEN 1 AND 80),
    CONSTRAINT checkin_events_exceptional_check CHECK (
        (action = 'exceptional_entry' AND exceptional_name IS NOT NULL)
        OR (action <> 'exceptional_entry' AND exceptional_name IS NULL)
    )
) WITH (autovacuum_vacuum_threshold = 0, autovacuum_analyze_threshold = 0);

-- Índices para listagem de PINs, chaves estrangeiras, último estado por convidado e sync incremental.
CREATE INDEX checkin_pins_created_at_idx
    ON checkin_pins (created_at DESC, id DESC);
CREATE INDEX checkin_events_member_time_idx
    ON checkin_events (member_id, occurred_at DESC, event_id DESC);
CREATE INDEX checkin_events_family_id_idx
    ON checkin_events (family_id);
CREATE INDEX checkin_events_synced_at_idx
    ON checkin_events (synced_at DESC, event_id DESC);

-- Hash do PIN, e-mail de quem criou e registros de entrada excepcional não entram nas amostras do planejador.
ALTER TABLE checkin_pins
    ALTER COLUMN pin_hash SET STATISTICS 0,
    ALTER COLUMN created_by_email SET STATISTICS 0;
ALTER TABLE checkin_events
    ALTER COLUMN exceptional_name SET STATISTICS 0,
    ALTER COLUMN exceptional_notes SET STATISTICS 0,
    ALTER COLUMN operator_label SET STATISTICS 0;
