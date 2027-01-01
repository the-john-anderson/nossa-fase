-- Entrada no painel por código enviado ao e-mail. Os e-mails aceitos ficam na configuração, não aqui: não há cadastro.
CREATE TABLE admin_otp_codes (
    -- Vai em um cookie de quem pediu: o código só vale naquele navegador.
    id UUID CONSTRAINT admin_otp_codes_pkey PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0 CONSTRAINT admin_otp_codes_attempts_check CHECK (attempts >= 0),
    email_normalized TEXT NOT NULL
        CONSTRAINT admin_otp_codes_email_normalized_check CHECK (email_normalized = lower(email_normalized)),
    -- HMAC com uma chave que não está no banco: seis dígitos com um hash comum cairiam em um segundo.
    code_hash TEXT NOT NULL
);

CREATE INDEX admin_otp_codes_email_created_at_idx ON admin_otp_codes (email_normalized, created_at);
CREATE INDEX admin_otp_codes_created_at_idx ON admin_otp_codes (created_at);

CREATE TABLE admin_sessions (
    id UUID CONSTRAINT admin_sessions_pkey PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    token_hash TEXT NOT NULL CONSTRAINT admin_sessions_token_hash_key UNIQUE,
    email_normalized TEXT NOT NULL
        CONSTRAINT admin_sessions_email_normalized_check CHECK (email_normalized = lower(email_normalized)),
    role TEXT NOT NULL CONSTRAINT admin_sessions_role_check CHECK (role IN ('couple', 'planner'))
);

CREATE INDEX admin_sessions_expires_at_idx ON admin_sessions (expires_at);

-- Texto sem acento e em minúsculas, para achar "João" digitando "joao". As duas listas têm a mesma ordem.
CREATE FUNCTION fold_text(value TEXT) RETURNS TEXT
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    RETURN translate(
        lower(value), 'áàâãäåéèêëíìîïóòôõöúùûüçñý', 'aaaaaaeeeeiiiiooooouuuucny'
    );

-- Quem fechou a Mochila ao menos uma vez, tenha pago ou não: o contato que os noivos usam para agradecer e convidar.
CREATE TABLE buyers (
    id UUID CONSTRAINT buyers_pkey PRIMARY KEY,
    -- Família de convidados a que o casal ligou este contato.
    linked_family_id UUID,
    last_order_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    orders_count INTEGER NOT NULL DEFAULT 1 CONSTRAINT buyers_orders_count_check CHECK (orders_count >= 1),
    has_paid_order BOOLEAN NOT NULL DEFAULT FALSE,
    email_normalized TEXT NOT NULL CONSTRAINT buyers_email_normalized_key UNIQUE
        CONSTRAINT buyers_email_normalized_check CHECK (email_normalized = lower(email_normalized)),
    full_name TEXT NOT NULL CONSTRAINT buyers_full_name_check CHECK (char_length(full_name) BETWEEN 1 AND 100),
    phone TEXT NOT NULL CONSTRAINT buyers_phone_check CHECK (phone ~ '^[0-9]{10,11}$'),
    last_order_status TEXT NOT NULL CONSTRAINT buyers_last_order_status_check
        CHECK (last_order_status IN ('pending', 'paid', 'declined', 'expired', 'refunded'))
);

CREATE INDEX buyers_last_order_at_idx ON buyers (last_order_at DESC, id DESC);
CREATE INDEX buyers_paid_last_order_at_idx ON buyers (has_paid_order, last_order_at DESC, id DESC);
-- O pedido guarda o e-mail como foi digitado; é por aqui que se acham os outros pedidos da mesma pessoa.
CREATE INDEX orders_payer_email_idx ON orders (lower(payer_email)) WHERE payer_email IS NOT NULL;

-- Dados pessoais e credenciais nunca entram nas amostras do planejador (pg_stats).
ALTER TABLE admin_otp_codes
    ALTER COLUMN email_normalized SET STATISTICS 0,
    ALTER COLUMN code_hash SET STATISTICS 0;
ALTER TABLE admin_sessions
    ALTER COLUMN token_hash SET STATISTICS 0,
    ALTER COLUMN email_normalized SET STATISTICS 0;
ALTER TABLE buyers
    ALTER COLUMN email_normalized SET STATISTICS 0,
    ALTER COLUMN full_name SET STATISTICS 0,
    ALTER COLUMN phone SET STATISTICS 0;
ALTER INDEX orders_payer_email_idx ALTER COLUMN 1 SET STATISTICS 0;

ALTER TABLE admin_otp_codes SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE admin_sessions SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE buyers SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
