# Dados pessoais, cartão e imposto: como o site cumpre a lei

Para quem responde pelo site de presentes de John & Laila (festa em 29/05/2027). Diz o que o site faz com dados
pessoais, por quê, e o que vocês precisam fazer com as próprias mãos.

> **Isto não substitui advogado nem contador.** É um guia técnico, com as normas consultadas em dezembro de 2026.
> Leis, limites e contratos mudam. Os pontos marcados com **confirmar** pedem um profissional antes de o site receber
> dinheiro.

| Referência | Valor |
| --- | --- |
| Versão da Política e dos Termos | `2027-01-01` |
| Dados pessoais no site | até **25/11/2027**, 180 dias depois da festa. Só o código do cliente no Asaas pode passar disso, enquanto houver parcela do Pix Automático por criar (seção 4) |
| Pedido que não foi pago | apagado em 30 dias; o código Pix e a linha do boleto, assim que o pedido é pago, recusado ou vence. O contato na base de compradores não sai junto: fica até 25/11/2027 ou a exclusão (seção 4) |
| Backups | 30 dias, na Azure. Ela pode levar até 3 dias a mais para apagar os arquivos, já sem dar para restaurar deles |
| Quem responde (controlador) | John Anderson Ferreira Pereira, por e-mail e WhatsApp. O padrão fica no `define` de `frontend/angular.json`; `LEGAL_CONTROLLER_NAME`, `LEGAL_CONTACT_EMAIL`, `LEGAL_CONTACT_PHONE` e `LEGAL_CONTROLLER_DOCUMENT` no `.env` têm prioridade |

Mudou o que o site coleta, para quem envia ou por quanto tempo guarda? No mesmo PR, mude `/privacidade`, este
documento e a versão (`frontend/src/app/core/legal/legal.ts` e `backend/app/domain/models.py`).

## 1. Normas que valem aqui

- **LGPD** (Lei 13.709/2018). A lei não alcança o uso feito por pessoa física para fins só particulares e não econômicos
  (art. 4º, I). Como o site recebe dinheiro e usa serviços de terceiros, tratamos a LGPD como aplicável.
- **Agente de pequeno porte** (Resolução CD/ANPD 2/2022). Pessoa física e MEI entram (art. 2º). O regime dá registro
  simplificado (art. 9º), dispensa o encarregado se houver um canal de atendimento (art. 11) e dobra alguns prazos
  (art. 14). Quem faz tratamento de alto risco fica de fora (art. 3º): são precisos um critério geral, como larga
  escala, e um específico, como dados de idosos (art. 4º). Uma lista de convidados não chega à larga escala.
  **Confirmar.**
- **Transferência internacional** (LGPD, art. 33, e Resolução CD/ANPD 19/2024): seção 5.
- **Incidentes** (Resolução CD/ANPD 15/2024): seção 7.
- **Marco Civil** (Lei 12.965/2014). A guarda de registros de acesso por 6 meses obriga pessoa jurídica que explora a
  aplicação de forma profissional e com fins econômicos (art. 15). O site é pessoal e não grava IP. Uma ordem judicial
  pode exigir a guarda por prazo certo (art. 15, § 1º). Se o site ficar em nome do MEI, **confirmar** esta leitura.
- **Banco Central** (Circular 3.978/2020, art. 67): obriga o Asaas a guardar os registros por pelo menos dez anos. O
  site não consegue encurtar esse prazo.

A ANPD é hoje a **Agência** Nacional de Proteção de Dados (Lei 15.352/2026).

## 2. Registro das operações (art. 37)

Registro simplificado, para apresentar à ANPD se ela pedir. Os titulares são os convidados, salvo quando dito.

| Operação | Dados | Finalidade | Base legal (LGPD) | Quem mais trata | Retenção | Medidas |
| --- | --- | --- | --- | --- | --- | --- |
| **Cobrança por Pix ou boleto** | Nome, CPF, e-mail, telefone (WhatsApp), presentes, valores, código Pix ou linha, código de barras e vencimento do boleto | Emitir e confirmar o pagamento; guardar contato para os noivos | Art. 7º, V, II e IX | Asaas; Cloudflare e Azure, no caminho | Site: até 25/11/2027, ou 30 dias se não foi pago (contato em `buyers` até 25/11/2027 ou exclusão). Código Pix e boleto: só enquanto se espera o pagamento. CPF: nunca gravado. Asaas: 10 anos ou mais | HTTPS; CPF só em memória; telefone gravado apenas em `buyers`, nunca em `orders` ou logs |
| **Cobrança por Pix Automático** | Nome, CPF, e-mail, telefone (WhatsApp), presentes, valores, QR Code da 1ª parcela, código da autorização, código do cliente no Asaas e cronograma de parcelas (valores, vencimentos, situação e datas de pagamento) | Cobrar a 1ª parcela, registrar a autorização de débito recorrente e agendar no Asaas as parcelas mensais seguintes sem guardar o CPF | Art. 7º, V, II e IX | Asaas; Cloudflare e Azure, no caminho | Site: até 25/11/2027, ou 30 dias se não foi pago. QR Code: só enquanto espera a 1ª parcela. Código do cliente no Asaas: sai no expurgo ou, se ainda houver parcela por criar em um pedido pago e com a autorização ativa, logo depois de a última ser criada. CPF: nunca gravado. Cronograma e código da autorização: ficam sem o nome depois do expurgo. Asaas: 10 anos ou mais | HTTPS; CPF só em memória; filtro nos logs; o convidado cancela débitos futuros quando quiser no aplicativo do banco (ou o casal cancela pelo painel) |
| **Cobrança em um ou dois cartões** | Nome, CPF, e-mail, telefone (WhatsApp), presentes, valores e, de cada cartão, número, nome impresso, validade e CVV; CEP, número do endereço e IP. Com dois cartões, o valor e as parcelas de cada um | Autorizar, cobrar e prevenir fraude | Art. 7º, V, II e IX | Asaas; Cloudflare e Azure, no caminho | Cartão, endereço e IP: nunca gravados no site. Telefone: guardado apenas em `buyers` até 25/11/2027 ou exclusão. Valor, parcelas, código da cobrança e data da devolução de cada cartão: ficam com o pedido, sem o nome depois do expurgo | Idem, mais o freio de cartões recusados. Ver seção 6 |
| **Base de compradores (`buyers`)** | Nome completo, e-mail, telefone (WhatsApp), contagem e status do último pedido | Contato e envio de convites pelos noivos. Entra quem presenteia pela lojinha e também pelo `/quadro`, já na tentativa de pagamento | Art. 7º, IX (legítimo interesse dos noivos na organização do evento; seção 3) | Azure (banco) | Até 25/11/2027, ou exclusão manual / anonimização do último pedido do titular | Acesso exclusivo aos noivos (`role = couple`); nunca em API pública nem em logs; `STATISTICS 0` no PostgreSQL |
| **Boleto, recibo, avisos de pagamento e aviso ao casal** | Nome, e-mail, código do pedido, presentes, forma e data do pagamento, valores (de cada cartão, se forem dois, ou das parcelas no Pix Automático); no e-mail do boleto, linha digitável e vencimento, sem repetir o nome do pagador nem o recado; no recibo e no aviso ao casal, também apelido, recado e nome no quadro, se houver | Entregar o boleto, comprovar o pagamento, avisar se o pagamento com dois cartões for desfeito (`payment_undone`), avisar quando o Pix Automático for interrompido (`pix_auto_stopped`) e avisar os noivos (inclusive alertas do Pix Automático, `pix_auto_alert`) | Art. 7º, V; apelido, recado e nome no quadro, art. 7º, I | Resend (EUA) | Fila no site: até 25/11/2027. Resend: 30 dias. Caixa do casal: apagar no mesmo prazo do site | Sem CPF nem cartão no e-mail; e-mail de boleto sem nome do pagador e com teto diário (3 por endereço em 24h e `NOSSAFASE_BOLETO_EMAILS_PER_DAY`, padrão 30/dia); **Open Tracking e Click Tracking desligados** no domínio do Resend (sem pixel de abertura nem reescrita de links, mantendo o `#<order_id>` de `/devolucao` fora de terceiros) |
| **Devolução** | Código do pedido, e-mail, motivo, comentário (opcional) e datas. No boleto, os dados da conta para receber e os documentos que o Asaas exigir, que o convidado informa direto ao Asaas e não passam pelo site | Devolver o valor e responder | Art. 7º, V | Asaas; Resend (EUA) | Site: até 25/11/2027. Resend: 30 dias. Caixa do casal: apagar no mesmo prazo do site | O comentário só aparece no painel e no aviso ao casal; limite de tentativas; mesma resposta para código ou e-mail errado; no Pix Automático, o convidado cancela parcelas futuras no app do banco e o casal estorna parcelas já pagas pelo Asaas |
| **Mural** | Apelido (opcional), recado, nome dos presentes, data | Publicar a homenagem | Art. 7º, I | Cloudflare e Azure; é público | Até o convidado pedir, ou 25/11/2027 | Padrão é "sem recado"; nunca mostra nome completo nem valor; `noindex` |
| **Quadro dos Apoiadores** (`/quadro`) | Nome para o quadro (opcional, até 60 caracteres), escrito pelo convidado ao dar o presente. Pode citar outras pessoas, como a família dele. Em branco, o nome de quem pagou, como o site avisa antes do pagamento | Compor o quadro físico da casa do casal, e nada mais | Art. 7º, I; em branco, art. 7º, V | Resend (EUA), no recibo e no aviso ao casal; Cloudflare e Azure, no caminho; a gráfica que fizer o quadro, se houver, só com os nomes | A do pedido: até 25/11/2027, ou 30 dias se não foi pago. Sai antes se o convidado pedir. Resend: 30 dias. Caixa do casal: apagar no mesmo prazo do site | Nunca é público e não vai ao mural nem ao Asaas; no site, só o casal o vê (painel, banco e aviso por e-mail), e o próprio convidado (página do pedido e recibo); em branco, nem a página nem o recibo põem o nome de quem pagou no lugar; filtro nos logs |
| **Acompanhar o pedido** | Cookie `order_token`, código do pedido no navegador | Só quem pagou vê o próprio pedido, e não há cobrança repetida | Art. 7º, V | Cloudflare e Azure, no caminho | Cookie: 7 dias; 30 no boleto. No banco, só o hash, até 25/11/2027 | `HttpOnly`, `Secure`, `SameSite=Strict` |
| **Aceite** | Versão, data e hora | Provar o que foi aceito | Art. 7º, VI | Azure | Fica com o pedido, sem o nome depois do expurgo | Gravado pelo servidor |
| **Segurança** | IP | Conter ataque e excesso de pedidos | Art. 7º, IX (seção 3) | Cloudflare | No servidor, minutos em memória | Logs do site sem IP nem navegador |
| **Painel (OTP e sessão)** | E-mail dos noivos e cerimonialista, hash do código OTP e hash da sessão | Controlar quem entra e separar permissões (`couple` vs `planner`) | Art. 7º, VI | Resend (envio do código) e Azure | Códigos OTP: apagados após 2 dias; sessões: válidas 24h e apagadas após 7 dias | Allowlist fechada via `.env`; apenas HMAC-SHA256 / SHA-256 no banco; cookies `HttpOnly`, `Secure` |
| **Lista de convidados e RSVP (`guest_families`, `guest_members`)** | Nome da família, nome do convidado, faixa etária, telefone/WhatsApp (adultos), confirmação por rodada e restrição alimentar opcional | Controlar vagas do buffet, lista de espera, confirmação de presença e guia privado do evento (`/convite`) | Art. 7º, IX (organização do evento) e art. 11, I (consentimento para restrições alimentares opcionais) | Azure (banco); Instagram apenas em iframe oficial dentro de `/convite` autenticado | Até 25/11/2027 (expurgo geral) ou exclusão manual no painel | `STATISTICS 0` nas colunas pessoais e segredos; cookie `nossafase_guest_session` (`HttpOnly`, `Path=/api/invite`); endereço e cerimonialista nunca expostos sem código válido |
| **Backup** | Cópia do banco | Não perder os pedidos | Art. 7º, IX (seção 3) | Azure | 30 dias | Feito e criptografado pela Azure; não dá para baixar, só restaurar com a conta de vocês |

O servidor, o banco (PostgreSQL gerenciado) e os backups automáticos ficam na Azure, em São Paulo. A conexão entre o
servidor e o banco é criptografada: sem isso, o site não sobe em produção.

### Os nomes do quadro

O quadro fica na casa de vocês, e o site não mostra a lista de nomes a ninguém. Ela existe só no banco, na view
`v_quadro_apoiadores`, com os presentes pagos da lojinha e do `/quadro`. Quem abre o banco vê ali, lado a lado, o nome
de quem pagou, o apelido do mural, o nome no quadro e o valor: são dados pessoais à mostra.

- **Tirem os nomes antes do expurgo geral de 25/11/2027.** Depois dele, a view ainda tem uma linha por presente, mas sem
  nome nenhum, e os backups que tinham os nomes somem sozinhos em até 33 dias. O comando está em
  [`DEPLOY.md`, seção 11](DEPLOY.md#os-nomes-do-quadro).
- **O nome escrito para o quadro serve só para o quadro da casa.** Publicar uma foto em que dê para ler os nomes já é
  outro uso: perguntem antes.
- **Quem presenteou pelo `/quadro` e deixou o campo em branco já foi avisado**, antes de pagar e em `/privacidade`, de
  que vocês podem usar o nome de quem pagou. É ele que vem em `nome_sugerido`. Se a pessoa pedir para não aparecer,
  atendam.
- **Quem presenteou pela lojinha não ouviu falar do quadro.** Nesse caso, `nome_sugerido` traz o apelido do mural ou o
  nome de quem pagou, que a pessoa informou para outro fim. É só uma sugestão: perguntem antes de usar.
- **Quem pediu para apagar os dados fica na view sem nome, e presente devolvido sai dela.** Na hora de montar o quadro,
  tirem a lista de novo em vez de usar uma antiga.
- **A lista é mais uma cópia de dados pessoais.** O comando a tira sem valores, e é assim que ela deve ir para a
  gráfica. Apaguem o arquivo quando o quadro ficar pronto.

## 3. Legítimo interesse: a avaliação (art. 10)

Usado na segurança, na prevenção a fraude, no backup e no contato com os compradores. Segue as fases do guia da ANPD de
fevereiro de 2024.

| Fase | Segurança e fraude (IP) | Backup | Contato com compradores (`buyers`) |
| --- | --- | --- | --- |
| **Finalidade** | Barrar ataques e teste de cartões roubados, que prejudicam os convidados e o site | Recuperar pedidos pagos depois de uma falha | Agradecer o presente e convidar para a festa quem tentou ou concluiu uma compra |
| **Necessidade** | Sem IP não há como limitar abuso. Fica em memória, por até 10 minutos, e não vai para o banco nem para os logs | A cópia é do banco inteiro, mas o banco já não tem CPF nem cartão. 30 dias bastam para notar um erro | Só nome, e-mail, telefone e a situação dos pedidos, sem CPF, cartão nem valores. Sem um contato não há como convidar |
| **Balanceamento** | Quem paga pela internet espera essa proteção. Não há perfil nem outro uso | Quem deu um presente espera que o registro não se perca. O risco é alguém entrar na conta da Azure e restaurar uma cópia | Quem compra um presente de casamento conhece os noivos e pode esperar o contato deles. A expectativa é menor em quem não concluiu a compra, e o contato dele fica mais tempo que o pedido: **confirmar**. Não há propaganda, perfil nem venda de dados |
| **Salvaguardas** | Aviso em `/privacidade`; revisão humana de quem for barrado por engano | Criptografia da Azure, conta com verificação em duas etapas, exclusão em 30 dias, exclusões refeitas ao restaurar | Aviso em `/privacidade`; só os noivos veem; nada em API pública nem em logs; quem se opõe sai na hora, pela aba Compradores; tudo sai em 25/11/2027 |

Conclusão: os três usos cabem no legítimo interesse, enquanto essas salvaguardas existirem.

## 4. Quando um convidado pede algo (arts. 18 a 20)

Respondam **em até 15 dias**, sem cobrar nada, pelo canal de atendimento. É o prazo que `/privacidade` promete, mais
curto que o dobro que a Resolução 2/2022 permite a agente de pequeno porte. Antes, confirmem que a pessoa é a dona dos
dados: o pedido veio do e-mail do pagamento, ou ela sabe o código do pedido. Nunca peçam foto de documento.

| Pedido | O que fazer |
| --- | --- |
| **Confirmar, ver ou levar os dados** (I, II, V) | Rodar as duas consultas abaixo, a dos pedidos e a do cadastro de comprador, e mandar o resultado para o e-mail do pedido. CPF e cartão não estão no site: para eles, indicar o Asaas |
| **Corrigir** (III) | O nome e o telefone do cadastro: **Editar**, na aba Compradores do `/admin`. Isso não muda os pedidos: o nome no pedido, o nome no quadro e o e-mail, nos dois lugares, se corrigem no banco, como abaixo. Recado: ocultar no painel, porque um texto novo exigiria outro envio |
| **Apagar** (IV e VI) | Botão **Apagar dados pessoais**, no `/admin`, em Contribuições, detalhes do pedido, em **cada** pedido da pessoa. Depois, conferir a aba Compradores: se o cadastro continua lá, ou se não resta pedido nenhum (o não pago some em 30 dias, mas o contato fica), usar **Excluir**. Por fim, os passos da lista de exclusões |
| **Saber com quem foi compartilhado** (VII) | Seção 3 de `/privacidade`. Sobre transferência internacional, também em 15 dias |
| **Retirar o recado** (IX) | **Ocultar**, na aba Mural, tira do ar na hora. Se a pessoa retirou o consentimento, usar também **Apagar dados pessoais** |
| **Retirar o nome do quadro** (IX) | **Apagar dados pessoais** tira o nome do banco. Depois, os passos da lista de exclusões. Se o quadro já estiver na parede, combinar com a pessoa como tirar o nome de lá |
| **Devolver o dinheiro** | Não é um pedido da LGPD: indicar o formulário `/devolucao`. No cartão, com um ou dois, o estorno é automático; no Pix e no boleto, vocês decidem e estornam no painel do Asaas. No Pix Automático, o convidado pode cancelar as parcelas futuras direto no aplicativo do banco quando quiser; para devolver as já pagas, vocês estornam cada uma no painel do Asaas, e o site cancela a autorização quando todas voltam. Havendo parcela para vencer, cancelem antes no `/admin` |
| **Opor-se ou pedir revisão** (art. 18, § 2º, e art. 20) | Ler o caso e responder com o motivo. Quem não quer mais contato nem convite: **Excluir**, na aba Compradores. Um pedido novo com o mesmo e-mail cria o cadastro de novo |

Os comandos abaixo são para colar no `psql`, que o comando `banco` abre no servidor
([`DEPLOY.md`](DEPLOY.md#abrir-o-banco)). O primeiro traz todos os pedidos de um e-mail, um campo por linha, com os
horários em UTC:

```sql
SELECT o.id AS pedido, o.origin, o.status, o.method, o.installments,
       round((o.gifts_cents + o.immortal_cents) / 100.0, 2) AS total, o.created_at, o.paid_at, o.payer_name,
       o.payer_email, o.nickname, o.message, o.frame_name, o.privacy_version, o.privacy_accepted_at, o.pix_copy_paste,
       o.boleto_line, o.boleto_due_date, coalesce(o.gateway_installment_id, o.gateway_payment_id) AS cobranca,
       (SELECT string_agg(format('%s: %s', l.item_name, round(l.amount_cents / 100.0, 2)), ' | ' ORDER BY l.position)
        FROM order_lines AS l WHERE l.order_id = o.id) AS presentes,
       (SELECT string_agg(format('%s em %sx, %s', round(c.amount_cents / 100.0, 2), c.installments,
                                 coalesce(c.installment_id, c.payment_id)), ' | ' ORDER BY c.position)
        FROM order_cards AS c WHERE c.order_id = o.id) AS cartoes,
       p.status AS pix_automatico, p.authorization_id, p.conciliation_id, p.customer_id, p.cancellation_reason,
       p.start_date, p.finish_date,
       (SELECT string_agg(format('%s: %s, vence %s, %s%s', i.number, round(i.amount_cents / 100.0, 2), i.due_date,
                                 i.status, ', paga em ' || i.paid_at), ' | ' ORDER BY i.number)
        FROM pix_automatic_installments AS i WHERE i.order_id = o.id) AS parcelas,
       r.reason, r.comment, r.requested_at
FROM orders AS o
LEFT JOIN pix_automatic_plans AS p ON p.order_id = o.id
LEFT JOIN refund_requests AS r ON r.order_id = o.id
WHERE lower(o.payer_email) = lower('CONVIDADO@EXEMPLO.COM')
ORDER BY o.created_at \gx
```

O segundo traz o cadastro de comprador, com o telefone. Ele pode existir mesmo quando o primeiro não acha nada:

```sql
SELECT id AS cadastro, full_name, email_normalized, phone, has_paid_order, orders_count, last_order_status,
       last_order_at, linked_family_id, created_at, updated_at
FROM buyers
WHERE email_normalized = lower('CONVIDADO@EXEMPLO.COM') \gx
```

O terceiro corrige o nome em um pedido. Apóstrofo no nome se escreve dobrado, como em `D''Ávila`. A resposta precisa ser
`UPDATE 1`: `UPDATE 0` quer dizer que o código está errado ou que os dados do pedido já foram apagados.

```sql
UPDATE orders SET payer_name = 'NOME CERTO' WHERE id = 'CODIGO-DO-PEDIDO' AND anonymized_at IS NULL;
```

O quarto corrige o e-mail nos pedidos e no cadastro, sempre juntos: é pelo e-mail que o site acha o cadastro ao apagar
um pedido. Se o segundo comando responder que o e-mail já existe (`buyers_email_normalized_key`), a pessoa já tem um
cadastro com o endereço certo: excluam o do errado na aba Compradores.

```sql
UPDATE orders SET payer_email = 'CERTO@EXEMPLO.COM' WHERE lower(payer_email) = lower('ERRADO@EXEMPLO.COM');
UPDATE buyers SET email_normalized = lower('CERTO@EXEMPLO.COM'), updated_at = now()
WHERE email_normalized = lower('ERRADO@EXEMPLO.COM');
```

Para o nome no quadro, usem o terceiro comando com `frame_name` no lugar de `payer_name`. O banco só o aceita em pedido
do `/quadro`, com até 60 caracteres.

**O que o botão de apagar faz.** Saem das tabelas, na hora: nome, e-mail, apelido, recado, nome no quadro, entrada no
mural, código Pix, boleto, código do cliente no Asaas, assinatura do envio, credencial de acompanhamento, fila de
e-mails e motivo e comentário da devolução. O cadastro na aba Compradores, com o telefone, sai junto quando não resta outro pedido
identificado com aquele e-mail; enquanto restar, ele fica. Ficam presentes, valores (e, com dois cartões, o valor e as
parcelas de cada um; no Pix Automático, o cronograma de parcelas), datas, aceite, situação da devolução e o código das
cobranças ou da autorização. Pelo código, quem tem a senha do Asaas ainda acha o pagador lá: por isso `/privacidade` diz
isso em vez de prometer anonimato completo. Pedido à espera de pagamento não pode ser apagado; esperem ele ser pago,
recusado ou vencer.

**O que o botão não alcança.** O dado sai do site, mas ainda existe por um tempo em dois lugares:

- **nos backups da Azure**, de onde pode ser restaurado por até 30 dias. Não dá para apagar um pedido de dentro deles;
- **nas sobras internas do banco**: a versão antiga da linha, que o site não mostra. O esquema desliga as amostras do
  planejador (`STATISTICS 0`) nas colunas pessoais, então elas nunca entram em `pg_stats`, e ajusta o autovacuum para
  limpar versões antigas mesmo em tabelas pequenas. No disco, que a Azure criptografa, os bytes só somem quando o espaço
  é reaproveitado. Para adiantar a limpeza, colem isto no `psql`:

  ```sql
  VACUUM (ANALYZE) orders, buyers, refund_requests, pix_automatic_plans, order_tokens;
  ```

**A exceção do Pix Automático.** O código do cliente no Asaas (`pix_automatic_plans.customer_id`) fica no banco enquanto
três coisas forem verdade: o pedido está pago, a autorização está ativa e ainda há parcela por criar. Sem ele não dá
para cobrar as parcelas que o próprio convidado autorizou: a finalidade ainda não acabou (art. 15, I, com o art. 7º, V).
Ele some sozinho quando a última parcela é criada ou a autorização acaba, e não identifica ninguém fora do Asaas. A
regra é a mesma no expurgo geral. Se o convidado quiser que o código saia já, cancelem a autorização no `/admin`, ou ele
mesmo a cancela no aplicativo do banco. Isso encerra as cobranças.

### Lista de exclusões

Mantenham uma lista fora do site com três colunas: **código do pedido, data e o que foi feito** (sem nome nem e-mail).
Se o cadastro de comprador foi excluído à parte, anotem também o código dele, o campo `cadastro` da segunda consulta:
rodem-na antes de excluir. A cada exclusão:

1. usem o botão, ou **Excluir** na aba Compradores, e anotem na lista;
2. apaguem da caixa de e-mail o aviso daquele presente e, se já tiraram a lista de nomes do quadro, o nome que está
   nela;
3. respondam ao convidado que o dado ainda fica nos backups por até 33 dias, sem uso (30 de prazo e até 3 para a Azure
   apagar os arquivos), e que o Asaas guarda os registros dele por lei.

A lista serve para refazer as exclusões quando um backup for restaurado
([`DEPLOY.md`, seção 8](DEPLOY.md#restaurar)). Sem ela, os dados voltariam sem ninguém perceber. Restaurar cria outro
servidor de banco: depois de conferir o novo, apaguem o antigo, que também tem os dados de todos.

## 5. Dados que saem do Brasil (art. 33)

| Serviço | Onde | O que se sabe |
| --- | --- | --- |
| **Resend** | Estados Unidos, seja qual for a região de envio escolhida | Guarda mensagens e registros por 30 dias. Declara que não assina as cláusulas-padrão do Brasil. **Desligar Open Tracking e Click Tracking** no domínio no painel do Resend antes da produção, para evitar pixel de abertura e reescrita de links (`/devolucao#<id>`, `/privacidade`) via `resend-clicks.com` |
| **Meta (WhatsApp Cloud API)** | Estados Unidos / infraestrutura global | Recebe número de telefone, nome do convidado e link do convite quando os disparos estiverem ativos (`NOSSAFASE_WHATSAPP_PROVIDER=meta`). Convidados podem responder `PARAR` para encerrar os disparos automaticamente (`whatsapp_opt_out = true`) |
| **Cloudflare** | Rede mundial, registros nos EUA e na União Europeia | O contrato de tratamento de dados não traz as cláusulas da ANPD |
| **Azure** | São Paulo | Se o contrato traz as cláusulas da ANPD: **confirmar**. O backup com redundância geográfica precisa ficar **desligado**: ele guardaria uma cópia nos Estados Unidos, o que `/privacidade` não diz |
| **Asaas** | Brasil | O site do Asaas recusou a consulta automática. Ler a política de privacidade e o contrato no painel e **confirmar** se há fornecedor no exterior |

**Em que nos apoiamos.** A transferência é necessária para atender ao pedido do próprio convidado (art. 33, IX, com o
art. 7º, V). A Resolução 19/2024 preserva as hipóteses do art. 33 que não dependem de regulamento (art. 1º, parágrafo
único), e `/privacidade` traz as informações do art. 17, § 2º. O site não afirma usar cláusulas-padrão. A decisão de
adequação de 2026 (Resolução CD/ANPD 32/2026) cobre a União Europeia, não os Estados Unidos.

**Ponto fraco.** Para o aviso aos noivos, e não só para o recibo, "necessário para o contrato" é uma leitura
defensável, mas não testada. Um serviço de e-mail com servidores no Brasil eliminaria a dúvida. **Confirmar** se vale
a troca.

**Assistentes de IA.** O que um assistente lê no banco vai para a empresa que o opera, em geral fora do Brasil. O acesso
de leitura descrito em [`DATABASE.md`](DATABASE.md#produção-só-leitura-e-sem-as-colunas-pessoais) não mostra nome,
e-mail, apelido nem recado. Liberar essas colunas seria um compartilhamento novo, que a Política teria de contar antes.

## 6. Cartão e PCI DSS

O navegador manda os dados do cartão à API do site, que os repassa ao Asaas sem gravar. Mesmo sem gravar, um servidor
por onde o número do cartão passa entra no escopo do PCI DSS, no questionário mais longo, o **SAQ D**. A documentação
do Asaas diz o mesmo. O site não tem certificação PCI e não pode dizer que tem.

Três caminhos, do mais simples ao mais trabalhoso:

1. **Só Pix (à vista ou Pix Automático) e boleto.** Fora do escopo do PCI DSS.
2. **Cartão na página do Asaas** (checkout ou fatura hospedada). O número não passa pelo site e o escopo cai bastante.
   Exige mudar o código. O Asaas não oferece tokenização direta no navegador.
3. **Como está**, aceitando a responsabilidade do SAQ D. **Confirmar** com o Asaas o que ele exige de vocês.

O código de segurança não pode ser guardado depois da autorização, nem criptografado (PCI DSS v4.0.1, requisito
3.3.1.2). O site grava uma assinatura do envio (`orders.fingerprint`, um HMAC) para reconhecer a repetição do mesmo
pedido. Nela não entram CVV, validade, número completo, nome impresso, dados da fatura nem CPF: de cada cartão, só os
quatro últimos dígitos. A tabela dos dois cartões (`order_cards`) não tem nem esses dígitos.

## 7. Se houver um incidente de segurança

Incidente é acesso indevido, vazamento, perda ou alteração de dados pessoais: chave ou senha do banco exposta, conta da
Azure ou servidor invadidos, e-mail mandado para a pessoa errada.

1. **Conter, na hora.** Revogar as chaves no Asaas, no Resend e na Cloudflare e trocar as senhas do banco
   ([`DEPLOY.md`, seção 10](DEPLOY.md#10-quando-algo-der-errado)). Servidor suspeito: desligar o túnel, sem apagar nada.
   Anotar a hora em que souberam.
2. **Avaliar.** O que vazou e de quem? O banco tem nome, e-mail, recado, nome no quadro e valores. CPF e cartão não
   ficam nele, mas quem controlou o servidor pode ter visto os que passaram naquele período. Quem entrou na conta da
   Azure pode ter restaurado um backup, com o que vocês já tinham apagado nos últimos 30 dias.
3. **Comunicar, se puder causar risco ou dano relevante** (art. 5º da Resolução 15/2024; dados financeiros e senhas
   contam).

   | Prazo, em dias úteis | Regra geral | Pequeno porte |
   | --- | --- | --- |
   | Avisar a ANPD, pelo site dela (art. 6º) | 3 | 6 |
   | Avisar os convidados atingidos (art. 9º) | 3 | 6 |
   | Completar as informações (art. 6º, § 3º) | 20 | 40 |

   Na dúvida sobre o porte, usem o prazo curto. Digam o que aconteceu, quais dados, os riscos, o que já foi feito, o
   que a pessoa pode fazer e o contato.
4. **Registrar.** Todo incidente, mesmo o que não precise ser comunicado, com guarda de pelo menos 5 anos (art. 10).
5. **Voltar.** Pôr a senha nova em `NOSSAFASE_DATABASE_URL`, trocar `NOSSAFASE_IDEMPOTENCY_SECRET`,
   `NOSSAFASE_ASAAS_WEBHOOK_TOKEN` e a chave SSH, reconstruir e só então religar.

## 8. Dinheiro, MEI e imposto: para conferir com o contador

Tudo nesta seção é **confirmar**. O site não calcula nem declara imposto.

**Conta no CPF ou no MEI?** Presente de casamento em dinheiro é doação às pessoas do casal (Código Civil, art. 538),
não venda da empresa. Receber na conta do MEI pode:

- misturar o dinheiro da pessoa com o da empresa;
- parecer faturamento. O teto do MEI é de R$ 81.000 em 2026, R$ 110.000 em 2027 e R$ 140.000 a partir de 2028
  (LC 238/2026), proporcional no ano de abertura. Passar em até 20% tira do MEI em janeiro seguinte; passar de 20% tira
  desde o começo do ano (LC 123/2006, art. 18-A, § 7º);
- levantar pergunta sobre nota fiscal, já que bancos e instituições de pagamento informam a movimentação à Receita.

Perguntem: a conta do Asaas pode ficar no CPF de um de vocês? Se ficar no MEI, como registrar que são doações? O nome em
`LEGAL_CONTROLLER_NAME` precisa bater com o dono da conta? (Observação: para habilitar o **Pix Automático** em produção,
o Asaas exige conta **PJ com CNPJ ativo há pelo menos 6 meses**, CNAE compatível e chave Pix ativa; contas PF não são
elegíveis.)

**Imposto de renda.** Doação recebida é rendimento isento (Lei 7.713/1988, art. 6º, XVI), mas se declara. O CPF de
quem doou não está no site: baixem o relatório do Asaas antes de encerrar a conta.

**Imposto estadual sobre doação (ITCMD).** Pela LC 227/2026:

- quem paga é quem recebe a doação (art. 157, II), ou seja, o casal;
- para dinheiro, o imposto é do **estado onde mora quem doou** (art. 159, II, a). Com convidados de vários estados,
  valem várias regras e várias faixas de isenção;
- doações da mesma pessoa se somam (art. 155). Dois presentes do mesmo convidado contam juntos.

Quase todo presente deve ficar abaixo da isenção, mas vale conferir os maiores.

**Taxas.** O Asaas desconta a tarifa do que vocês recebem, e as parcelas longas custam mais. O pagamento com dois cartões
são duas cobranças, e no Pix Automático cada parcela mensal gera uma cobrança Pix (o caixa cresce mês a mês conforme
cada parcela é liquidada). O valor do presente é o total pago; o que cai na conta é menor. No estorno, a tarifa pode não
voltar, e a conta precisa ter saldo para a devolução inteira. No cartão, o convidado consegue o estorno pelo site sem
passar por vocês: enquanto a festa não passa, não contem com esse dinheiro como certo e deixem saldo na conta.

**Recado pago.** R$ 1,00, R$ 50,00 e R$ 100,00 são descritos nos Termos como contribuição simbólica somada ao presente.
Perguntem se o contador vê aí uma prestação de serviço.

**Doação em razão do casamento.** O Código Civil tem regra própria para presente dado em vista de um casamento certo
(art. 546). Se a festa for cancelada, falem com um advogado antes de usar o dinheiro.

**Recibo.** O e-mail ao convidado diz que não é documento fiscal. Não o chamem de nota.

## 9. Listas de conferência

### Antes de ir ao ar

- [ ] Contador respondeu às perguntas da seção 8, e a conta do Asaas está no nome certo.
- [ ] `LEGAL_CONTROLLER_NAME` e `LEGAL_CONTACT_EMAIL` preenchidos, e o e-mail recebe mensagens.
- [ ] `/privacidade` e `/termos` abertos no endereço de verdade, sem aviso de preenchimento, com o contato clicável.
- [ ] Política do Asaas lida, e contratos de tratamento de dados da Cloudflare, do Resend e da Azure aceitos ou
      guardados.
- [ ] **Open Tracking e Click Tracking desligados** no domínio do Resend (**Domains > seu domínio > Configuration**), e
      e-mail de teste conferido sem pixel de abertura nem links reescritos via `resend-clicks.com` (preservando que o
      `#<order_id>` de `/devolucao` não passe por terceiros).
- [ ] Se forem habilitar o Pix Automático: conta PJ elegível no Asaas (CNPJ ativo há pelo menos 6 meses, CNAE compatível
      e chave Pix ativa), `NOSSAFASE_ASAAS_SPLIT` vazio, os sete eventos `PIX_AUTOMATIC_...` marcados no webhook e
      servidor e domínio garantidos [até a última
      parcela](DEPLOY.md#pix-automático-o-site-fica-no-ar-até-a-última-parcela).
- [ ] Decisão sobre o cartão (seção 6) tomada.
- [ ] Verificação em duas etapas no GitHub, na Azure, na Cloudflare, no Asaas, no Resend e nas caixas de e-mail do
      casal.
- [ ] `/admin` e `/api/admin/summary` pedem login numa janela anônima, e `/checkin` só baixa a lista após PIN válido (expiração de 24h e isolamento contra `/api/admin/*`).
- [ ] Expurgo geral (`scripts/lgpd_purge.py`) apaga também `guest_families`, `checkin_events` e `checkin_pins` 180 dias após a festa.
- [ ] Banco da Azure em `brazilsouth`, com `backupRetentionDays` em `30` e `geoRedundantBackup` em `Disabled`
      ([`DEPLOY.md`, seção 8](DEPLOY.md#8-backup)). A redundância geográfica levaria uma cópia para os Estados Unidos e
      só se escolhe ao criar o servidor: errou, crie outro.
- [ ] `log_error_verbosity` do banco em `terse`, que o [`DEPLOY.md`](DEPLOY.md#banco-de-dados) ajusta ao criar e ao
      restaurar o servidor. No padrão, quando o PostgreSQL recusa uma gravação, ele anota a linha inteira no próprio
      registro, com nome, e-mail e recado.
- [ ] Pedido de teste pago, estornado e apagado pelo botão do painel.
- [ ] Nome que aparece na fatura do cartão conferido no teste, para o convidado reconhecer a cobrança.
- [ ] Lista de exclusões criada, e **25/11/2027** na agenda dos dois.

### Enquanto o site estiver no ar

- [ ] Toda semana: ler o canal de atendimento, o mural e a aba **Devoluções** do `/admin` (o prazo é de 15 dias).
- [ ] Cópia do banco feita à mão (`pg_dump`) não é obrigatória. Se fizerem uma, guardem criptografada e apaguem em até
      30 dias, também da nuvem e da lixeira.
- [ ] Mudou a Política de um jeito que atinge dados já recebidos: avisar por e-mail, antes, quem fez pedido. O site não
      manda esse aviso sozinho.

### Em 25/11/2027

- [ ] Relatórios do Asaas baixados para o contador.
- [ ] [Nomes do quadro](#os-nomes-do-quadro) tirados do banco, antes do expurgo: depois dele, não há de onde tirar.
- [ ] Expurgo rodado ([`DEPLOY.md`, seção 11](DEPLOY.md#11-apagar-os-dados-e-encerrar)) e, em seguida, a limpeza das
      sobras internas do banco (seção 4). Os backups com os dados antigos somem sozinhos até 28/12/2027.
- [ ] Avisos de presente nas caixas de e-mail apagados. Também as cópias do banco feitas à mão e os servidores antigos
      de alguma restauração, se houver. A lista de nomes do quadro também, assim que ele ficar pronto.
- [ ] Saída do script e lista de exclusões guardadas. Nenhuma das duas tem nome.
- [ ] Ainda há parcela do Pix Automático por vencer? O site continua no ar até a última, sem os dados pessoais. Quem o
      desligar antes interrompe as cobranças.

## 10. O que o código garante e o que depende de vocês

| O código faz | Vocês fazem |
| --- | --- |
| Não grava CPF, cartão, endereço nem IP; o telefone fica só na base de compradores | Responder ao canal em 15 dias |
| Não publica nome completo, nome no quadro nem valores | Apagar avisos na caixa de e-mail e cópias do banco feitas à mão |
| Recusa pedido sem o aceite da versão vigente | Tirar os nomes do quadro e, em 25/11/2027, rodar o expurgo |
| Apaga um pedido das tabelas do banco, na hora, pelo painel | Refazer exclusões depois de restaurar um backup |
| Só sobe em produção se a conexão com o banco for criptografada | Manter o backup da Azure em 30 dias, sem redundância geográfica |
| Não leva para os logs os dados de uma gravação recusada pelo banco | Avisar a ANPD e os convidados em caso de incidente |
| Falha o build se `/privacidade` não listar o que grava no navegador | Desligar Open Tracking e Click Tracking no domínio do Resend e rever textos e contratos quando algo mudar |

## Fontes

Consultadas em dezembro de 2026.

- [LGPD](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) e
  [Marco Civil](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2014/lei/l12965.htm), no Planalto
- [ANPD: petição de
  titular](https://www.gov.br/anpd/pt-br/canais_atendimento/cidadao-titular-de-dados/denuncia-peticao-de-titular-referente-lgpd)
- Resoluções CD/ANPD 2/2022, 15/2024, 18/2024, 19/2024 e 32/2026, e o guia da ANPD sobre legítimo interesse
  (02/02/2024), em [gov.br/anpd](https://www.gov.br/anpd/pt-br)
- Circular BCB 3.978/2020 (arts. 28, 30 e 67) e Regulamento do Pix, Resolução BCB 1/2020 (arts. 40 a 42: devolução em
  até 90 dias), em [bcb.gov.br](https://www.bcb.gov.br/estabilidadefinanceira/buscanormas)
- LC 123/2006, LC 227/2026, LC 238/2026, Lei 7.713/1988, Lei 15.352/2026 e Código Civil, em
  [planalto.gov.br](https://www.planalto.gov.br)
- [Asaas: PCI DSS](https://docs.asaas.com/docs/pci-dss) e PCI SSC, perguntas 1280 e 1319
- Resend: [segurança e privacidade](https://resend.com/security/gdpr) e [contrato de
  dados](https://resend.com/legal/dpa)
- Cloudflare: contrato de tratamento de dados v6.4 e
  [ofuscação de e-mail](https://developers.cloudflare.com/waf/tools/scrape-shield/email-address-obfuscation/)
- Azure: [backup do PostgreSQL](https://learn.microsoft.com/azure/postgresql/backup-restore/concepts-backup-restore)
  (prazo, criptografia e redundância) e [regiões](https://learn.microsoft.com/azure/reliability/regions-list) (o par da
  Brazil South fica no Texas)

Não conferido na fonte: política de privacidade do Asaas, a tese do STF sobre o art. 19 do Marco Civil (Tema 987) e as
cláusulas brasileiras no contrato da Microsoft.
