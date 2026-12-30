-- Esquema inicial. O dinheiro fica em centavos (BIGINT) e os instantes em TIMESTAMPTZ. Os ids são UUIDv7 gerados pelo
-- site, então a ordem deles é a do tempo. Em cada tabela os campos de tamanho fixo vêm antes dos textos: na ordem
-- contrária, o PostgreSQL deixaria espaço vazio entre eles.
CREATE TABLE orders (
    id UUID CONSTRAINT orders_pkey PRIMARY KEY,
    idempotency_key UUID NOT NULL CONSTRAINT orders_idempotency_key_key UNIQUE,
    gifts_cents BIGINT NOT NULL CONSTRAINT orders_gifts_cents_check CHECK (gifts_cents > 0),
    immortal_cents BIGINT NOT NULL CONSTRAINT orders_immortal_cents_check CHECK (immortal_cents >= 0),
    created_at TIMESTAMPTZ NOT NULL,
    -- Última vez que uma cobrança foi tentada de novo; nulo enquanto só houve a primeira, feita em created_at.
    charge_attempted_at TIMESTAMPTZ,
    paid_at TIMESTAMPTZ,
    -- A decisão de desfazer a cobrança de dois cartões. Gravada antes da primeira devolução, impede que uma nova
    -- tentativa volte a cobrar.
    undoing_at TIMESTAMPTZ,
    pix_expires_at TIMESTAMPTZ,
    privacy_accepted_at TIMESTAMPTZ,
    anonymized_at TIMESTAMPTZ,
    boleto_due_date DATE,
    installments SMALLINT NOT NULL CONSTRAINT orders_installments_check CHECK (installments BETWEEN 1 AND 21),
    status TEXT NOT NULL CONSTRAINT orders_status_check
        CHECK (status IN ('pending', 'paid', 'declined', 'expired', 'refunded')),
    charge_state TEXT NOT NULL CONSTRAINT orders_charge_state_check
        CHECK (charge_state IN ('in_flight', 'created', 'ambiguous', 'not_charged')),
    method TEXT NOT NULL CONSTRAINT orders_method_check
        CHECK (method IN ('pix', 'credit_card', 'boleto', 'two_cards', 'pix_automatic')),
    immortal_tier TEXT NOT NULL CONSTRAINT orders_immortal_tier_check
        CHECK (immortal_tier IN ('none', 'common', 'gold', 'legendary')),
    nickname TEXT,
    message TEXT,
    payer_name TEXT,
    payer_email TEXT,
    gateway_payment_id TEXT,
    gateway_installment_id TEXT,
    pix_qr_code TEXT,
    pix_copy_paste TEXT,
    boleto_line TEXT,
    boleto_barcode TEXT,
    privacy_version TEXT,
    fingerprint TEXT NOT NULL,
    CONSTRAINT orders_silent_check CHECK (immortal_tier <> 'none' OR (message IS NULL AND nickname IS NULL)),
    CONSTRAINT orders_message_check CHECK (
        immortal_tier = 'none' OR message IS NOT NULL OR anonymized_at IS NOT NULL
    ),
    CONSTRAINT orders_privacy_check CHECK ((privacy_version IS NULL) = (privacy_accepted_at IS NULL)),
    CONSTRAINT orders_payer_check CHECK (
        (payer_name IS NULL) = (anonymized_at IS NOT NULL) AND (payer_email IS NULL) = (anonymized_at IS NOT NULL)
    ),
    CONSTRAINT orders_anonymized_check CHECK (
        anonymized_at IS NULL
        OR (nickname IS NULL AND message IS NULL AND pix_qr_code IS NULL AND boleto_line IS NULL AND fingerprint = '')
    ),
    -- Com dois cartões, o parcelamento de cada um fica em order_cards.
    CONSTRAINT orders_single_payment_check CHECK (method IN ('credit_card', 'pix_automatic') OR installments = 1),
    CONSTRAINT orders_pix_automatic_check CHECK (method <> 'pix_automatic' OR installments BETWEEN 2 AND 12),
    CONSTRAINT orders_pix_check CHECK (num_nonnulls(pix_qr_code, pix_copy_paste, pix_expires_at) IN (0, 3)),
    CONSTRAINT orders_boleto_check CHECK (num_nonnulls(boleto_line, boleto_barcode, boleto_due_date) IN (0, 3))
);

CREATE INDEX orders_gateway_payment_id_idx ON orders (gateway_payment_id) WHERE gateway_payment_id IS NOT NULL;
CREATE INDEX orders_gateway_installment_id_idx ON orders (gateway_installment_id)
    WHERE gateway_installment_id IS NOT NULL;
-- As rondas de cobrança e de faxina só olham estes dois grupos, que são pequenos perto do total.
CREATE INDEX orders_pending_created_at_idx ON orders (created_at) WHERE status = 'pending';
CREATE INDEX orders_unpaid_created_at_idx ON orders (created_at)
    WHERE status IN ('declined', 'expired') AND paid_at IS NULL;

CREATE TABLE order_lines (
    order_id UUID NOT NULL CONSTRAINT order_lines_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    amount_cents BIGINT NOT NULL CONSTRAINT order_lines_amount_cents_check CHECK (amount_cents > 0),
    price_cents BIGINT NOT NULL CONSTRAINT order_lines_price_cents_check CHECK (price_cents > 0),
    position SMALLINT NOT NULL CONSTRAINT order_lines_position_check CHECK (position >= 0),
    item_id TEXT NOT NULL,
    item_name TEXT NOT NULL,
    CONSTRAINT order_lines_pkey PRIMARY KEY (order_id, position),
    CONSTRAINT order_lines_order_id_item_id_key UNIQUE (order_id, item_id)
);

CREATE TABLE order_tokens (
    order_id UUID NOT NULL CONSTRAINT order_tokens_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL,
    token_hash TEXT CONSTRAINT order_tokens_pkey PRIMARY KEY
);

CREATE INDEX order_tokens_order_id_created_at_idx ON order_tokens (order_id, created_at);

-- As duas partes de um pedido pago com dois cartões. Nada do cartão fica aqui, nem os últimos dígitos.
CREATE TABLE order_cards (
    order_id UUID NOT NULL CONSTRAINT order_cards_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    amount_cents BIGINT NOT NULL CONSTRAINT order_cards_amount_cents_check CHECK (amount_cents > 0),
    returned_at TIMESTAMPTZ,
    position SMALLINT NOT NULL CONSTRAINT order_cards_position_check CHECK (position IN (1, 2)),
    installments SMALLINT NOT NULL CONSTRAINT order_cards_installments_check CHECK (installments BETWEEN 1 AND 21),
    payment_id TEXT,
    installment_id TEXT,
    CONSTRAINT order_cards_pkey PRIMARY KEY (order_id, position)
);

-- Pix Automático ("Parcelar o presente"): a autorização recorrente de um pedido. O cronograma fica na tabela seguinte.
CREATE TABLE pix_automatic_plans (
    order_id UUID CONSTRAINT pix_automatic_plans_pkey PRIMARY KEY
        CONSTRAINT pix_automatic_plans_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    first_cents BIGINT NOT NULL CONSTRAINT pix_automatic_plans_first_cents_check CHECK (first_cents > 0),
    installment_cents BIGINT NOT NULL
        CONSTRAINT pix_automatic_plans_installment_cents_check CHECK (installment_cents > 0),
    start_date DATE NOT NULL,
    finish_date DATE NOT NULL,
    status TEXT NOT NULL CONSTRAINT pix_automatic_plans_status_check
        CHECK (status IN ('created', 'active', 'cancelled', 'refused', 'expired')),
    authorization_id TEXT,
    conciliation_id TEXT,
    customer_id TEXT,
    cancellation_reason TEXT,
    CONSTRAINT pix_automatic_plans_dates_check CHECK (start_date <= finish_date)
);

CREATE INDEX pix_automatic_plans_authorization_id_idx ON pix_automatic_plans (authorization_id)
    WHERE authorization_id IS NOT NULL;
CREATE INDEX pix_automatic_plans_conciliation_id_idx ON pix_automatic_plans (conciliation_id)
    WHERE conciliation_id IS NOT NULL;
CREATE INDEX pix_automatic_plans_customer_id_idx ON pix_automatic_plans (customer_id) WHERE customer_id IS NOT NULL;

-- Cada parcela de um pedido pago por Pix Automático. Fica depois da anonimização: são só registros financeiros.
CREATE TABLE pix_automatic_installments (
    order_id UUID NOT NULL CONSTRAINT pix_automatic_installments_order_id_fkey
        REFERENCES pix_automatic_plans (order_id) ON DELETE CASCADE,
    amount_cents BIGINT NOT NULL CONSTRAINT pix_automatic_installments_amount_cents_check CHECK (amount_cents > 0),
    paid_at TIMESTAMPTZ,
    returned_at TIMESTAMPTZ,
    next_attempt_at TIMESTAMPTZ,
    -- Quando o casal soube que o prazo chegou sem que o site conseguisse criar a cobrança.
    stuck_alert_at TIMESTAMPTZ,
    due_date DATE NOT NULL,
    -- Tentativas sem resultado: criar a cobrança ou saber o desfecho dela.
    attempts INTEGER NOT NULL DEFAULT 0 CONSTRAINT pix_automatic_installments_attempts_check CHECK (attempts >= 0),
    number SMALLINT NOT NULL CONSTRAINT pix_automatic_installments_number_check CHECK (number BETWEEN 1 AND 12),
    status TEXT NOT NULL CONSTRAINT pix_automatic_installments_status_check
        CHECK (status IN ('scheduled', 'created', 'paid', 'refused', 'cancelled', 'refunded')),
    payment_id TEXT,
    instruction_id TEXT,
    CONSTRAINT pix_automatic_installments_pkey PRIMARY KEY (order_id, number)
);

CREATE INDEX pix_automatic_installments_payment_id_idx ON pix_automatic_installments (payment_id)
    WHERE payment_id IS NOT NULL;
-- As que ainda precisam de alguma ação: criar a cobrança ou descobrir o desfecho.
CREATE INDEX pix_automatic_installments_open_due_date_idx ON pix_automatic_installments (due_date)
    WHERE status IN ('scheduled', 'created');

CREATE TABLE webhook_events (
    received_at TIMESTAMPTZ NOT NULL,
    event_id TEXT CONSTRAINT webhook_events_pkey PRIMARY KEY,
    type TEXT NOT NULL,
    payment_id TEXT
);

CREATE TABLE mural_entries (
    id UUID CONSTRAINT mural_entries_pkey PRIMARY KEY,
    order_id UUID NOT NULL CONSTRAINT mural_entries_order_id_key UNIQUE
        CONSTRAINT mural_entries_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    published_at TIMESTAMPTZ NOT NULL,
    hidden BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE email_outbox (
    id UUID CONSTRAINT email_outbox_pkey PRIMARY KEY,
    order_id UUID NOT NULL CONSTRAINT email_outbox_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    next_attempt_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    sent_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0 CONSTRAINT email_outbox_attempts_check CHECK (attempts >= 0),
    kind TEXT NOT NULL CONSTRAINT email_outbox_kind_check CHECK (
        kind IN (
            'couple_alert', 'guest_receipt', 'boleto_issued', 'payment_undone', 'pix_auto_stopped', 'pix_auto_alert',
            'refund_alert', 'refund_received', 'refund_failed', 'refund_done'
        )
    ),
    status TEXT NOT NULL DEFAULT 'pending' CONSTRAINT email_outbox_status_check
        CHECK (status IN ('pending', 'sent', 'failed')),
    CONSTRAINT email_outbox_order_id_kind_key UNIQUE (order_id, kind)
);

CREATE INDEX email_outbox_due_idx ON email_outbox (next_attempt_at) WHERE status = 'pending';
-- O teto diário de e-mails de boleto conta os das últimas 24 horas.
CREATE INDEX email_outbox_boleto_created_at_idx ON email_outbox (created_at) WHERE kind = 'boleto_issued';

-- Pedidos de devolução feitos pelo convidado, um por compra. Concluído é o pedido que virou `refunded`: não há estado
-- para isso aqui, então os dois nunca se contradizem. O motivo e o comentário somem com os dados pessoais.
CREATE TABLE refund_requests (
    order_id UUID CONSTRAINT refund_requests_pkey PRIMARY KEY
        CONSTRAINT refund_requests_order_id_fkey REFERENCES orders (id) ON DELETE CASCADE,
    requested_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    next_attempt_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0 CONSTRAINT refund_requests_attempts_check CHECK (attempts >= 0),
    state TEXT NOT NULL CONSTRAINT refund_requests_state_check
        CHECK (state IN ('awaiting_couple', 'queued', 'requested', 'closed')),
    reason TEXT CONSTRAINT refund_requests_reason_check CHECK (
        reason IN ('duplicate', 'wrong_amount', 'site_failure', 'unrecognized', 'changed_mind', 'other')
    ),
    comment TEXT,
    CONSTRAINT refund_requests_closed_check CHECK ((state = 'closed') = (closed_at IS NOT NULL)),
    CONSTRAINT refund_requests_queue_check CHECK (
        (state IN ('queued', 'requested')) = (next_attempt_at IS NOT NULL)
    )
);

CREATE INDEX refund_requests_due_idx ON refund_requests (next_attempt_at) WHERE next_attempt_at IS NOT NULL;

-- O ANALYZE do autovacuum copia amostras das colunas para pg_statistic, fora do alcance da anonimização.
ALTER TABLE orders
    ALTER COLUMN nickname SET STATISTICS 0,
    ALTER COLUMN message SET STATISTICS 0,
    ALTER COLUMN payer_name SET STATISTICS 0,
    ALTER COLUMN payer_email SET STATISTICS 0,
    ALTER COLUMN pix_qr_code SET STATISTICS 0,
    ALTER COLUMN pix_copy_paste SET STATISTICS 0,
    ALTER COLUMN boleto_line SET STATISTICS 0,
    ALTER COLUMN boleto_barcode SET STATISTICS 0,
    ALTER COLUMN fingerprint SET STATISTICS 0;
ALTER TABLE order_tokens ALTER COLUMN token_hash SET STATISTICS 0;
ALTER TABLE pix_automatic_plans ALTER COLUMN customer_id SET STATISTICS 0;
ALTER TABLE refund_requests ALTER COLUMN comment SET STATISTICS 0;

-- Mesmo com poucos pedidos, as versões antigas de uma linha anonimizada entram logo na fila do autovacuum.
ALTER TABLE orders SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE order_tokens SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE pix_automatic_plans SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
ALTER TABLE refund_requests SET (autovacuum_vacuum_threshold = 0, autovacuum_vacuum_scale_factor = 0);
