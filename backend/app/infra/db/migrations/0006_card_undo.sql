-- A decisão de desfazer a cobrança de dois cartões. Gravada antes da primeira devolução, impede que uma nova tentativa
-- volte a cobrar.
ALTER TABLE orders ADD COLUMN undoing_at TEXT;
