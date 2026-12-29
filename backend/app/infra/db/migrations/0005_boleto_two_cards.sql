-- Boleto e pagamento com dois cartões. O SQLite não muda um CHECK, então a tabela é refeita, como na 0003.
CREATE TABLE orders_new (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'declined', 'expired', 'refunded')),
    charge_state TEXT NOT NULL CHECK (charge_state IN ('in_flight', 'created', 'ambiguous', 'not_charged')),
    nickname TEXT,
    message TEXT,
    immortal_tier TEXT NOT NULL CHECK (immortal_tier IN ('none', 'common', 'gold', 'legendary')),
    gifts_cents INTEGER NOT NULL CHECK (gifts_cents > 0),
    immortal_cents INTEGER NOT NULL CHECK (immortal_cents >= 0),
    method TEXT NOT NULL CHECK (method IN ('pix', 'credit_card', 'boleto', 'two_cards')),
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
    CHECK (immortal_tier <> 'none' OR (message IS NULL AND nickname IS NULL)),
    CHECK (immortal_tier = 'none' OR message IS NOT NULL OR anonymized_at IS NOT NULL),
    CHECK ((privacy_version IS NULL) = (privacy_accepted_at IS NULL)),
    CHECK ((payer_name IS NULL) = (anonymized_at IS NOT NULL) AND (payer_email IS NULL) = (anonymized_at IS NOT NULL)),
    CHECK (
        anonymized_at IS NULL
        OR (nickname IS NULL AND message IS NULL AND pix_qr_code IS NULL AND boleto_line IS NULL AND fingerprint = '')
    ),
    -- Com dois cartões, o parcelamento de cada um fica em order_cards.
    CHECK (method = 'credit_card' OR installments = 1),
    CHECK ((pix_qr_code IS NULL) = (pix_copy_paste IS NULL) AND (pix_qr_code IS NULL) = (pix_expires_at IS NULL)),
    CHECK ((boleto_line IS NULL) = (boleto_barcode IS NULL) AND (boleto_line IS NULL) = (boleto_due_date IS NULL))
) STRICT;

INSERT INTO orders_new (
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, gateway_installment_id, pix_qr_code, pix_copy_paste, pix_expires_at,
    idempotency_key, fingerprint, created_at, paid_at, charge_attempted_at, privacy_version, privacy_accepted_at,
    anonymized_at
)
SELECT
    id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, method, installments,
    payer_name, payer_email, gateway_payment_id, gateway_installment_id, pix_qr_code, pix_copy_paste, pix_expires_at,
    idempotency_key, fingerprint, created_at, paid_at, charge_attempted_at, privacy_version, privacy_accepted_at,
    anonymized_at
FROM orders;

DROP TABLE orders;
ALTER TABLE orders_new RENAME TO orders;

CREATE INDEX orders_gateway_payment ON orders (gateway_payment_id) WHERE gateway_payment_id IS NOT NULL;
CREATE INDEX orders_gateway_installment ON orders (gateway_installment_id) WHERE gateway_installment_id IS NOT NULL;
CREATE INDEX orders_status ON orders (status);

-- As duas partes de um pedido pago com dois cartões. Nada do cartão fica aqui, nem os últimos dígitos.
CREATE TABLE order_cards (
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position IN (1, 2)),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    installments INTEGER NOT NULL CHECK (installments BETWEEN 1 AND 21),
    payment_id TEXT,
    installment_id TEXT,
    returned_at TEXT,
    PRIMARY KEY (order_id, position)
) STRICT, WITHOUT ROWID;

-- A fila ganha o e-mail que leva o boleto ao convidado e o que avisa que a cobrança dos dois cartões foi desfeita.
CREATE TABLE email_outbox_new (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (
        kind IN (
            'couple_alert', 'guest_receipt', 'boleto_issued', 'payment_undone',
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
