# Banco de dados

Para quem mexe no código. Para desenvolver e testar, o banco é o serviço `postgres` do Compose, um PostgreSQL 19. Em
produção é o serviço gerenciado da Azure, na versão 18 até a 19 chegar a São Paulo
([`DEPLOY.md`](DEPLOY.md#banco-de-dados)). Não há ORM: o SQL fica em `backend/app/infra/db`, com o psycopg 3, e o resto
do código só conhece os contratos de `backend/app/domain/ports.py`.

## O esquema

| Tabela | O que guarda |
| --- | --- |
| `orders` | O pedido: por onde entrou (`origin`: `shop` ou `quadro`), situação, valores, forma de pagamento, quem paga, recado, nome para o quadro (`frame_name`) e código da cobrança |
| `order_lines` | Os presentes, com o nome e o preço do dia da compra |
| `order_cards` | As duas partes de um pagamento com dois cartões. Nada do cartão, nem os últimos dígitos |
| `order_tokens` | O hash da credencial que o cookie do convidado leva |
| `pix_automatic_plans` | A autorização do Pix Automático de um pedido. Todo pedido `pix_automatic` tem uma linha aqui: quem garante é `_insert_order`, na mesma transação, e não uma restrição do banco |
| `pix_automatic_installments` | As parcelas dessa autorização |
| `mural_entries` | Quais recados estão no mural e quais foram ocultados. O texto fica em `orders` |
| `refund_requests` | O pedido de devolução, um por compra |
| `email_outbox` | A fila de e-mails. O texto só é montado na hora do envio |
| `webhook_events` | Os avisos do Asaas já recebidos, para nenhum valer duas vezes |
| `admin_otp_codes` | Hashes (HMAC-SHA256) dos códigos temporários de 6 dígitos do login no painel |
| `admin_sessions` | Sessões do painel (hashes de token, papel `couple` ou `planner`, validade de 24h) |
| `buyers` | Base de compradores (nome, e-mail normalizado, WhatsApp e vínculo opcional `linked_family_id`) |
| `event_settings` | Singleton (`id = 1`) com meta de vagas do buffet, pesos por faixa etária e rótulos |
| `rsvp_rounds` | Rodadas de confirmação de presença (uma única ativa por vez) |
| `guest_families` | Famílias convidadas, lista de espera e arquivadas, prioridade, cota de vagas, `invite_code` e `qr_token` |
| `guest_members` | Convidados e acompanhantes de cada família, status RSVP, rodada confirmada e restrição alimentar |
| `schema_migrations` | As migrações aplicadas |

A view `v_quadro_apoiadores` lista os presentes pagos, da lojinha e do `/quadro`, com os nomes e o valor. O site não a usa:
é dela que o casal tira os nomes do quadro da casa ([`DEPLOY.md`](DEPLOY.md#os-nomes-do-quadro)). Uma view prende as
colunas que usa: a migração que mudar o tipo de uma delas precisa apagá-la antes e recriá-la depois.

As tabelas de um pedido apontam para `orders` com `ON DELETE CASCADE`: apagar o pedido leva todas junto.

- **Dinheiro** fica em centavos (`BIGINT`) e **instantes** em `TIMESTAMPTZ`. No domínio viram `Decimal` e `datetime` em
  UTC.
- **Ids** são UUIDv7 criados pelo site. A ordem deles é a do tempo, e é por ela que as listas paginam.
- **Regras** que o banco consegue conferir são `CHECK` com nome: quando ele recusa uma gravação, é o nome que vai ao
  log.

## Gravações ao mesmo tempo

Um aviso do Asaas, uma ronda em segundo plano e o painel podem mexer no mesmo pedido no mesmo instante. `Database` tem
dois caminhos:

- `connection()` só lê, em `REPEATABLE READ`. Consultas seguidas veem o mesmo instante, então um pedido nunca sai com as
  parcelas de outra hora.
- `transaction()` grava, em `READ COMMITTED`: ou vale tudo, ou nada. Várias correm juntas, e o que outra confirmar no
  meio aparece na consulta seguinte.

Por isso, em `transaction()`, **trave o pedido antes de decidir**:

- leu o pedido para decidir algo: termine a condição com `FOR UPDATE` ou, se houver `JOIN`, `FOR UPDATE OF orders`;
- vai gravar só em uma tabela filha: chame `lock_order` antes;
- um `UPDATE` com a condição no próprio `WHERE`, como `id = ... AND status = 'pending'`, dispensa a trava, porque o
  PostgreSQL confere a linha de novo depois de esperar. Só vale para colunas da mesma linha, não para uma subconsulta em
  outra tabela. O `rowcount` diz se a linha mudou.

Nunca chame o Asaas nem o Resend dentro de `transaction()`: o pedido ficaria travado até a resposta. Quem espera uma
trava por mais de 5 segundos desiste com erro, para um defeito não parar o site inteiro.

### Por que `StorageError` não traz a mensagem do PostgreSQL

Quando o banco recusa uma gravação, a mensagem dele repete a linha inteira, e nome, e-mail e recado iriam parar no log:

```text
Failing row contains (..., Maria da Silva, maria@example.com, ...)
```

`storage_error` só deixa passar a classe do erro, o código, a tabela e a restrição. O log fica com
`CheckViolation 23514 orders orders_payer_check`, por exemplo. A falha de conexão é a exceção: a mensagem dela não tem
dado de convidado e diz se foi a senha, o endereço ou a rede.

Ao capturar `psycopg.Error`, use sempre `raise storage_error(exc) from None`. Com `from exc`, a mensagem original iria
junto para o log.

## Escrever uma migração

Ao subir, antes de qualquer consulta, o site aplica as migrações que faltam, cada arquivo em uma transação própria.

1. Crie `backend/app/infra/db/migrations/0002_o_que_muda.sql`, com o próximo número. O nome só leva minúsculas, números
   e `_`. Não escreva `BEGIN` nem `COMMIT`: a transação é do migrator, e um `COMMIT` no meio acaba com o tudo ou nada
   sem nenhum erro.
2. **Nunca edite uma migração já aplicada.** O migrator só olha o número: a mudança não chegaria ao banco, e nada
   avisaria.
3. Deixe a versão anterior do site funcionar com o esquema novo. Coluna nova aceita nulo ou tem valor padrão; coluna que
   sai só é apagada uma versão depois de o código parar de usá-la. Assim dá para voltar atrás sem restaurar um backup.
4. Só use o que existe no PostgreSQL 18, o da produção. A suíte roda no 19 e não acusaria a diferença.
5. Rode a suíte. Cada teste usa uma cópia de um banco com todas as migrações.

A migração espera até 5 segundos por uma tabela em uso. Passou disso, ela desiste, o site não sobe e o Docker tenta de
novo. Esperar mais poria na fila, atrás dela, todas as outras consultas à tabela.

**Tabela que já tem pedidos.** Coluna, restrição e índice seguem a skill `postgres-migrations`, que se instala no agente
de IA, fora deste repositório. As armadilhas mais comuns: mudar o tipo de uma coluna quase sempre reescreve a tabela
inteira, e uma coluna nova usada em filtro precisa de um `ANALYZE` depois.

**`CREATE INDEX CONCURRENTLY` não cabe na transação do migrator** e falha com `ActiveSqlTransaction 25001`. O índice
comum basta: com 50 mil pedidos ele levou 10 ms, e o site já está parado para trocar de versão. Se um dia pesar, ensine
o migrator a rodar esse arquivo fora de transação. Não crie o índice à mão em produção: o banco deixaria de ser o que os
testes aprovaram.

**Coluna com dado pessoal** pede mais no mesmo PR: apagá-la em `backend/app/infra/db/admin.py` e em
`scripts/lgpd_purge.py`, incluí-la na restrição `orders_anonymized_check`, tirá-la das estatísticas
(`SET STATISTICS 0`) e registrá-la em
[`LGPD_COMPLIANCE.md`](LGPD_COMPLIANCE.md) e em `/privacidade`.

## Conferir um plano

Abra o banco local:

```bash
docker compose exec postgres psql --username=nossafase nossafase
```

Com poucas linhas, o plano não diz nada: ler a tabela toda sai mais barato que usar o índice. Encha a tabela antes e
desfaça no fim:

```sql
BEGIN;
INSERT INTO orders (id, idempotency_key, gifts_cents, immortal_cents, created_at, installments, status, charge_state,
    method, immortal_tier, payer_name, payer_email, fingerprint)
SELECT uuidv7(), gen_random_uuid(), 10000, 0, now() - n * interval '5 minutes', 1,
    CASE WHEN n % 100 = 0 THEN 'pending' ELSE 'paid' END, 'created', 'pix', 'none', 'Pessoa ' || n,
    n || '@example.com', 'teste'
FROM generate_series(1, 50000) AS n;
ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS) SELECT id FROM orders WHERE status = 'pending' ORDER BY created_at LIMIT 50;
ROLLBACK;
```

Compare as páginas lidas (`Buffers`, `hit` mais `read`), que variam menos que o tempo entre uma máquina e outra. Esta
consulta lê até umas 100 com o índice e mais de 900 sem ele. Muitas linhas em `Rows Removed by Filter` querem dizer que
falta um índice.

`EXPLAIN (ANALYZE)` executa o comando de verdade. Teste gravações assim só no banco local, entre `BEGIN` e `ROLLBACK`.
Em produção, use o `EXPLAIN` sem `ANALYZE`.

## Agentes de IA: o servidor MCP

Com o [`@microsoft/postgres-mcp`](https://github.com/microsoft/postgres-mcp), um agente consulta o banco. A regra:

- **desenvolvimento (`dev-local`)**: escrita liberada, inclusive para experimentar o esquema. O que for ficar vira uma
  migração;
- **produção (`prod-ro`)**: só diagnóstico. Nenhum agente roda DDL nem altera dados lá. Toda mudança de esquema é um
  `.sql` no Git, revisado no PR e aplicado quando o site sobe.

```bash
# O banco do Compose. A senha é "nossafase"
npx -y @microsoft/postgres-mcp connection add dev-local "postgresql://nossafase@localhost:5432/nossafase"
npx -y @microsoft/postgres-mcp connection set-password dev-local

# O banco da Azure, com o papel criado abaixo e o túnel aberto
npx -y @microsoft/postgres-mcp connection add prod-ro \
  "postgresql://ai_readonly@localhost:15432/nossafase?sslmode=require" --access-mode ro
npx -y @microsoft/postgres-mcp connection set-password prod-ro

# Liga o servidor no Claude Code. Em outro cliente, use o comando que vem depois do "--"
claude mcp add postgres -- npx -y @microsoft/postgres-mcp run --no-telemetry
```

O firewall do banco da Azure só aceita a máquina do site. Por isso o `prod-ro` passa pelo túnel `ssh` do
[`DEPLOY.md`](DEPLOY.md#abrir-o-banco), que precisa ficar aberto enquanto o agente consulta. Se um dia o firewall
aceitar o seu IP, troque `localhost:15432` por `SEU-SERVIDOR.postgres.database.azure.com:5432`.

As senhas ficam no chaveiro do sistema, nunca em arquivo. Sem `--access-mode ro`, o perfil aceita escrita. O pacote
ainda é uma prévia da Microsoft (0.3.1, de novembro de 2026): se um comando mudar, vale a página dele.

### Produção: só leitura e sem as colunas pessoais

`orders` tem nome, e-mail e recado dos convidados. O que um agente lê vai para a empresa que o opera, em geral fora do
Brasil, e a Política de Privacidade não prevê isso. Por isso o papel `ai_readonly` só recebe as colunas sem dado
pessoal, sem credencial e sem código que leve ao pagador no Asaas. Nunca troque a lista por um `GRANT SELECT` na tabela
inteira.

Crie-o depois de apagar os pedidos de teste ([`DEPLOY.md`, seção 7](DEPLOY.md#7-virar-para-produção)), porque isso leva
junto as permissões. Na máquina do site, abra o `psql` do administrador com o `docker run` do
[`DEPLOY.md`](DEPLOY.md#banco-de-dados), trocando `dbname=postgres` por `dbname=nossafase`, e cole tudo. A última linha
pede a senha do papel, que assim não vai para nenhum histórico:

```sql
CREATE ROLE ai_readonly LOGIN CONNECTION LIMIT 5;
ALTER ROLE ai_readonly SET default_transaction_read_only = on;
ALTER ROLE ai_readonly SET statement_timeout = '15s';
ALTER ROLE ai_readonly SET idle_in_transaction_session_timeout = '30s';
GRANT CONNECT ON DATABASE nossafase TO ai_readonly;
GRANT USAGE ON SCHEMA public TO ai_readonly;
GRANT SELECT ON order_lines, mural_entries, email_outbox, schema_migrations TO ai_readonly;
GRANT SELECT (id, origin, status, charge_state, method, installments, immortal_tier, gifts_cents, immortal_cents,
    created_at, charge_attempted_at, paid_at, undoing_at, pix_expires_at, boleto_due_date, privacy_version,
    privacy_accepted_at, anonymized_at) ON orders TO ai_readonly;
GRANT SELECT (order_id, position, amount_cents, installments, returned_at) ON order_cards TO ai_readonly;
GRANT SELECT (order_id, status, first_cents, installment_cents, start_date, finish_date, cancellation_reason)
    ON pix_automatic_plans TO ai_readonly;
GRANT SELECT (order_id, number, status, amount_cents, due_date, paid_at, returned_at, attempts, next_attempt_at,
    stuck_alert_at) ON pix_automatic_installments TO ai_readonly;
GRANT SELECT (order_id, state, requested_at, closed_at, next_attempt_at, attempts) ON refund_requests TO ai_readonly;
GRANT SELECT (type, received_at) ON webhook_events TO ai_readonly;
GRANT SELECT (id, has_paid_order, orders_count, last_order_status, last_order_at, created_at, updated_at)
    ON buyers TO ai_readonly;
GRANT SELECT ON event_settings, rsvp_rounds TO ai_readonly;
GRANT SELECT (id, list_status, priority, group_name, max_slots, promoted_at, created_at, updated_at)
    ON guest_families TO ai_readonly;
GRANT SELECT (id, family_id, age_bracket, is_head, added_by, rsvp_status, last_confirmed_round_id,
    last_responded_at, whatsapp_opt_out, created_at, updated_at)
    ON guest_members TO ai_readonly;
GRANT SELECT (id, family_id, member_id, round_id, template_name, trigger_type, status, created_at, updated_at)
    ON whatsapp_messages TO ai_readonly;
GRANT SELECT (id, created_at, expires_at, revoked_at)
    ON checkin_pins TO ai_readonly;
GRANT SELECT (event_id, family_id, member_id, action, device_id, occurred_at, synced_at)
    ON checkin_events TO ai_readonly;
\password ai_readonly
```

- Para conferir: com esse papel, `SELECT payer_name FROM orders` precisa responder `permission denied for table orders`.
- Colar o bloco de novo é seguro e refaz as permissões. Só a primeira linha reclama, porque o papel já existe.
- Quem barra a escrita é a falta de permissão. O modo somente leitura só evita enganos: a própria sessão pode
  desligá-lo.
- `SELECT *` em `orders` e o `EXPLAIN` das consultas do site são recusados, porque passam por colunas fora da lista. O
  agente precisa citar as colunas.
- A lista é por coluna, e não por uma visão, porque uma visão criada à mão impediria uma migração de mudar a coluna que
  ela usa. Coluna e tabela novas já nascem fora do alcance.
- Nunca libere `frame_name` nem a view `v_quadro_apoiadores`: ela traz nome e valor e passa por cima da lista de colunas.
- Um diagnóstico precisa de outra coluna? Libere-a e retire depois, com `GRANT SELECT (coluna) ON orders TO ai_readonly`
  e `REVOKE SELECT (coluna) ON orders FROM ai_readonly`.
- O que sobra não é anônimo. A hora do pagamento é a mesma do recado no mural público: quem cruzar as duas liga o
  apelido ao valor.
