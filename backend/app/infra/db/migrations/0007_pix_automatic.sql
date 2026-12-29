-- Pix Automático ("Parcelar o presente"): autorização recorrente e parcelas mensais.
CREATE TABLE orders_new (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'declined', 'expired', 'refunded')),
    charge_state TEXT NOT NULL CHECK (charge_state IN ('in_flight', 'created', 'ambiguous', 'not_charged')),
    nickname TEXT,
    message TEXT,
    immortal_tier TEXT NOT NULL CHECK (immortal_tier IN ('none', 'common', 'gold', 'legendary')),
    gifts_cents INTEGER NOT NULL CHECK (gifts_cents > 0),
    immortal_cents INTEGER NOT NULL CHECK (immortal_cents >= 0),
    method TEXT NOT NULL CHECK (method IN ('pix', 'credit_card', 'boleto', 'two_cards', 'pix_automatic')),
    installments INTEGER NOT NULL CHECK (installments BETWEEN 1 AND 21),
    payer_name TEXT,
    payer_email TEXT,
    gateway_payment_id TEXT,
    gateway_installment_id TEXT,
    pix_qr_code TEXT,
    pix_copy_paste TEXT,
    pix_expires_at TEXT,
    boleto_line TEXT,
    boleto_barcode TEXT,
    boleto_due_date TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    paid_at TEXT,
    charge_attempted_at TEXT,
    privacy_version TEXT,
    privacy_accepted_at TEXT,
    anonymized_at TEXT,
    undoing_at TEXT,
    pix_auto_auth_id TEXT,
    pix_auto_status TEXT CHECK (
        pix_auto_status IS NULL OR pix_auto_status IN ('created', 'active', 'cancelled', 'refused', 'expired')
    ),
    pix_auto_conciliation_id TEXT,
    pix_auto_customer_id TEXT,
    pix_auto_cancellation_reason TEXT,
    pix_auto_start_date TEXT,
    pix_auto_finish_date TEXT,
    pix_auto_first_cents INTEGER CHECK (pix_auto_first_cents IS NULL OR pix_auto_first_cents > 0),
    pix_auto_installment_cents INTEGER CHECK (pix_auto_installment_cents IS NULL OR pix_auto_installment_cents > 0),
    CHECK (immortal_tier <> 'none' OR (message IS NULL AND nickname IS NULL)),
    CHECK (immortal_tier = 'none' OR message IS NOT NULL OR anonymized_at IS NOT NULL),
    CHECK ((privacy_version IS NULL) = (privacy_accepted_at IS NULL)),
    CHECK ((payer_name IS NULL) = (anonymized_at IS NOT NULL) AND (payer_email IS NULL) = (anonymized_at IS NOT NULL)),
    CHECK (
        anonymized_at IS NULL
        OR (nickname IS NULL AND message IS NULL AND pix_qr_code IS NULL AND boleto_line IS NULL AND fingerprint = '')
    ),
    -- Com dois cartões, o parcelamento de cada um fica em order_cards.
    CHECK (method IN ('credit_card', 'pix_automatic') OR installments = 1),
    CHECK (method <> 'pix_automatic' OR installments BETWEEN 2 AND 12),
    CHECK ((pix_qr_code IS NULL) = (pix_copy_paste IS NULL) AND (pix_qr_code IS NULL) = (pix_expires_at IS NULL)),
    CHECK ((boleto_line IS NULL) = (boleto_barcode IS NULL) AND (boleto_line IS NULL) = (boleto_due_date IS NULL)),
    CHECK (
        (method = 'pix_automatic') = (pix_auto_status IS NOT NULL)
        AND (pix_auto_status IS NULL) = (pix_auto_start_date IS NULL)
        AND (pix_auto_status IS NULL) = (pix_auto_finish_date IS NULL)
        AND (pix_auto_status IS NULL) = (pix_auto_first_cents IS NULL)
        AND (pix_auto_status IS NULL) = (pix_auto_installment_cents IS NULL)
    )
) STRICT;

INSERT INTO orders_new (
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, gateway_installment_id, pix_qr_code, pix_copy_paste, pix_expires_at,
    boleto_line, boleto_barcode, boleto_due_date, idempotency_key, fingerprint, created_at, paid_at,
    charge_attempted_at, privacy_version, privacy_accepted_at, anonymized_at, undoing_at
)
SELECT
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, gateway_installment_id, pix_qr_code, pix_copy_paste, pix_expires_at,
    boleto_line, boleto_barcode, boleto_due_date, idempotency_key, fingerprint, created_at, paid_at,
    charge_attempted_at, privacy_version, privacy_accepted_at, anonymized_at, undoing_at
FROM orders;

DROP TABLE orders;
ALTER TABLE orders_new RENAME TO orders;

CREATE INDEX orders_gateway_payment ON orders (gateway_payment_id) WHERE gateway_payment_id IS NOT NULL;
CREATE INDEX orders_gateway_installment ON orders (gateway_installment_id) WHERE gateway_installment_id IS NOT NULL;
CREATE INDEX orders_status ON orders (status);
CREATE INDEX orders_pix_auto_auth ON orders (pix_auto_auth_id) WHERE pix_auto_auth_id IS NOT NULL;
CREATE INDEX orders_pix_auto_conciliation ON orders (pix_auto_conciliation_id) WHERE pix_auto_conciliation_id IS NOT NULL;
CREATE INDEX orders_pix_auto_customer ON orders (pix_auto_customer_id) WHERE pix_auto_customer_id IS NOT NULL;

-- Cada parcela de um pedido pago por Pix Automático. Fica após a anonimização (só registros financeiros).
CREATE TABLE order_installments (
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    number INTEGER NOT NULL CHECK (number BETWEEN 1 AND 12),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    due_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('scheduled', 'created', 'paid', 'refused', 'cancelled', 'refunded')),
    payment_id TEXT,
    instruction_id TEXT,
    paid_at TEXT,
    returned_at TEXT,
    -- Tentativas sem resultado (criar a cobrança ou saber o desfecho dela), e quando tentar de novo.
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at TEXT,
    -- Quando o casal soube que o prazo chegou sem que o site conseguisse criar a cobrança.
    stuck_alert_at TEXT,
    PRIMARY KEY (order_id, number)
) STRICT, WITHOUT ROWID;

CREATE INDEX order_installments_payment ON order_installments (payment_id) WHERE payment_id IS NOT NULL;
CREATE INDEX order_installments_due ON order_installments (due_date) WHERE status = 'scheduled';

-- A fila ganha os avisos de interrupção e alerta do Pix Automático.
CREATE TABLE email_outbox_new (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (
        kind IN (
            'couple_alert', 'guest_receipt', 'boleto_issued', 'payment_undone',
            'pix_auto_stopped', 'pix_auto_alert',
            'refund_alert', 'refund_received', 'refund_failed', 'refund_done'
        )
    ),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    sent_at TEXT,
    UNIQUE (order_id, kind)
) STRICT, WITHOUT ROWID;

INSERT INTO email_outbox_new (id, order_id, kind, status, attempts, next_attempt_at, created_at, sent_at)
SELECT id, order_id, kind, status, attempts, next_attempt_at, created_at, sent_at FROM email_outbox;

DROP TABLE email_outbox;
ALTER TABLE email_outbox_new RENAME TO email_outbox;

CREATE INDEX email_outbox_due ON email_outbox (next_attempt_at) WHERE status = 'pending';
