-- Quadro dos Apoiadores (/quadro): de onde veio cada pedido e o nome que vai para o quadro físico da casa.
-- Sem índice por origem: nenhuma consulta filtra por ela.
ALTER TABLE orders
    ADD COLUMN origin TEXT NOT NULL DEFAULT 'shop' CONSTRAINT orders_origin_check CHECK (origin IN ('shop', 'quadro')),
    ADD COLUMN frame_name TEXT;

ALTER TABLE orders
    -- Sem recado, um pedido do quadro nunca chega ao mural.
    ADD CONSTRAINT orders_quadro_check CHECK (origin = 'shop' OR immortal_tier = 'none'),
    ADD CONSTRAINT orders_frame_name_check CHECK (
        frame_name IS NULL OR (origin = 'quadro' AND char_length(frame_name) BETWEEN 1 AND 60)
    ),
    DROP CONSTRAINT orders_anonymized_check;

ALTER TABLE orders
    ADD CONSTRAINT orders_anonymized_check CHECK (
        anonymized_at IS NULL
        OR (
            nickname IS NULL AND message IS NULL AND frame_name IS NULL AND pix_qr_code IS NULL
            AND boleto_line IS NULL AND fingerprint = ''
        )
    );

-- Dado pessoal: sem estatística, o ANALYZE não copia o nome para o catálogo do banco, onde ele sobreviveria ao expurgo.
ALTER TABLE orders ALTER COLUMN frame_name SET STATISTICS 0;

-- Todos os apoiadores com pagamento confirmado, da lojinha e do quadro, para o casal montar o quadro depois da festa.
-- É lida à mão, direto no banco: nada no site a consulta. Quem teve os dados apagados continua na lista, sem nome.
-- A view prende as colunas que usa: quem um dia mudar o tipo de uma delas precisa apagar a view antes e recriá-la depois.
CREATE VIEW v_quadro_apoiadores AS
SELECT
    id AS order_id,
    origin,
    payer_name,
    nickname AS mural_name,
    frame_name,
    coalesce(nullif(trim(frame_name), ''), nullif(trim(nickname), ''), payer_name) AS nome_sugerido,
    gifts_cents + immortal_cents AS amount_cents,
    paid_at,
    created_at
FROM orders
WHERE status = 'paid'
ORDER BY coalesce(paid_at, created_at), id;
