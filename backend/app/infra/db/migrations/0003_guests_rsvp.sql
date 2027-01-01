-- Configurações do evento, rodadas de confirmação, famílias e membros convidados (Fase 3).

CREATE TABLE event_settings (
    id SMALLINT CONSTRAINT event_settings_pkey PRIMARY KEY DEFAULT 1
        CONSTRAINT event_settings_id_check CHECK (id = 1),
    target_capacity INTEGER NOT NULL DEFAULT 150
        CONSTRAINT event_settings_target_capacity_check CHECK (target_capacity BETWEEN 1 AND 10000),
    weight_adult NUMERIC(3, 2) NOT NULL DEFAULT 1.00
        CONSTRAINT event_settings_weight_adult_check CHECK (weight_adult >= 0 AND weight_adult <= 2),
    weight_child NUMERIC(3, 2) NOT NULL DEFAULT 0.50
        CONSTRAINT event_settings_weight_child_check CHECK (weight_child >= 0 AND weight_child <= 2),
    weight_baby NUMERIC(3, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT event_settings_weight_baby_check CHECK (weight_baby >= 0 AND weight_baby <= 2),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    age_label_baby TEXT NOT NULL DEFAULT 'Bebê (0 a 5 anos)'
        CONSTRAINT event_settings_age_label_baby_check CHECK (char_length(age_label_baby) BETWEEN 1 AND 80),
    age_label_child TEXT NOT NULL DEFAULT 'Criança (6 a 10 anos)'
        CONSTRAINT event_settings_age_label_child_check CHECK (char_length(age_label_child) BETWEEN 1 AND 80),
    age_label_adult TEXT NOT NULL DEFAULT 'Adulto (11+ anos)'
        CONSTRAINT event_settings_age_label_adult_check CHECK (char_length(age_label_adult) BETWEEN 1 AND 80)
);

INSERT INTO event_settings (id, updated_at)
VALUES (1, '2026-01-01T00:00:00Z')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE rsvp_rounds (
    id UUID CONSTRAINT rsvp_rounds_pkey PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    sort_order INTEGER NOT NULL CONSTRAINT rsvp_rounds_sort_order_check CHECK (sort_order >= 1),
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    name TEXT NOT NULL CONSTRAINT rsvp_rounds_name_check CHECK (char_length(name) BETWEEN 1 AND 80)
);

CREATE UNIQUE INDEX rsvp_rounds_one_active_key ON rsvp_rounds (is_active) WHERE is_active = TRUE;

INSERT INTO rsvp_rounds (id, created_at, sort_order, is_active, name)
VALUES ('01980000-0000-7000-8000-000000000001', '2026-01-01T00:00:00Z', 1, TRUE, 'Rodada 1')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE guest_families (
    id UUID CONSTRAINT guest_families_pkey PRIMARY KEY,
    promoted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    max_slots INTEGER NOT NULL CONSTRAINT guest_families_max_slots_check CHECK (max_slots BETWEEN 1 AND 30),
    priority SMALLINT NOT NULL DEFAULT 2 CONSTRAINT guest_families_priority_check CHECK (priority BETWEEN 1 AND 4),
    -- Código legível de 8 caracteres (sem 0/O/1/I): dá acesso à tela /convite.
    invite_code TEXT NOT NULL CONSTRAINT guest_families_invite_code_key UNIQUE
        CONSTRAINT guest_families_invite_code_check CHECK (invite_code ~ '^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{8}$'),
    -- Segredo opaco que entra no QR Code da família e na assinatura do cookie de sessão.
    qr_token TEXT NOT NULL CONSTRAINT guest_families_qr_token_key UNIQUE
        CONSTRAINT guest_families_qr_token_check CHECK (char_length(qr_token) >= 32),
    label TEXT NOT NULL CONSTRAINT guest_families_label_check CHECK (char_length(label) BETWEEN 1 AND 120),
    list_status TEXT NOT NULL CONSTRAINT guest_families_list_status_check
        CHECK (list_status IN ('invited', 'waitlist', 'archived')),
    group_name TEXT NOT NULL DEFAULT 'Geral'
        CONSTRAINT guest_families_group_name_check CHECK (char_length(group_name) BETWEEN 1 AND 80),
    internal_notes TEXT
        CONSTRAINT guest_families_internal_notes_check
        CHECK (internal_notes IS NULL OR char_length(internal_notes) <= 1000)
);

CREATE TABLE guest_members (
    id UUID CONSTRAINT guest_members_pkey PRIMARY KEY,
    family_id UUID NOT NULL
        CONSTRAINT guest_members_family_id_fkey REFERENCES guest_families (id) ON DELETE CASCADE,
    last_confirmed_round_id UUID
        CONSTRAINT guest_members_last_confirmed_round_id_fkey REFERENCES rsvp_rounds (id) ON DELETE SET NULL,
    last_responded_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_head BOOLEAN NOT NULL DEFAULT FALSE,
    whatsapp_opt_out BOOLEAN NOT NULL DEFAULT FALSE,
    full_name TEXT NOT NULL CONSTRAINT guest_members_full_name_check CHECK (char_length(full_name) BETWEEN 1 AND 120),
    phone TEXT CONSTRAINT guest_members_phone_check CHECK (phone IS NULL OR phone ~ '^[0-9]{10,11}$'),
    age_bracket TEXT NOT NULL CONSTRAINT guest_members_age_bracket_check
        CHECK (age_bracket IN ('baby', 'child', 'adult')),
    added_by TEXT NOT NULL CONSTRAINT guest_members_added_by_check
        CHECK (added_by IN ('admin', 'head_of_family')),
    rsvp_status TEXT NOT NULL DEFAULT 'pending' CONSTRAINT guest_members_rsvp_status_check
        CHECK (rsvp_status IN ('pending', 'confirmed', 'declined')),
    dietary_restrictions TEXT
        CONSTRAINT guest_members_dietary_restrictions_check
        CHECK (dietary_restrictions IS NULL OR char_length(dietary_restrictions) <= 300),
    CONSTRAINT guest_members_adult_phone_check
        CHECK (age_bracket <> 'adult' OR (phone IS NOT NULL AND phone ~ '^[0-9]{10,11}$'))
);

CREATE UNIQUE INDEX guest_members_one_head_per_family_key
    ON guest_members (family_id) WHERE is_head = TRUE;

CREATE INDEX guest_families_status_priority_idx
    ON guest_families (list_status, priority, label, id);
CREATE INDEX guest_members_family_id_idx
    ON guest_members (family_id, is_head DESC, created_at, id);
CREATE INDEX guest_members_last_confirmed_round_id_idx
    ON guest_members (last_confirmed_round_id);
CREATE INDEX guest_members_phone_idx
    ON guest_members (phone) WHERE phone IS NOT NULL;

-- Liga o comprador à família criada a partir da aba Compradores.
ALTER TABLE buyers
    ADD CONSTRAINT buyers_linked_family_id_fkey
    FOREIGN KEY (linked_family_id) REFERENCES guest_families (id) ON DELETE SET NULL;
CREATE INDEX buyers_linked_family_id_idx ON buyers (linked_family_id);

-- Dados pessoais e segredos dos convidados nunca entram nas amostras do planejador (pg_stats).
ALTER TABLE guest_families
    ALTER COLUMN invite_code SET STATISTICS 0,
    ALTER COLUMN qr_token SET STATISTICS 0,
    ALTER COLUMN label SET STATISTICS 0,
    ALTER COLUMN internal_notes SET STATISTICS 0;
ALTER TABLE guest_members
    ALTER COLUMN full_name SET STATISTICS 0,
    ALTER COLUMN phone SET STATISTICS 0,
    ALTER COLUMN dietary_restrictions SET STATISTICS 0;

ALTER TABLE event_settings SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE rsvp_rounds SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE guest_families SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE guest_members SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
