-- Pedidos de devolução feitos pelo convidado, um por compra. Concluído é o pedido que virou `refunded`: não há estado
-- para isso aqui, então os dois nunca se contradizem. O motivo e o comentário somem com os dados pessoais.
CREATE TABLE refund_requests (
    order_id TEXT PRIMARY KEY REFERENCES orders (id) ON DELETE CASCADE,
    state TEXT NOT NULL CHECK (state IN ('awaiting_couple', 'queued', 'requested', 'closed')),
    reason TEXT CHECK (
        reason IN ('duplicate', 'wrong_amount', 'site_failure', 'unrecognized', 'changed_mind', 'other')
    ),
    comment TEXT,
    requested_at TEXT NOT NULL,
    closed_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at TEXT,
    CHECK ((state = 'closed') = (closed_at IS NOT NULL)),
    CHECK ((state IN ('queued', 'requested')) = (next_attempt_at IS NOT NULL))
) STRICT, WITHOUT ROWID;

CREATE INDEX refund_requests_due ON refund_requests (next_attempt_at) WHERE next_attempt_at IS NOT NULL;

-- A fila ganha quatro tipos de e-mail. O SQLite não muda um CHECK, então a tabela é refeita.
CREATE TABLE email_outbox_new (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (
        kind IN ('couple_alert', 'guest_receipt', 'refund_alert', 'refund_received', 'refund_failed', 'refund_done')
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
