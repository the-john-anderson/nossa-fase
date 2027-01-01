# Testar o pagamento com o sandbox do Asaas

Sobe uma cópia do site no seu computador cobrando no sandbox do Asaas, com dinheiro de mentira. Serve para testar Pix,
Pix Automático ("Parcelar o presente"), boleto e cartão de crédito, com um ou dois cartões, antes de existir servidor ou
domínio.

É um projeto à parte, em <http://127.0.0.1:8081>, com um PostgreSQL só dele: o site do `docker compose up` comum
continua como está. Os e-mails são simulados, a menos que você ligue o Resend (opcional, passo 2).

> **Sempre em [sandbox.asaas.com](https://sandbox.asaas.com), nunca em www.asaas.com.** O modo de teste só fala com o
> sandbox, então uma chave de produção colada por engano é recusada. Mesmo assim, ela não deve sair do gerenciador de
> senhas.

## 1. Preparar a conta (uma vez)

1. Em **Pix > Minhas chaves**, cadastre uma **chave aleatória**. Sem ela, o QR Code não funciona.
2. Em **Integrações > Chaves de API**, gere uma chave:
   - deixe **desmarcada** a permissão de saque e **marcada** a de estornar cobranças: o site estorna o cartão sozinho e
     solta a reserva que sobra no pagamento com dois cartões;
   - se pedir código, use `000000`;
   - ela aparece uma única vez: guarde no gerenciador de senhas.

## 2. Preencher os valores (uma vez)

```bash
cp .env.sandbox.example .env.sandbox && chmod 600 .env.sandbox
```

Gere o token do webhook:

```bash
openssl rand -hex 32
```

Abra o `.env.sandbox` e cole a chave e o token, **entre as aspas simples**. O Git ignora esse arquivo.

O `.env.sandbox.example` (e o `docker-compose.sandbox.yml`) já liga `NOSSAFASE_PIX_AUTOMATIC_ENABLED=true` e
`NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS=12` para testar o Pix Automático. Em produção com `asaas`, o padrão é `false`
(o Asaas exige conta PJ aprovada com CNPJ ativo há pelo menos 6 meses).

### E-mails de verdade pelo Resend (opcional)

Por padrão, `NOSSAFASE_EMAIL_PROVIDER=mock` só registra os e-mails no log. Para testar o envio de verdade pelo
[Resend](https://resend.com), ajuste no `.env.sandbox`:

- `NOSSAFASE_EMAIL_PROVIDER=resend` e `NOSSAFASE_RESEND_API_KEY` com uma chave criada em **API Keys** no Resend;
- `NOSSAFASE_EMAIL_FROM`: o modelo traz `Nossa Fase <onboarding@resend.dev>`. **Sem domínio verificado, o remetente
  `onboarding@resend.dev` só entrega no e-mail do dono da conta do Resend** — use esse mesmo endereço ao preencher o
  pedido (e em `NOSSAFASE_COUPLE_EMAILS`), ou verifique um domínio seu e troque o remetente;
- **Open Tracking e Click Tracking (importante):** se você usar um domínio verificado no Resend, **desligue Open
  Tracking e Click Tracking** em **Domains > seu domínio > Configuration**. Ligados por padrão, eles inserem um pixel
  `<img>` de rastreamento de abertura e reescrevem os links (`/devolucao#<id>`, `/privacidade`) via
  `resend-clicks.com`, fazendo o link e o fragmento `#<order_id>` passarem por terceiros e prejudicando a entrega (como
  no Outlook). Desligue-os obrigatoriamente antes de ir para produção;
- `NOSSAFASE_COUPLE_EMAILS`: opcional, quem recebe os avisos ao casal (com vírgula entre os endereços);
- `LEGAL_CONTACT_EMAIL`: opcional, repassado à API como `NOSSAFASE_CONTACT_EMAIL` para aparecer no rodapé dos e-mails;
- `LEGAL_CONTACT_PHONE`: opcional, repassado à API como `NOSSAFASE_CONTACT_PHONE` para o link de WhatsApp do recibo;
- `NOSSAFASE_BOLETO_EMAILS_PER_DAY`: opcional, padrão `30`, limita os e-mails de boleto por dia no site inteiro (além
  do teto de 3 por endereço em 24 horas);
- `SITE_URL` (`http://127.0.0.1:8081`) é repassado à API como `NOSSAFASE_SITE_URL` para montar os links nos e-mails.

## 3. Subir

```bash
docker compose --env-file .env.sandbox up --build --detach --wait
```

Veja o endereço público do túnel. Se aparecer mais de um, vale o último:

```bash
docker compose --env-file .env.sandbox logs tunnel | grep -o 'https://.*trycloudflare.com'
```

O endereço pode levar uns 5 minutos para funcionar. Espere antes de cadastrar o webhook e não reinicie o túnel: isso cria
outro endereço e recomeça a espera. Ele está pronto quando abre no navegador com "404 Not Found".

Desse endereço, a internet só alcança a rota do webhook. O resto do site, inclusive o `/admin`, que neste modo não pede
senha, só abre no seu computador.

## 4. Cadastrar o webhook

Em **Integrações > Webhooks > Adicionar Webhook**:

| Campo | Valor |
| --- | --- |
| URL | o endereço do túnel seguido de `/api/webhooks/asaas` |
| E-mail | o seu: o Asaas avisa se a fila parar |
| Versão da API | v3 |
| Token de autenticação | o mesmo do `.env.sandbox` |
| Tipo de envio | **Sequencial** |
| Webhook ativo e fila de sincronização | ativados |

Os eventos são os oito de **Cobranças** e os sete de **Pix Automático** listados em
[`DEPLOY.md`, seção 5](DEPLOY.md#5-asaas-em-modo-de-teste):

- **Cobranças:** `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED`, `PAYMENT_OVERDUE`, `PAYMENT_DELETED`,
  `PAYMENT_REPROVED_BY_RISK_ANALYSIS`, `PAYMENT_CREDIT_CARD_CAPTURE_REFUSED`, `PAYMENT_REFUNDED` e
  `PAYMENT_CHARGEBACK_REQUESTED`.
- **Pix Automático:** `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED`,
  `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED`, `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED`,
  `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED`, `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED`,
  `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED` e `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CANCELLED`. Os
  outros podem ficar desmarcados: se chegarem, o site os ignora.

> **Marque os eventos `PIX_AUTOMATIC_...`.** Sem eles, o site ainda descobre o estado da autorização consultando o Asaas,
> mas só uns 30 minutos depois do pagamento ou do vencimento do QR Code.

Boleto e dois cartões não pedem nenhum evento a mais.

**O endereço do túnel muda sempre que ele reinicia**, inclusive quando o computador é desligado. Quando isso acontecer:

1. pegue a nova URL com o segundo comando do passo 3 (se aparecer mais de uma, vale a última) e espere ela abrir no
   navegador com "404 Not Found";
2. no painel do sandbox, vá em **Integrações > Webhooks**, abra o webhook já cadastrado, troque o campo **URL** pelo
   novo endereço seguido de `/api/webhooks/asaas`, confira se o webhook e a fila de sincronização estão ativos (reative
   a fila se tiver sido interrompida) e salve.

## 5. Testar

Use só dados fictícios, com um CPF válido de gerador e um e-mail seu.

- [ ] **Pix:** feche um pedido de R$ 5,00 ou mais. O QR Code aparece; o app do seu banco não consegue pagá-lo. No painel
      do sandbox, abra a cobrança e confirme o pagamento. A tela do site muda para pago sozinha.
- [ ] **Pix Automático ("Parcelar o presente"):** feche um pedido de R$ 10,00 ou mais escolhendo 2x a 12x no Pix
      Automático. O QR Code da 1ª parcela + autorização aparece na tela, e você pode consultar e cancelar a autorização
      pela API e pelo `/admin`. **Limitação do sandbox:** o sandbox do Asaas permite criar, consultar e cancelar
      autorizações via API, mas tem limitações para simular o pagamento do QR Code imediato da autorização até o estado
      `ACTIVE`. Para ver o presente parcelado depois de pago (1ª parcela, ativação e cancelamento no meio), use o modo
      local com `mock` (`docker compose up`), onde o Pix Automático já vem ligado.
- [ ] **Cartão aprovado:** Visa `4539 6560 4839 2220` ou Mastercard `5263 8372 5327 8275`, validade futura e CVV
      qualquer.
- [ ] **Cartão recusado:** Visa `4916 5613 5824 0741` ou Mastercard `5184 0197 4037 3151`. O site avisa e nada é cobrado.
- [ ] **Parcelado:** repita o cartão aprovado em 3x.
- [ ] **Boleto:** feche um pedido. A tela mostra a linha digitável e o vencimento. No painel do sandbox, abra a cobrança e
      use o botão de confirmar o recebimento: a tela muda para pago sozinha. De verdade, isso leva até 3 dias úteis.
- [ ] **Dois cartões:** use o Visa e o Mastercard aprovados, com R$ 5,00 ou mais em cada. O pedido espera cerca de um
      minuto e vira pago, com duas cobranças no painel. Aqui quem confirma é o site, não o webhook.
- [ ] **Dois cartões, um recusado:** use um aprovado e um recusado. O site diz qual falhou e que nada foi cobrado. No
      painel, a reserva do aprovado é desfeita em seguida.
- [ ] **Quadro dos Apoiadores:** dê um presente em `/quadro`, com um nome para o quadro, por Pix ou com o cartão
      aprovado. O nome aparece na página do pedido, no recibo e no `/admin`, e nada vai para o mural.
- [ ] **Estorno:** estorne um pedido pago pelo painel. O recado sai do mural. O do Pix só acontece depois de autorizado
      com um código, no aviso do topo do painel (`000000` no sandbox).
- [ ] **Devolução no cartão:** abra `/devolucao`, com o código e o e-mail de um pedido pago no cartão. O estorno sai
      sozinho, e o pedido vira estornado quando o aviso do Asaas chega. Repita com o de 3x e com o de dois cartões, que só
      muda depois dos dois estornos.
- [ ] **Devolução no Pix e no boleto:** o pedido aparece na aba **Devoluções** do `/admin` e só muda depois do estorno
      pelo painel. No boleto, o Asaas gera uma página para o convidado informar a conta que vai receber. No Pix
      Automático, só quando todas as parcelas pagas voltam, e então o site cancela a autorização sozinho.
- [ ] O `/admin` local mostra os pedidos com os valores do painel do Asaas.

Para consultar o banco deste teste (`\q` sai):

```bash
docker compose --env-file .env.sandbox exec postgres psql --username nossafase
```

Limites conhecidos:

- Uma reserva que o site não conseguiu soltar expira sozinha em cerca de 3 dias, sem cobrança.
- Cartão de débito não dá para testar: o Asaas não aceita dados de cartão de débito pela API (só na página de fatura
  hospedada dele), e o site não o oferece.
- As parcelas seguintes do Pix Automático são criadas pelo site 7 dias antes de cada vencimento. Com esta cópia
  desligada, nenhuma sai.
- No sandbox do Asaas, dá para criar, consultar e cancelar autorizações de Pix Automático via API, mas pagar o QR Code
  imediato para chegar a `ACTIVE` tem limitações do próprio sandbox; use o modo `mock` (`docker compose up`) para
  simular o ciclo completo. Em produção, o Pix Automático exige conta PJ aprovada (CNPJ ativo há pelo menos 6 meses),
  CNAE compatível e chave Pix ativa.

## 6. Desligar

```bash
docker compose --env-file .env.sandbox down
```

Os pedidos de teste ficam guardados. Para apagá-los também, acrescente `--volumes`. Desative o webhook no painel se for
ficar um tempo sem testar: com o site desligado, a fila acumula falhas e para.

## Problemas

| Sintoma | Causa provável |
| --- | --- |
| O pagamento sai no Asaas, mas a tela fica em pendente | Webhook com o endereço antigo do túnel (depois de reiniciar o container ou o computador). Veja **Integrações > Logs de Webhooks**, pegue a URL nova com o comando do passo 3, atualize o campo **URL** em **Integrações > Webhooks** e reative a fila se ela tiver parado |
| O endereço do túnel não abre | Normal nos primeiros 5 minutos. Se passar de 10, rode `docker compose --env-file .env.sandbox restart tunnel`, pegue o novo endereço e espere de novo |
| Ao salvar o webhook: "A url informada é inválida" | O endereço do túnel ainda não se propagou. Espere uns minutos, sem fechar o formulário, e salve de novo |
| O pagamento sai no Asaas e o aviso nem aparece nos logs | O sandbox às vezes atrasa a fila em alguns minutos. Espere: o pedido muda sozinho |
| Pedido com dois cartões parado em pendente | O site tenta de novo a cada 30 segundos. Procure `card_capture_postponed` em `docker compose --env-file .env.sandbox logs backend` |
| Webhook com erro 401 | O token do painel é diferente do que está no `.env.sandbox` |
| E-mail não chega e o log mostra `email_retry_scheduled` com `http_403` | Com `onboarding@resend.dev`, o Resend recusa qualquer destinatário diferente do e-mail do dono da conta (no pedido ou em `NOSSAFASE_COUPLE_EMAILS`); com outro remetente em `NOSSAFASE_EMAIL_FROM`, o domínio ainda não está verificado no Resend. Use o e-mail da conta do Resend ou verifique o domínio |
| Links nos e-mails passam por `resend-clicks.com` ou o Outlook acusa imagem bloqueada | **Open Tracking** ou **Click Tracking** estão ligados no domínio do Resend. Desligue ambos em **Domains > seu domínio > Configuration** |
| Pix Automático não aparece ou não chega a `ACTIVE` no sandbox | Confira `NOSSAFASE_PIX_AUTOMATIC_ENABLED=true` e total de pelo menos R$ 10,00. No sandbox do Asaas, pagar o QR Code da autorização para atingir `ACTIVE` tem limitação do próprio sandbox: teste o fluxo completo no modo `mock` (`docker compose up`) |
| "Found orphan containers" ao subir | Sobrou o container de backup de quando o banco era SQLite. Repita o comando do passo 3 com `--remove-orphans` e apague o que ficou no disco: `docker volume rm nossafase-sandbox_data nossafase-sandbox_backups`. Os pedidos de teste antigos não passam para o banco novo |
| Todo pedido dá erro ao pagar | Chave de API errada, de produção ou sem aspas simples. Veja `docker compose --env-file .env.sandbox logs backend` |
| Mudou o `.env.sandbox` e nada aconteceu | Rode de novo o comando do passo 3. Isso não muda o endereço do túnel |
