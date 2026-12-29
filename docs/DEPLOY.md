# Colocar o site no ar

Do zero ao primeiro Pix de verdade, em <https://nossafase.live>. Reserve uma tarde e siga a ordem: cada passo usa algo do
anterior. Vai publicar uma cópia em outro endereço? Troque `nossafase.live` pelo seu.

```text
convidado ──https──> Cloudflare ──túnel──> cloudflared ──> nginx ──> API ──> SQLite
                     (cache, Access)       └────────── servidor na Azure ─────────┘
```

O servidor não abre nenhuma porta para a internet além do SSH: quem chama a Cloudflare é ele.

> Menus e nomes de botões da Azure, Cloudflare, Asaas e Resend mudam. Se um nome não bater, procure o equivalente. Preços
> e limites de planos gratuitos também mudam: confira na página de cada serviço.

**Tenha em mãos:** e-mail da faculdade, conta no GitHub, conta no Asaas e um gerenciador de senhas para os segredos.
Antes de abrir a conta de produção no Asaas, pergunte a um contador se ela deve ficar no CPF de um de vocês ou no MEI: os
motivos estão em [`LGPD_COMPLIANCE.md`](LGPD_COMPLIANCE.md#8-dinheiro-mei-e-imposto-para-conferir-com-o-contador).

## Configuração do repositório

Faça uma vez, assim que o repositório existir no GitHub. Sem isto, o CI roda, mas não impede ninguém de publicar código
reprovado.

- [ ] **Visibilidade e plano.** No GitHub Free, a proteção de branch só funciona em repositório **público**. Em
      repositório privado é preciso o GitHub Pro, que vem no [Student Pack](https://education.github.com/pack).
- [ ] **Proteção da `main`**, em **Settings > Branches**: exigir pull request, exigir que as checagens passem, proibir
      `force push` e exclusão, e não permitir exceção para administradores (**Do not allow bypassing**). Se só uma pessoa
      mexe no código, deixe em zero as aprovações exigidas: o GitHub não deixa aprovar o próprio PR.
- [ ] **Checagens obrigatórias**, com estes nomes exatos. Elas só aparecem na busca depois de rodarem uma vez:
  - `Backend / qualidade`, `Backend / testes` e `Scripts`
  - `Frontend / qualidade`, `Frontend / testes`, `Frontend / build` e `E2E (docker compose + Playwright)`
  - `pip-audit`, `npm audit`, `Semgrep (OWASP)`, `gitleaks`, `Workflows e configuração` e `Trivy (imagens)`
- [ ] **Dependabot alerts** e **Dependabot security updates** ligados em **Settings > Advanced Security**. O
      `.github/dependabot.yml` só ajusta os PRs de segurança; quem os liga é esta tela.
- [ ] **Secret scanning** e **Push protection** ligados na mesma tela: o GitHub avisa se uma chave conhecida aparecer no
      histórico e barra o `push` que levaria uma nova. É gratuito em repositório público e completa o `gitleaks`, que roda
      no commit e no CI.
- [ ] **[Renovate](https://github.com/apps/renovate)** instalado só neste repositório. É ele que abre os PRs de versão nova.
- [ ] **Teste:** abra um PR com um erro de lint e confirme que o botão de merge fica bloqueado.

Renomeou um job do CI? Troque o nome aqui e na proteção: uma checagem que não existe mais bloqueia todos os PRs.

## 1. Servidor na Azure

1. Ative a [Azure for Students](https://azure.microsoft.com/free/students/) com o e-mail da faculdade. Não pede cartão.
2. Em **Cost Management > Budgets**, crie um alerta de gasto. Se o crédito acabar, a máquina para. Confira também a data
   de validade da assinatura: ela precisa passar de 29/05/2027 e, com o Pix Automático ligado, da
   [última parcela](#pix-automático-o-site-fica-no-ar-até-a-última-parcela): abril de 2028, para uma compra em 12x no
   dia da festa.
3. Abra o **Cloud Shell** (bash) e crie a máquina:

   ```bash
   az group create --name casamento --location brazilsouth
   az vm create --resource-group casamento --name nossafase --location brazilsouth \
     --image Ubuntu2404 --size Standard_B2ats_v2 --os-disk-size-gb 64 \
     --admin-username noivos --generate-ssh-keys --public-ip-sku Standard
   ```

   Se o tamanho não estiver disponível, liste outros com
   `az vm list-skus --location brazilsouth --size Standard_B --output table`. Baixe a chave `~/.ssh/id_rsa` do Cloud
   Shell para o seu computador e guarde com cuidado.
4. Em **nossafase > Networking**, edite a regra da porta 22 e troque a origem por **My IP address**. Não crie regra para
   80 nem 443. Se um dia o SSH parar de responder, o IP da sua internet mudou: atualize a regra.
5. Entre com `ssh noivos@IP_DA_MAQUINA` e crie memória de troca, porque construir o site usa mais do que a máquina tem:

   ```bash
   sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```

6. Instale o Docker Engine e o plugin Compose pelo
   [guia oficial do Ubuntu](https://docs.docker.com/engine/install/ubuntu/). Depois rode `sudo usermod -aG docker noivos`,
   saia e entre de novo. `docker compose version` precisa responder.
7. Baixe o projeto. Se o repositório for público:

   ```bash
   git clone https://github.com/the-john-anderson/nossa-fase.git
   ```

   Se for privado, crie antes uma
   [deploy key](https://docs.github.com/authentication/connecting-to-github-with-ssh/managing-deploy-keys) só de leitura e
   use o endereço SSH:

   ```bash
   git clone git@github.com:the-john-anderson/nossa-fase.git
   ```

   Nos dois casos, crie o `.env`:

   ```bash
   cd nossa-fase
   cp .env.example .env && chmod 600 .env
   ```

O `.env` é preenchido ao longo dos próximos passos. **Mantenha as aspas simples**: a chave do Asaas começa com `$` e, sem
elas, chega errada ao site. Já gere os dois segredos aleatórios, um para cada variável:

```bash
openssl rand -hex 32   # NOSSAFASE_IDEMPOTENCY_SECRET
openssl rand -hex 32   # NOSSAFASE_ASAAS_WEBHOOK_TOKEN
```

## 2. Domínio

1. Registre o `nossafase.live`. O [GitHub Student Pack](https://education.github.com/pack) tem ofertas de domínio grátis
   por um ano: veja se alguma aceita `.live`. Confira se o ano cobre o casamento (e, com o Pix Automático ligado, a última
   parcela) e desligue a renovação automática se não quiser pagar depois.
2. Crie uma conta gratuita na [Cloudflare](https://dash.cloudflare.com), ative a verificação em duas etapas e adicione o
   domínio.
3. No site onde o domínio foi registrado, troque os **nameservers** pelos dois que a Cloudflare mostrar. A ativação pode
   levar algumas horas.
4. No `.env`: `SITE_URL='https://nossafase.live'`, sem barra no final.
5. Ainda no `.env`, diga quem responde pelos dados pessoais. Os valores aparecem em `/privacidade` e `/termos`, e sem
   os dois obrigatórios o Compose não sobe. Os opcionais em branco ficam com o padrão de `frontend/angular.json`:
   - `LEGAL_CONTROLLER_NAME`: nome completo de quem responde, ou a razão social;
   - `LEGAL_CONTACT_EMAIL`: o e-mail que recebe pedidos sobre dados pessoais e estorno. Precisa ser uma caixa de entrada
     que vocês leem, porque o Resend só envia. Há 15 dias para responder;
   - `LEGAL_CONTACT_PHONE`: opcional, celular com DDD que atende no WhatsApp, como `(21) 91234-5678`;
   - `LEGAL_CONTROLLER_DOCUMENT`: opcional, só CNPJ. Fica público no site: nunca coloque CPF.

`SITE_URL`, `LEGAL_CONTACT_EMAIL` e `LEGAL_CONTACT_PHONE` vão também para o recibo que o convidado recebe: o Compose os
repassa à API como `NOSSAFASE_SITE_URL`, `NOSSAFASE_CONTACT_EMAIL` e `NOSSAFASE_CONTACT_PHONE`. Não é preciso criar essas
três no `.env`. O recibo não usa o padrão de `frontend/angular.json`: com `LEGAL_CONTACT_PHONE` em branco, ele sai só com
o e-mail.

## 3. Cloudflare

### Túnel

1. Em **Networking > Tunnels**, crie um túnel chamado `nossafase`.
2. Copie só o token do comando de instalação (o texto longo que começa com `eyJ`) para `CLOUDFLARE_TUNNEL_TOKEN`. Não rode
   o comando: o Compose já faz isso. O túnel aparece como desconectado até o passo 6.
3. Na aba **Routes** do túnel, use **Add route > Published application**: domínio `nossafase.live`, sem subdomínio e sem
   path, **Service URL** `http://frontend:8080`. O registro de DNS é criado sozinho.

### Access: a tranca do `/admin`

O painel tem nome completo e e-mail dos convidados. A tela e a API precisam da tranca, **na mesma aplicação**, porque o
site confere um único código AUD.

1. Em **Zero Trust > Access controls > Applications**, crie uma aplicação **Self-hosted** chamada `Nossa Fase admin`.
2. Adicione **dois** endereços públicos: `nossafase.live` com path `admin*` e `nossafase.live` com path `api/admin*`.
   Não use `admin/*`: a barra deixaria o próprio `/admin` de fora.
3. Crie uma política **Allow** com a regra **Emails** e só os e-mails de vocês dois. O login por código no e-mail (One-time
   PIN) já basta. Sessão de 24 horas é um bom valor.
4. Preencha o `.env`:
   - `NOSSAFASE_CF_ACCESS_AUD`: o **Application Audience (AUD) Tag** da aplicação;
   - `NOSSAFASE_CF_ACCESS_TEAM_DOMAIN`: `https://SEU-TIME.cloudflareaccess.com`, em minúsculas e sem barra no final (o nome
     do time está nas configurações do Zero Trust);
   - `NOSSAFASE_ADMIN_EMAILS`: os mesmos e-mails da política, com vírgula entre eles.
5. Feche o cookie de login (`CF_Authorization`), que vem aberto por padrão. Na aplicação, em **Edit > Advanced settings >
   Cookie settings**:
   - **HttpOnly:** ligado. Impede que um script na página leia o cookie; o site não precisa lê-lo.
   - **SameSite:** `Lax`. Outros sites não conseguem usar o login de vocês em chamadas escondidas. Não use `Strict`: a
     Cloudflare avisa que ele pode causar redirecionamentos demais (`ERR_TOO_MANY_REDIRECTS`).
   - **Cookie Path:** desligado. A tela fica em `/admin` e a API em `/api/admin`, e as duas usam o mesmo login.

Não proteja `/api/*` inteiro: o checkout e o webhook do Asaas parariam.

### Cache e segurança

1. Em **Caching > Cache Rules**, crie nesta ordem:

   | Nome | Quando | Ação |
   | --- | --- | --- |
   | API nunca | URI Path *starts with* `/api` | **Bypass cache** |
   | Admin nunca | URI Path *starts with* `/admin` | **Bypass cache** |
   | Mídia | URI Path *starts with* `/assets/` | **Eligible for cache**, respeitando o TTL da origem |

   Nunca use "Cache Everything" no site todo: pedidos de um convidado poderiam aparecer para outro.
2. Em **SSL/TLS**:
   - **Overview:** modo **Full (strict)**. O trecho entre a Cloudflare e o servidor já vai criptografado pelo túnel em
     qualquer modo, mas este é o único que nunca aceita uma origem sem certificado válido, caso um dia o site saia do
     túnel.
   - **Edge Certificates:** ligue **Always Use HTTPS**, **TLS 1.3** e versão mínima do TLS **1.2**.

   É a Cloudflare que leva quem digita `http://` para `https://`: o nginx fica atrás do túnel, só fala HTTP dentro do
   servidor e não tem como redirecionar sem risco de laço. A partir da primeira visita, o cabeçalho HSTS do site faz o
   navegador ir direto para HTTPS por um ano. Ele vale também para os **subdomínios** do endereço do site: se usar o domínio
   principal, todo subdomínio dele precisa ter HTTPS.
3. **Desligue** o que altera as páginas no caminho, porque atrapalha o site ou é barrado pela política de segurança dele
   (CSP): **Rocket Loader**, **Email Address Obfuscation** e a instalação automática do **Web Analytics**. O segundo já
   vem ligado e esconderia o e-mail de contato de `/privacidade` e `/termos`. O terceiro mediria a audiência, o que a
   Política de Privacidade diz que o site não faz.
4. Deixe o **Bot Fight Mode** desligado: ele pode barrar o webhook do Asaas.

## 4. Resend (e-mails)

1. Crie a conta no [Resend](https://resend.com) e adicione o domínio em **Domains**.
2. Copie os registros DNS mostrados (SPF, DKIM e, se houver, MX) para **DNS** na Cloudflare, todos como **DNS only**
   (nuvem cinza). Espere o status **Verified**.
3. Crie também um registro TXT `_dmarc` com `v=DMARC1; p=none;`, que ajuda a não cair no spam.
4. **Desligue Open Tracking e Click Tracking** nas configurações do domínio (**Domains > seu domínio > Configuration**),
   antes de ir para produção. Por padrão, o Resend injeta um pixel `<img>` invisível de rastreamento de abertura e
   reescreve os links dos e-mails (`/devolucao#<id>`, `/privacidade`) via `resend-clicks.com`. Desligar os dois evita
   rastreadores de abertura, impede que o `#<order_id>` de `/devolucao` e os links passem por terceiros e melhora a
   entrega na caixa de entrada (em especial no Outlook).
5. Em **API Keys**, crie uma chave com permissão **Sending access** só para esse domínio.
6. No `.env`: `NOSSAFASE_RESEND_API_KEY`, `NOSSAFASE_EMAIL_FROM` (um endereço do domínio verificado, sozinho ou como
   `Nome <endereço>`; o modelo já traz `lojinha@nossafase.live`), `NOSSAFASE_COUPLE_EMAILS` (quem recebe o aviso de
   presente) e, opcionalmente, `NOSSAFASE_BOLETO_EMAILS_PER_DAY` (limite diário de e-mails de boleto no site inteiro; o
   padrão é `30`, para não esgotar a cota do Resend e deixar espaço para os recibos — acima dele o código continua na
   tela do pedido e o log registra `boleto_email_capped`).

## 5. Asaas em modo de teste

O sandbox é outra conta, com dinheiro de mentira. Teste tudo nele antes. Para testar no seu computador, sem servidor nem
domínio, siga [`SANDBOX.md`](SANDBOX.md).

1. Crie a conta em [sandbox.asaas.com](https://sandbox.asaas.com), cadastre uma **chave Pix** nela e gere uma chave de API
   em **Integrações**. A chave de API aparece uma única vez: guarde no gerenciador de senhas.
2. No `.env`: `NOSSAFASE_ASAAS_BASE_URL='https://api-sandbox.asaas.com'` (sem `/v3`) e
   `NOSSAFASE_ASAAS_API_KEY='$aact_...'`.
3. Suba o site (passo 6) e volte para criar o webhook em **Integrações > Webhooks**:

   | Campo | Valor |
   | --- | --- |
   | URL | `https://nossafase.live/api/webhooks/asaas` |
   | E-mail | o de vocês: o Asaas avisa se a fila parar |
   | Versão da API | v3 |
   | Token de autenticação | o mesmo de `NOSSAFASE_ASAAS_WEBHOOK_TOKEN` |
   | Tipo de envio | **Sequencial** |
   | Webhook ativo | sim |
   | Fila de sincronização | ativada (não interrompida) |

   Eventos, todos de **Cobranças**: `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED`, `PAYMENT_OVERDUE`, `PAYMENT_DELETED`,
   `PAYMENT_REPROVED_BY_RISK_ANALYSIS`, `PAYMENT_CREDIT_CARD_CAPTURE_REFUSED`, `PAYMENT_REFUNDED` e
   `PAYMENT_CHARGEBACK_REQUESTED`.

   Se for habilitar o **Pix Automático**, marque também estes sete, de **Pix Automático**:
   `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED`, `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED`,
   `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED`, `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED`,
   `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED`, `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED` e
   `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CANCELLED`. Os outros da lista, como os terminados em `_CREATED`, não
   são necessários: se chegarem, o site os ignora.

   > **Não esqueçam os eventos `PIX_AUTOMATIC_...`.** Sem eles, o site ainda descobre o estado da autorização, porque a
   > consulta no Asaas, mas com atraso: só 30 minutos depois do pagamento ou do vencimento do QR Code. Depois de ativa,
   > ele só volta a consultar se o Asaas recusar uma parcela: sem os eventos, o cancelamento feito pelo convidado e a
   > recusa do banco podem levar semanas para aparecer.

   Boleto e dois cartões usam só a lista de **Cobranças**: `PAYMENT_OVERDUE` avisa que o boleto venceu, assim como faz
   com o Pix. `PAYMENT_AUTHORIZED`, o aviso de valor reservado no cartão, não é preciso: o site consulta a reserva
   sozinho e ignora esse evento se ele chegar.

**Sem webhook não há confirmação.** No Pix, no boleto e em um cartão, o pedido só vira pago quando o Asaas avisa. Há duas
exceções: com dois cartões, é o site que cobra e confirma; no Pix Automático, se o aviso faltar, o site consulta a
autorização e confirma a 1ª parcela com atraso, mas as seguintes dependem do aviso. As devoluções dependem dele em todas
as formas. Se o site ficar fora do ar, os avisos se acumulam. Depois de 15 falhas seguidas o Asaas interrompe a fila e
manda um e-mail: reative-a nessa mesma tela em até 14 dias, porque avisos mais velhos que isso são apagados.

**Split (opcional).** Para mandar parte de cada presente direto para outra conta Asaas, use o `walletId` dela, em
percentual ou em valor fixo (`fixedValue`, o total por pedido: no parcelado, o Asaas o divide entre as parcelas):

```dotenv
NOSSAFASE_ASAAS_SPLIT='[{"walletId":"ID-DA-CARTEIRA","percentualValue":50}]'
```

Com `fixedValue`, o site deixa de oferecer o pagamento com dois cartões: são duas cobranças, e o repasse sairia em dobro.
Com qualquer split configurado (`NOSSAFASE_ASAAS_SPLIT` não vazio), o **Pix Automático é desligado automaticamente**,
porque o Asaas proíbe split no QR Code imediato da autorização.

**Formas de pagamento.** O site oferece Pix, boleto, um cartão de crédito e dois cartões de crédito sem nada a ligar no
`.env`, e opcionalmente **Pix Automático ("Parcelar o presente")**. Regras e limites conhecidos:

- **Pix Automático:** permite parcelar o presente em **2 a 12 parcelas mensais sem juros** sem cartão de crédito, tudo
  dentro do site (Jornada 3 do Asaas: um único QR Code cobra a 1ª parcela na hora — levando eventual resto de centavos —
  e autoriza os débitos mensais automáticos seguintes, com valor fixo; mínimo de R$ 5,00 por parcela, disponível a partir
  de R$ 10,00). Controlado por `NOSSAFASE_PIX_AUTOMATIC_ENABLED` (padrão `false` com `asaas` e `true` com `mock`) e
  `NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS` (padrão `12`, faixa `2..12`); desliga-se sozinho se `NOSSAFASE_ASAAS_SPLIT`
  estiver definido. Em produção, o Asaas exige **conta PJ aprovada (CNPJ ativo há pelo menos 6 meses)**, CNAE compatível
  e chave Pix ativa — contas PF não são elegíveis.
  - **Quem cobra as parcelas `2..N` é o site**, e não o Asaas: ele cria cada uma 7 dias antes do vencimento. Por isso
    [precisa ficar no ar até a última](#pix-automático-o-site-fica-no-ar-até-a-última-parcela).
  - **Se o Asaas não aceitar criar uma parcela**, o site tenta de novo sozinho, com intervalo que cresce de 5 minutos a 6
    horas. Se a recusa continuar a menos de 2 dias do vencimento, ele desiste dessa parcela, marca como recusada e avisa
    vocês por e-mail.
  - **Se o débito falhar** (o banco recusou, a parcela venceu sem pagamento ou o convidado cancelou só aquele débito), vocês
    também recebem um e-mail. O site não cobra essa parcela de novo; as seguintes continuam. Pode chegar mais de um aviso
    do mesmo pedido, um por problema novo. Se quiserem receber a parcela que faltou, combinem direto com o convidado.
  - **Cancelar:** o convidado cancela os débitos futuros quando quiser no app do banco, e vocês, no `/admin`. As parcelas
    já pagas valem, e o convidado é avisado por e-mail.
- **Cartão de débito** não é oferecido dentro do site. O Asaas não aceita dados de cartão de débito pela API — apenas na
  página de fatura hospedada dele.
- **Boleto:** vence em 3 dias (no fim de semana, na segunda-feira) e leva até 3 dias úteis para ser confirmado depois de
  pago. O banco o aceita até 5 dias úteis depois do vencimento; se isso acontecer, o pedido vencido vira pago.
- **Dois cartões:** o site reserva os dois valores e só cobra se os dois bancos aprovarem. A reserva que sobra de uma
  tentativa sem sucesso é solta em até 15 minutos. Se o Asaas não responder ou o site reiniciar antes disso, ela expira
  sozinha em cerca de 3 dias, sem cobrança, mas até lá ocupa o limite do cartão.
- **Devolução:** no cartão, com um ou dois, é automática. No Pix, vocês decidem e estornam pelo painel do Asaas. No Pix
  Automático, estornem no painel do Asaas cada parcela já paga (com confirmação por código). Quando todas voltarem, o
  pedido vira estornado e o site cancela sozinho a autorização no Asaas, tentando até conseguir. Se houver parcela para
  vencer enquanto isso, cancelem antes no `/admin`, para ela não sair. Uma parcela debitada mesmo assim aparece como paga
  no `/admin`, e vocês recebem um aviso para estorná-la também. No boleto: peçam o estorno no painel do Asaas. Ele gera
  uma página em que o convidado informa a conta. Confiram se o convidado recebeu o link; se não, mandem vocês.

## 6. Subir

```bash
docker compose config --quiet    # reclama se faltar algo no .env
docker compose up --detach --build --wait
docker compose ps                # todos "healthy"
```

A primeira construção demora vários minutos. O `COMPOSE_FILE` do `.env` já escolhe a camada de produção. A API confere a
configuração ao iniciar e se recusa a subir com pagamento simulado ou segredo curto; o motivo fica em
`docker compose logs backend`.

Confira:

- [ ] `https://nossafase.live` abre, com a prévia certa ao colar o link no WhatsApp.
- [ ] `https://nossafase.live/privacidade` e `https://nossafase.live/termos` mostram o nome e o e-mail certos, sem aviso
      de preenchimento. Mande uma mensagem para esse e-mail e confirme que ela chega.
- [ ] Numa janela anônima, `https://nossafase.live/admin` **e** `https://nossafase.live/api/admin/summary` pedem o login
      da Cloudflare. Se qualquer um dos dois abrir direto, pare e refaça o Access.
- [ ] Depois do login, o `/admin` carrega os pedidos. Nas ferramentas do navegador (F12), em **Application > Cookies** (no
      Firefox, **Armazenamento > Cookies**), o `CF_Authorization` do site aparece com `HttpOnly` marcado e `SameSite` `Lax`.
- [ ] Um pedido por Pix no sandbox, com o pagamento confirmado pelo painel do Asaas, muda a tela para pago sozinha,
      publica o recado e envia os dois e-mails. O recibo traz o contato e o link da Política de Privacidade, com links
      diretos para `https://nossafase.live/...` (sem passar por `resend-clicks.com` e sem pixel de abertura — confirme
      que **Open Tracking** e **Click Tracking** estão desligados no Resend).
- [ ] Um pedido com
      [cartão de teste](https://docs.asaas.com/docs/testando-pagamento-com-cart%C3%A3o-de-cr%C3%A9dito) é aprovado.
- [ ] Um pedido por boleto mostra a linha digitável e a manda por e-mail. Confirme o recebimento pelo painel do sandbox:
      o pedido vira pago.
- [ ] Um pedido com dois cartões de teste diferentes vira pago em cerca de um minuto, com duas cobranças no Asaas.

## 7. Virar para produção

1. Na conta Asaas de verdade, no CPF ou no CNPJ que o contador indicou, termine a aprovação do cadastro, ative a
   verificação em duas etapas e cadastre uma **chave Pix**. Sem ela, o QR Code não é gerado. Se quiserem oferecer o
   **Pix Automático**, a conta precisa ser **PJ aprovada com CNPJ ativo há pelo menos 6 meses**, CNAE compatível e chave
   Pix ativa (conta PF não é elegível); caso contrário, mantenham `NOSSAFASE_PIX_AUTOMATIC_ENABLED='false'` (padrão).
   Antes de ligar, leiam até quando [o site precisa ficar no ar](#pix-automático-o-site-fica-no-ar-até-a-última-parcela).
2. Confira em **Minha conta > Taxas** o que é descontado de Pix, Pix Automático, boleto e cartão: as taxas são de vocês,
   não do convidado. O pagamento com dois cartões são duas cobranças, e no Pix Automático cada parcela gera uma cobrança
   Pix mensal. O site oferece até 21x sem juros em Visa e Mastercard e até 12x nas outras bandeiras; se a taxa das
   parcelas longas pesar, baixe o máximo no `.env`, por exemplo `NOSSAFASE_PAYMENT_MAX_INSTALLMENTS='12'`. Para o Pix
   Automático (em conta PJ elegível e sem `NOSSAFASE_ASAAS_SPLIT`), defina `NOSSAFASE_PIX_AUTOMATIC_ENABLED='true'` e,
   se quiser limitar as parcelas mensais, `NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS` (de `2` a `12`, padrão `12`).
3. Gere uma chave de API de produção, com a permissão de **estornar cobranças** (`PAYMENT_REFUND:WRITE`) e sem a de saque.
   Sem a de estornar, o site também não solta a reserva que sobra no pagamento com dois cartões. Crie o webhook de novo,
   igual ao do passo 5 (com os sete eventos `PIX_AUTOMATIC_...` se usar Pix Automático), com um **token novo**.
4. No Resend, confirme que **Open Tracking** e **Click Tracking** estão **desligados** no domínio de produção.
5. No `.env`, troque `NOSSAFASE_ASAAS_BASE_URL` por `https://api.asaas.com` e atualize a chave, o token e, se usar, o split
   (as carteiras do sandbox não valem aqui).
6. Apague os pedidos de teste. Isto remove o banco, **sem volta**. Os backups ficam em outro volume; os feitos até aqui
   são de teste, não os restaure depois:

   ```bash
   docker compose down
   docker volume rm nossafase_data
   docker compose up --detach --build --wait
   ```

7. **Primeiro teste de verdade:** com o celular de um de vocês, escolha um item, digite R$ 5,00, escreva um Recado Comum
   (mais R$ 1,00) e pague o Pix. Confira a tela de sucesso, o mural, os dois e-mails (links diretos, sem rastreador), o
   `/admin` e o extrato do Asaas.
8. Peça a devolução em `/devolucao`, com o código do recibo. Ela aparece na aba **Devoluções** do `/admin`. Estorne o
   pagamento pelo painel do Asaas e autorize com o código. Em instantes o recado sai do mural, o pedido aparece como
   estornado e chega o e-mail de devolução concluída.
9. No `/admin`, abra os detalhes desse pedido e use **Apagar dados pessoais**. É o que vocês farão se um convidado pedir.
10. Percorra a lista "Antes de ir ao ar" de [`LGPD_COMPLIANCE.md`](LGPD_COMPLIANCE.md#9-listas-de-conferência). Só então
    mande o link para a família.

O Asaas desabilita uma chave de API que passa **3 meses sem uso**. Se o site ficar muito tempo parado antes da divulgação,
faça outro Pix pequeno de vez em quando.

## 8. Backup

O container `backup` copia o banco ao iniciar e depois uma vez por dia, e guarda 30 dias. Isso protege de erro, não da
perda do servidor: **copie para fora toda semana**, e todo dia perto da festa. O arquivo tem nome e e-mail de quem
presenteou, então a cópia já sai criptografada com uma senha que o `gpg` pede (guarde-a no gerenciador). No seu computador,
que pode ser Linux, Mac com `gnupg` instalado ou Windows com o Git Bash:

```bash
copia="nossafase-$(date +%F).db.gz.gpg"
ssh noivos@IP_DA_MAQUINA \
  'cd nossa-fase && docker compose exec -T backup sh -c "cat \$(ls -1 /backups/nossafase-*.db.gz | tail -n 1)"' \
  | gpg --symmetric --cipher-algo AES256 --output "$copia"
gpg --decrypt "$copia" | gzip -t && ls -lh "$copia"
```

**Apague as cópias com mais de 30 dias**, também da nuvem e da lixeira: é o prazo que a Política de Privacidade promete.

Para fazer um backup agora: `docker compose exec -e BACKUP_INTERVAL_SECONDS=0 backup sqlite_backup.sh`.

### Restaurar

Treine uma vez antes de divulgar o site.

```bash
docker compose stop backend backup
docker compose run --rm --no-deps backup sh
```

Dentro do container, com o nome do backup escolhido:

```sh
ls -1 /backups
arquivo=/backups/nossafase-AAAAMMDDTHHMMSSZ.db.gz
rm -f /data/restaurado.db
gzip -t "$arquivo" && gzip -dc "$arquivo" > /data/restaurado.db \
  && sqlite3 /data/restaurado.db 'PRAGMA integrity_check; SELECT count(*) FROM orders;'
```

A resposta precisa ser `ok` e, na linha de baixo, um número de pedidos que faça sentido. **Qualquer outra coisa, pare**:
saia com `exit` e suba o site como estava. Deu certo? Troque o banco, ainda dentro do container:

```sh
antes="/data/antes-$(date +%s)"
test -s /data/restaurado.db && mkdir "$antes" && mv /data/nossafase.db* "$antes"/ \
  && mv /data/restaurado.db /data/nossafase.db
exit
```

E de volta ao servidor: `docker compose up --detach --wait`. O `mv` com `*` é importante: os arquivos `-wal` e `-shm`
antigos, junto do banco restaurado, o corromperiam.

Pedidos feitos depois do backup somem, e os pagos ou estornados depois dele voltam ao estado antigo: o Asaas já entregou
esses avisos e não os repete sozinho. Compare os pendentes e os pagos do `/admin` com o extrato do Asaas.

**O backup também traz de volta o que foi apagado depois dele.** Com o site no ar e conferido:

1. Apague de novo, no `/admin`, os dados de cada pedido da
   [lista de exclusões](LGPD_COMPLIANCE.md#lista-de-exclusões). Se o prazo de 25/11/2027 já passou, repita o passo 11.
2. Oculte de novo, na aba **Mural**, os recados que vocês tinham ocultado.
3. Remova o banco antigo, que ficou guardado com os dados de todos:

   ```bash
   docker compose exec -T backup sh -c 'rm -rf /data/antes-*'
   ```

Se o backup está só no seu computador, mande-o antes para o servidor:

```bash
gpg --decrypt nossafase-2027-05-01.db.gz.gpg | ssh noivos@IP_DA_MAQUINA 'cd nossa-fase \
  && docker compose run --rm --no-deps -T backup sh -c "cat > /backups/nossafase-19700101T000000Z.db.gz"'
```

Depois de restaurar, apague essa cópia do servidor, porque ali ela duraria mais 30 dias:
`docker compose exec -T backup rm /backups/nossafase-19700101T000000Z.db.gz`.

## 9. Atualizar e voltar atrás

Só atualize com o CI verde, e evite a semana do casamento.

```bash
cd nossa-fase
docker compose exec -e BACKUP_INTERVAL_SECONDS=0 backup sqlite_backup.sh
git rev-parse --short HEAD          # anote: é para onde voltar
git pull --ff-only
docker compose build --no-cache
docker compose up --detach --wait
docker image prune --force
```

O `--no-cache` é necessário: sem ele, as correções de segurança do Alpine ficam congeladas no cache, e o CI aprova
imagens mais novas que as do servidor.

O site fica alguns segundos fora do ar. Se algo quebrar, volte ao commit anotado:

```bash
git switch --detach COMMIT_ANOTADO
docker compose up --detach --build --wait
```

Se a versão nova tiver mudado o formato do banco, restaure também o backup feito antes. Para sair do modo "detached"
depois: `git switch main`.

Trocou artes? Em **Caching > Configuration**, na Cloudflare, use **Purge Everything**.

Uma vez por mês, mesmo sem versão nova, reconstrua as imagens para receber as correções de segurança, limpe o cache antigo
e reinicie, porque algumas correções do Ubuntu, que ele instala sozinho, só valem depois disso. O site volta sozinho.

```bash
docker compose build --no-cache
docker compose up --detach --wait
docker image prune --force
docker builder prune --force --filter until=168h
sudo reboot
```

## 10. Quando algo der errado

| Sintoma | Onde olhar |
| --- | --- |
| Site fora do ar (erro 1033 ou 502 da Cloudflare) | `docker compose ps` e `docker compose logs --tail 50 cloudflared` |
| "Serviço indisponível" | `docker compose logs --tail 100 backend` |
| Pix pago, tela parada em pendente | Fila de webhooks no Asaas. Interrompida? Reative: os avisos guardados chegam e o pedido confirma |
| Boleto pago, tela parada em pendente | O banco leva até 3 dias úteis para confirmar. Passou disso, veja a fila de webhooks, como no Pix |
| Pedido com dois cartões parado em pendente | O normal é cerca de um minuto. O site tenta de novo a cada 30 segundos: procure `card_capture_postponed` em `docker compose logs backend`. Ele também espera quando o Asaas põe a compra em análise de risco |
| Pedido com dois cartões "recusado" depois de aprovado | Um dos bancos recusou a hora de cobrar (`card_capture_undone` no log), e o site devolveu a parte do outro. O convidado recebe um e-mail dizendo que nada ficou cobrado |
| Só um dos dois cartões foi estornado ou contestado | O pedido continua pago até o dinheiro dos dois voltar. O log mostra `one_card_returned` com `position` (`1` ou `2`, dizendo qual cartão voltou). Decidam no painel do Asaas o que fazer com o outro |
| Webhook com erro 401 | O token no Asaas é diferente de `NOSSAFASE_ASAAS_WEBHOOK_TOKEN` |
| Webhook com erro 403 | A Cloudflare barrou. Veja **Security > Events** e [libere os IPs do Asaas](https://docs.asaas.com/docs/bloqueio-do-firewall-na-cloudflare) |
| E-mails não chegam | O domínio no Resend está **Verified**? Olhe também **Emails** no painel. O plano gratuito tem cota por dia, e cada destinatário conta. O site tenta de novo por 3 dias, com intervalos de até 1 hora; depois desiste e registra `email_failed` em `docker compose logs backend`. Se só o e-mail do boleto não saiu, procure `boleto_email_capped`: acima do teto diário (`NOSSAFASE_BOLETO_EMAILS_PER_DAY`, padrão 30, ou 3 por endereço em 24h), o código fica só na tela |
| Links nos e-mails passam por `resend-clicks.com` ou o Outlook acusa imagem bloqueada | **Open Tracking** ou **Click Tracking** estão ligados no domínio do Resend. Desligue ambos em **Domains > seu domínio > Configuration** |
| Pix Automático não aparece no checkout | Confira `NOSSAFASE_PIX_AUTOMATIC_ENABLED=true`, se `NOSSAFASE_ASAAS_SPLIT` está vazio (split desliga o Pix Automático), se o total é de pelo menos R$ 10,00 e se a conta de produção é PJ elegível (CNPJ ativo há >= 6 meses, CNAE compatível, chave Pix ativa) |
| Aviso de Pix Automático interrompido ou parcela recusada | O banco recusou a autorização depois da 1ª parcela, o convidado cancelou no app do banco, o débito de uma parcela falhou ou o Asaas não aceitou criá-la. As parcelas já pagas valem; vejam no `/admin` qual falhou e quanto já entrou. O site não cobra de novo a que falhou |
| Pix Automático pago, mas "aguardando ativação" ou pendente | Os eventos `PIX_AUTOMATIC_...` estão marcados no webhook? Sem eles o site consulta o Asaas sozinho, mas só depois de 30 minutos |
| Parcela do Pix Automático não foi criada 7 dias antes | O site estava no ar? Ele tenta de novo sozinho: procure `pix_auto_installment` em `docker compose logs backend`. A 2 dias do vencimento, ele desiste e avisa por e-mail |
| Cartão "em pausa", Pix normal | Muitos cartões recusados em pouco tempo, provavelmente alguém testando cartões roubados: procure `card_brake_tripped` em `docker compose logs backend`. Volta sozinho em até 10 minutos depois que as recusas param. Uma rede sozinha para antes do site inteiro: se só um convidado reclama, é ela. Para mudar o limite, acrescente `NOSSAFASE_RATE_LIMIT_CARD_DECLINES` ao `backend` em `docker-compose.prod.yml` |
| "O site não conseguiu criá-la no Asaas" no e-mail | O vencimento de uma parcela do Pix Automático chegou e o Asaas não respondeu ao site. O mais comum é a chave de API desabilitada ou trocada: procurem `asaas_request_failed` em `docker compose logs backend` (`401` ou `403` quer dizer chave). Troquem a chave e subam o site; ele tenta de novo sozinho em até 6 horas |
| "O estorno precisa de vocês" no e-mail | O estorno automático do cartão não foi concluído. Abram a cobrança no Asaas pelo código que está na aba **Devoluções**; com dois cartões são dois códigos, e um deles pode já ter sido estornado. Se ela já aparece estornada, não façam nada. Se não, confiram o saldo da conta e estornem por lá. O motivo está em `refund_needs_the_couple`, em `docker compose logs backend`; `401` ou `403` quer dizer chave de API sem a permissão de estornar |
| Total do `/admin` diferente do Asaas | Vale o extrato do Asaas. Os totais do site são brutos: não descontam taxas nem estorno **parcial**. No Pix Automático, o `/admin` separa o total prometido do que já entrou. E um pedido contestado no cartão fica como estornado mesmo que vocês ganhem a contestação (o log mostra `paid_event_after_refund`) |
| `/admin` pede login e depois dá erro de acesso | `NOSSAFASE_CF_ACCESS_AUD`, `NOSSAFASE_CF_ACCESS_TEAM_DOMAIN` ou `NOSSAFASE_ADMIN_EMAILS` |
| `backup` como *unhealthy* | `docker compose logs --tail 50 backup`. "Espaço insuficiente" quer dizer disco quase cheio: libere espaço antes que o site pare de gravar |
| Convidados na mesma rede veem "muitas tentativas" | Na festa, todos saem pelo mesmo IP do Wi-Fi. Aumente `NOSSAFASE_RATE_LIMIT_ORDERS` (e `NOSSAFASE_RATE_LIMIT_REFUNDS`, se for na devolução) no `backend` em `docker-compose.prod.yml` antes do evento |

Mudou o `.env`? Rode `docker compose up --detach` de novo: um `restart` não relê o arquivo. Se mudou `SITE_URL` ou algum
`LEGAL_...`, acrescente `--build`, porque esses valores são gravados nas páginas durante a construção.

**Vazou uma chave?** Revogue-a no painel do serviço primeiro, gere outra, troque no `.env` e suba de novo. Se dados de
convidados podem ter sido expostos, siga também o
[plano de incidentes](LGPD_COMPLIANCE.md#7-se-houver-um-incidente-de-segurança): há prazo para avisar.

## 11. Apagar os dados e encerrar

`/privacidade` promete que os dados pessoais saem do site em **25/11/2027**, 180 dias depois da festa. Nada faz isso
sozinho: coloquem um lembrete na agenda dos dois. O `scripts/lgpd_purge.py` apaga nome, e-mail, apelido, recado e o
resto do que identifica alguém, e deixa presentes, valores e datas. Com o site no ar, no servidor:

```bash
cd nossa-fase
# 1. Simula: só conta, sem mudar nada. Funciona em qualquer data
docker compose exec -T backend python - --dry-run < scripts/lgpd_purge.py
# 2. Apaga. Antes do prazo, recusa
docker compose exec -T backend python - < scripts/lgpd_purge.py
# 3. Os backups antigos ainda têm os dados: remove todos e faz um novo, já limpo
docker compose exec -T backup sh -c 'rm -f /backups/nossafase-*.db.gz'
docker compose exec -e BACKUP_INTERVAL_SECONDS=0 backup sqlite_backup.sh
```

**Com o Pix Automático em andamento, o expurgo não atrapalha as cobranças.** De um pedido pago, com a autorização ativa e
parcela ainda por criar, fica só o código do cliente no Asaas, que não identifica ninguém fora de lá. O site o apaga
sozinho depois de criar a última parcela, e rodar o script de novo também o apaga.

O passo 2 não tem volta. A saída só traz contagens: guardem-na como registro. Se ela avisar que sobraram pedidos à
espera de pagamento, rodem de novo quando eles vencerem; o passo 3 fica para depois disso.

Falta o que o script não alcança: as cópias no computador e na nuvem, uma pasta `antes-*` de alguma restauração (seção
8) e os avisos de presente na caixa de e-mail de vocês. A Política promete que tudo isso também sai.

**Um convidado pediu antes?** Use o botão **Apagar dados pessoais** nos detalhes do pedido, no `/admin`. Com o painel
fora do ar, o script faz o mesmo:

```bash
docker compose exec -T backend python - --order CODIGO-DO-PEDIDO < scripts/lgpd_purge.py
```

### Pix Automático: o site fica no ar até a última parcela

> **Desligar o site interrompe as cobranças.** Quem cria cada parcela do Pix Automático é o site, 7 dias antes do
> vencimento. A última vence até **11 meses depois da última compra**: um presente em 12x feito no dia da festa termina em
> 29/04/2028, bem depois do expurgo. Até lá, servidor, túnel, domínio, conta e chave do Asaas precisam continuar valendo.

Vejam quantas parcelas faltam e quando vence a última. Zero quer dizer que podem desligar:

```bash
docker compose exec -T backup sqlite3 -header /data/nossafase.db "
  SELECT count(*) AS faltam, max(i.due_date) AS ultima
  FROM order_installments AS i JOIN orders AS o ON o.id = i.order_id
  WHERE o.status = 'paid' AND o.pix_auto_status = 'active' AND i.status IN ('scheduled', 'created')"
```

Para terminar mais cedo:

- **Antes da festa**, limitem o parcelamento com `NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS`, por exemplo `'6'`.
- **Para não abrir novos parcelamentos**, usem `NOSSAFASE_PIX_AUTOMATIC_ENABLED='false'`. Os que já existem continuam
  sendo cobrados.
- **Para encerrar os que existem**, cancelem cada autorização no `/admin`. O convidado é avisado, o presente vale com o
  que foi pago e vocês deixam de receber o resto.

Se só faltam parcelas e vocês não querem mais pedidos novos, bloqueiem na Cloudflare, em **Security > Security rules**, o
método `POST` no caminho `/api/orders`. Não desativem o túnel: é por ele que chega o aviso de cada parcela paga.

### Desligar de vez

1. Confiram, com a consulta acima, que não falta nenhuma parcela do Pix Automático.
2. Baixem do Asaas os relatórios que o contador pedir.
3. Desativem o túnel na Cloudflare, para não entrar pedido novo, e rodem o passo 2 do expurgo com `--include-pending`,
   que inclui os pedidos ainda não pagos. Não usem essa opção com o site recebendo pedidos.
4. Apaguem as cópias e os avisos citados acima. Se quiserem guardar o banco, façam a cópia só depois do expurgo.
5. Apaguem a máquina com `az group delete --name casamento` e revoguem as chaves do Asaas, do Resend e da Cloudflare.
