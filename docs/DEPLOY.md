# Colocar o site no ar

Do zero ao primeiro Pix de verdade, em <https://nossafase.live>. Reserve uma tarde e siga a ordem: cada passo usa algo do
anterior. Vai publicar uma cópia em outro endereço? Troque `nossafase.live` pelo seu.

```text
convidado ──https──> Cloudflare ──túnel──> cloudflared ──> nginx ──> API ──TLS──> PostgreSQL
                     (cache)               └──── servidor na Azure ────┘          (gerenciado pela Azure)
```

O servidor não abre nenhuma porta para a internet além do SSH: quem chama a Cloudflare é ele. O banco só aceita conexão
desse servidor.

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
2. Em **Cost Management > Budgets**, crie um alerta de gasto. Se o crédito acabar, a máquina e o banco param. Confira
   também a data de validade da assinatura: ela precisa passar de 29/05/2027 e, com o Pix Automático ligado, da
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
   cp backend/data/event_info.example.json backend/data/event_info.json && chmod 644 backend/data/event_info.json
   ```

   Edite `backend/data/event_info.json` no servidor com o endereço real do espaço, links de mapa, handle do Instagram,
   hotéis, regras e WhatsApp da cerimonialista. O arquivo fica fora do Git (`.gitignore`) e montado em modo somente
   leitura (`:ro`) no `docker-compose.prod.yml` (via `NOSSAFASE_EVENT_INFO_PATH`), para que dados privados da festa não
   fiquem expostos no repositório público. Mantenha a permissão `644`: o backend roda com outro usuário (UID 10001) e,
   com `600`, não consegue ler o arquivo, e o site não sobe.

O `.env` é preenchido ao longo dos próximos passos. **Mantenha as aspas simples**: a chave do Asaas começa com `$` e, sem
elas, chega errada ao site. Já gere os dois segredos aleatórios, um para cada variável:

```bash
openssl rand -hex 32   # NOSSAFASE_IDEMPOTENCY_SECRET
openssl rand -hex 32   # NOSSAFASE_ASAAS_WEBHOOK_TOKEN
```

### Banco de dados

O banco é um PostgreSQL gerenciado, o **Azure Database for PostgreSQL (Flexible Server)**: a Azure instala, corrige e
faz os backups. A Azure for Students inclui, nos 12 meses depois de criar a conta, 750 horas por mês do tamanho usado
aqui, com 32 GB de disco e 32 GB de backup. Dá para **um** servidor ligado o mês inteiro. O que passar disso gasta o
crédito: em dezembro de 2026, US$ 0,035 por hora em São Paulo, mais o disco.

1. No **Cloud Shell**, ou com o Azure CLI 2.87 ou mais novo, confira se `Standard_B1ms` aparece para a sua assinatura.
   As páginas da Microsoft não deixam claro se ele está liberado em São Paulo, e a oferta muda:

   ```bash
   az postgres flexible-server list-skus --location brazilsouth --output table
   ```

   Não apareceu, ou o passo 2 falhou por falta de capacidade? Tente outro dia ou peça a liberação em **Help + support**.
   Não crie em outra região, longe da máquina: o site ficaria lento, e a Política de Privacidade diz que o banco fica em
   São Paulo.
2. Crie o servidor. `SEU-SERVIDOR` é um nome que ninguém mais use em toda a Azure, só com minúsculas, números e hífen,
   como `nossafase-2905`:

   ```bash
   senha="Nf1-$(openssl rand -hex 24)"; echo "$senha"   # do administrador do banco: guarde no gerenciador
   az postgres flexible-server create --resource-group casamento --name SEU-SERVIDOR --location brazilsouth \
     --version 18 --tier Burstable --sku-name Standard_B1ms --storage-size 32 --backup-retention 30 \
     --public-access IP_DA_MAQUINA --admin-user noivos --admin-password "$senha"
   az postgres flexible-server parameter set --resource-group casamento --server-name SEU-SERVIDOR \
     --name log_error_verbosity --value terse
   ```

   Leva uns 10 minutos. Não deixe nenhuma opção de fora: sem elas, a Azure cria um servidor maior, com quatro vezes o
   disco, e cobra por ele.

   - **`--public-access`** é a tranca: o firewall do banco só aceita o IP fixo da máquina do site, e a Azure exige
     criptografia em toda conexão. Nunca marque **Allow public access from any Azure service**: isso libera também as
     máquinas dos outros clientes da Azure.
   - **`--backup-retention 30`**: é o prazo que a Política promete, e o padrão é 7. No portal, deixe desligado o backup
     com redundância geográfica, que guardaria uma cópia nos Estados Unidos.
   - **`--version 18`** é a maior que São Paulo aceita. A 19, em que o site é testado, ainda é uma prévia na Azure e
     [não chegou lá](https://learn.microsoft.com/azure/postgresql/configure-maintain/concepts-supported-versions)
     (dezembro de 2026). O site funciona nas duas, e a 18 tem suporte até novembro de 2030.
   - **`Burstable`** é a linha barata, para quem usa pouca CPU na maior parte do tempo. A Microsoft não a recomenda para
     produção, mas uma lista de presentes cabe nela. Se o site ficar lento, veja **CPU Credits Remaining** nas métricas
     do banco: perto de zero, falta máquina, e o tamanho seguinte, `Standard_B2s`, já gasta o crédito.
   - **`log_error_verbosity`**: sem isso, quando o PostgreSQL recusa uma gravação, ele anota a linha inteira no próprio
     registro, com o nome e o e-mail do convidado.
3. Na máquina, crie o usuário do site, que não é o administrador, e o banco dele. Tire a senha de
   `openssl rand -hex 24`, só com letras e números, e guarde-a também: um `@` ou uma `/` nela quebraria o endereço do
   passo 4.

   ```bash
   cd ~/nossa-fase
   docker run --rm --interactive --tty "$(docker compose -f docker-compose.yml config --images postgres)" \
     psql 'host=SEU-SERVIDOR.postgres.database.azure.com user=noivos dbname=postgres sslmode=require'
   ```

   Digite a senha do administrador, que não aparece na tela, e cole, com a senha do site no lugar de `SENHA_DO_SITE`:

   ```sql
   CREATE ROLE nossafase LOGIN PASSWORD 'SENHA_DO_SITE';
   GRANT nossafase TO CURRENT_USER;
   CREATE DATABASE nossafase OWNER nossafase
     TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';
   ```

   As respostas precisam ser `CREATE ROLE`, `GRANT ROLE` e `CREATE DATABASE`. Saia com `\q`. A linha do `TEMPLATE` deixa
   os textos na mesma ordem dos testes, mas a documentação da Azure não diz se a aceita: se der erro, crie só com
   `CREATE DATABASE nossafase OWNER nossafase;`, que o site funciona igual.

   Esse usuário não manda em mais nada no servidor, mas precisa ser o dono do banco: é o site que cria as próprias
   tabelas, ao subir.
4. No `.env`, a linha `NOSSAFASE_DATABASE_URL` já vem montada: troque `SENHA` pela do site e `SEU-SERVIDOR` pelo nome do
   servidor. Fique na porta 5432. A 6432 é a do PgBouncer, que a linha `Burstable` nem tem e que não serve aqui: o site
   é um processo só, já reaproveita as próprias conexões, e a trava das migrações ficaria presa nele.

O `Standard_B1ms` aceita 50 conexões e reserva 15 para a Azure. O site usa de 2 a 10, então `NOSSAFASE_DB_POOL_MIN_SIZE`
e `NOSSAFASE_DB_POOL_MAX_SIZE` ficam vazias. Se um dia aumentar o máximo, não passe de 25.

### Abrir o banco

O programa que consulta o banco é o `psql`, que não vem na imagem do site. Na máquina, crie o atalho `banco`: ele usa a
imagem do PostgreSQL citada no `docker-compose.yml` e lê o endereço no `.env`, sem mostrar a senha.

```bash
cat >> ~/.bashrc <<'FIM'

# Abre o banco do site. "SERVIDOR=outro banco" abre o mesmo banco em outro servidor da Azure
banco() (
  cd ~/nossa-fase || exit
  compose() { docker compose -f docker-compose.yml config "$@"; }
  URL="$(compose --environment | sed -n 's/^NOSSAFASE_DATABASE_URL=//p')"
  [ -z "$SERVIDOR" ] || URL="${URL/@*.postgres./@$SERVIDOR.postgres.}"
  [ -t 0 ] && [ -t 1 ] && terminal=sim
  export URL
  docker run --rm --interactive ${terminal:+--tty} --env URL --env PSQL_PAGER= "$(compose --images postgres)" \
    sh -c 'exec "$@" --dbname="$URL"' sh "${@:-psql}"
)
FIM
source ~/.bashrc
```

Confira a conexão. A resposta precisa ter `nossafase`, a versão 18 e `t`; se der erro, o motivo está na
[seção 10](#10-quando-algo-der-errado):

```bash
banco psql -c "SELECT current_user AS usuario, current_setting('server_version') AS versao, ssl AS criptografada
  FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
```

`banco` sozinho abre o `psql` para colar consultas, e `\q` sai. Ele entra com o usuário do site, que pode gravar e
apagar: fora do que os guias pedem, use só para ler.

**Mais segurança.** O `sslmode=require` criptografa, mas não confere com quem o site está falando. No `.env`, troque
esse trecho no fim do endereço por este, que recusa quem se passar pelo servidor da Azure, e rode a conferência de novo.
A lista de autoridades já vem nas imagens:

```text
sslmode=verify-full&sslrootcert=/etc/ssl/certs/ca-certificates.crt
```

**Do seu computador**, passe por dentro da máquina em vez de abrir o firewall. É o caso do agente de IA que só lê, do
[`DATABASE.md`](DATABASE.md#agentes-de-ia-o-servidor-mcp). Enquanto este comando roda, o banco atende em
`localhost:15432`:

```bash
ssh -N -L 15432:SEU-SERVIDOR.postgres.database.azure.com:5432 noivos@IP_DA_MAQUINA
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

### Acesso ao `/admin` (OTP por e-mail)

O painel tem nome completo, e-mail e telefone dos convidados. O login é feito pelo próprio site, com código numérico
temporário de 6 dígitos enviado por e-mail (via Resend) e sessão em cookie `HttpOnly` de 24 horas — não é preciso
configurar o Cloudflare Access.

1. Preencha no `.env`:
   - `NOSSAFASE_COUPLE_EMAILS`: os e-mails dos noivos (acesso completo: financeiro, pedidos, devoluções, mural e
     compradores), separados por vírgula;
   - `NOSSAFASE_PLANNER_EMAILS`: opcional, e-mails da cerimonialista (acesso operacional, sem financeiro, pedidos,
     devoluções, mural nem compradores). Não repita um e-mail que já está em `NOSSAFASE_COUPLE_EMAILS`.
2. O `docker-compose.prod.yml` fixa `NOSSAFASE_ADMIN_AUTH_MODE=otp` e `NOSSAFASE_COOKIE_SECURE=true`. Sem e-mail
   autorizado ou em modo `dev`, o backend se recusa a subir em produção.

#### Se o site já usava o Cloudflare Access

Quem seguiu uma versão anterior deste guia tem uma aplicação do Access na frente do `/admin`. Ela continua valendo depois
da atualização: vocês fariam dois logins, e a cerimonialista, que não está naquela política, nem chegaria ao site.

1. **Antes de atualizar**, confira quem está em `NOSSAFASE_COUPLE_EMAILS`. Essa lista só recebia avisos; agora **cada
   endereço dela tem acesso total ao painel**. `NOSSAFASE_ADMIN_EMAILS` deixou de existir: quem entrava por ela precisa
   estar em `NOSSAFASE_COUPLE_EMAILS`. Tire quem só deve receber avisos e encaminhe a essa pessoa pela caixa de e-mail.
2. Atualize (seção 9) e entre no `/admin` com o código de 6 dígitos. Nesta vez, o Access ainda pede o login dele antes.
3. Funcionou? Em **Zero Trust > Access controls > Applications**, apague a aplicação `Nossa Fase admin`. Abra o `/admin`
   em uma janela anônima: deve aparecer direto a tela de login do site. Se preferir manter as duas trancas, inclua o
   e-mail da cerimonialista na política em vez de apagar a aplicação.
4. Por último, tire do `.env` `NOSSAFASE_ADMIN_EMAILS`, `NOSSAFASE_CF_ACCESS_AUD` e `NOSSAFASE_CF_ACCESS_TEAM_DOMAIN`. A
   versão nova as ignora, mas a antiga não sobe sem elas e não deixa ninguém entrar no painel sem a aplicação do Access:
   se ainda puder precisar voltar atrás, adie os passos 3 e 4.

### Cache e segurança

1. Em **Caching > Cache Rules**, crie nesta ordem:

   | Nome | Quando | Ação |
   | --- | --- | --- |
   | API nunca | URI Path *starts with* `/api` | **Bypass cache** |
   | Admin nunca | URI Path *starts with* `/admin` | **Bypass cache** |
   | Check-in nunca | URI Path *starts with* `/checkin` | **Bypass cache** |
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
configuração ao iniciar e se recusa a subir com pagamento simulado, segredo curto ou banco sem criptografia; o motivo
fica em `docker compose logs backend`. Depois ela cria as tabelas.

Confira:

- [ ] `banco psql -c '\dt'` lista as tabelas do site, como `orders`, todas do usuário `nossafase`.
- [ ] No Cloud Shell, que não é a máquina do site, este comando falha **sem pedir senha**. Se pedir, o firewall do banco
      está aberto demais: na página dele no portal, em **Networking**, deixe só o IP da máquina.

  ```bash
  psql 'host=SEU-SERVIDOR.postgres.database.azure.com user=noivos dbname=postgres connect_timeout=10'
  ```

- [ ] `https://nossafase.live` abre, com a prévia certa ao colar o link no WhatsApp.
- [ ] `https://nossafase.live/privacidade` e `https://nossafase.live/termos` mostram o nome e o e-mail certos, sem aviso
      de preenchimento. Mande uma mensagem para esse e-mail e confirme que ela chega.
- [ ] Numa janela anônima, `https://nossafase.live/admin` abre a tela de login por código de 6 dígitos e
      `https://nossafase.live/api/admin/summary` responde `401`.
- [ ] Depois de pedir e digitar o código recebido por e-mail, o `/admin` carrega os pedidos. Nas ferramentas do
      navegador (F12), em **Application > Cookies**, o `nossafase_admin_session` aparece com `HttpOnly`, `Secure` e
      `SameSite=Lax`. Clicar em **Sair** encerra a sessão imediatamente.
- [ ] Um pedido por Pix no sandbox, com o pagamento confirmado pelo painel do Asaas, muda a tela para pago sozinha,
      publica o recado e envia os dois e-mails. O recibo traz o contato e o link da Política de Privacidade, com links
      diretos para `https://nossafase.live/...` (sem passar por `resend-clicks.com` e sem pixel de abertura — confirme
      que **Open Tracking** e **Click Tracking** estão desligados no Resend).
- [ ] Um pedido com
      [cartão de teste](https://docs.asaas.com/docs/testando-pagamento-com-cart%C3%A3o-de-cr%C3%A9dito) é aprovado.
- [ ] Um pedido por boleto mostra a linha digitável e a manda por e-mail. Confirme o recebimento pelo painel do sandbox:
      o pedido vira pago.
- [ ] Um pedido com dois cartões de teste diferentes vira pago em cerca de um minuto, com duas cobranças no Asaas.
- [ ] Um presente em `https://nossafase.live/quadro`, com um nome para o quadro, vira pago e manda os dois e-mails. O
      nome aparece no recibo e no `/admin`, e nada vai para o mural.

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
6. Apague os pedidos de teste. Isto remove todas as tabelas com tudo o que há nelas, **sem volta**, e o site as cria de
   novo, vazias, ao subir. Nunca rode isto depois de divulgar o site:

   ```bash
   docker compose stop backend
   banco psql -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public'
   docker compose up --detach --build --wait
   date -u +%Y-%m-%dT%H:%M:%SZ         # anote: os backups de antes desta hora só têm pedidos de teste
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

A Azure copia o banco sozinha: uma cópia por dia e, entre uma e outra, cada gravação. Com isso dá para voltar a
**qualquer instante dos últimos 30 dias**, menos os 5 minutos mais recentes. Não há nada para rodar nem para baixar.
Confira uma vez, no Cloud Shell:

```bash
az postgres flexible-server show --resource-group casamento --name SEU-SERVIDOR --query backup
```

`backupRetentionDays` precisa ser `30`, e `geoRedundantBackup`, `Disabled`. `earliestRestoreDate` é o instante mais
antigo para onde dá para voltar.

**Os backups são do servidor de banco e vão embora com ele.** Quem apaga o servidor apaga também as cópias.

### Restaurar

A restauração não mexe no banco que está no ar: ela cria **outro servidor**, com tudo como estava no instante escolhido.
Depois é só apontar o site para ele. Treine uma vez antes de divulgar o site, só com os passos 2 e 3.

1. Se for de verdade, pare a API, para não entrar pedido no banco que vai ficar para trás:
   `docker compose stop backend`. Os avisos do Asaas esperam na fila.
2. No Cloud Shell, escolha um nome novo para o servidor e o instante, entre 30 dias e 5 minutos atrás, no horário de
   Brasília:

   ```bash
   quando="$(date -u -d '2027-05-01 14:30 -0300' +%Y-%m-%dT%H:%M:%SZ)"; echo "$quando"
   az postgres flexible-server restore --resource-group casamento --source-server SEU-SERVIDOR \
     --name SERVIDOR-NOVO --restore-time "$quando"
   az postgres flexible-server firewall-rule create --resource-group casamento --server-name SERVIDOR-NOVO \
     --name maquina --start-ip-address IP_DA_MAQUINA
   az postgres flexible-server parameter set --resource-group casamento --server-name SERVIDOR-NOVO \
     --name log_error_verbosity --value terse
   ```

   Leva de alguns minutos a algumas horas. O servidor novo vem com os usuários e as senhas daquele instante, o tamanho e
   os 30 dias de backup do antigo, mas sem o firewall nem os parâmetros: por isso os dois últimos comandos. O Cloud
   Shell fecha depois de 20 minutos parado. Se isso acontecer, espere o servidor novo ficar **Ready** no portal e rode
   os dois. A regra do firewall leva até 5 minutos para valer.
3. Na máquina, confira a cópia:

   ```bash
   SERVIDOR=SERVIDOR-NOVO banco psql -c "
     SELECT count(*) AS pedidos, count(*) FILTER (WHERE status = 'paid') AS pagos,
            max(created_at) AT TIME ZONE 'America/Sao_Paulo' AS ultimo_pedido
     FROM orders"
   ```

   Os números precisam fazer sentido, e o último pedido, ser de antes da hora escolhida. **Qualquer outra coisa, pare**:
   o banco de sempre está intacto, e `docker compose up --detach --wait` sobe o site como estava.

   Era o treino? Apague a cópia no mesmo dia, porque ela tem os dados de todos e gasta as mesmas horas grátis. Confira o
   nome antes de responder `y`:

   ```bash
   az postgres flexible-server delete --resource-group casamento --name SERVIDOR-NOVO
   ```
4. No `.env`, troque o nome do servidor em `NOSSAFASE_DATABASE_URL` e suba o site com
   `docker compose up --detach --wait`. Se a fila de avisos do Asaas parou nesse meio-tempo, reative-a (seção 5).

Pedidos feitos depois da hora escolhida somem, e os pagos ou estornados depois dela voltam ao estado antigo: o Asaas já
entregou esses avisos e não os repete sozinho. Compare os pendentes e os pagos do `/admin` com o extrato do Asaas.

**A restauração também traz de volta o que foi apagado depois daquela hora.** Com o site no ar e conferido:

1. Apague de novo, no `/admin`, os dados de cada pedido da
   [lista de exclusões](LGPD_COMPLIANCE.md#lista-de-exclusões). Se o prazo de 25/11/2027 já passou, repita o passo 11.
   Para um cadastro de comprador que foi excluído à parte, use o código dele, que está na mesma lista. A resposta precisa
   ser `DELETE 1`, ou `DELETE 0` se ele já saiu junto com o pedido:

   ```bash
   banco psql -c "DELETE FROM buyers WHERE id = 'CODIGO-DO-CADASTRO'"
   ```
2. Oculte de novo, na aba **Mural**, os recados que vocês tinham ocultado.
3. Apague o servidor antigo, que ainda tem os dados de todos e continua gastando. Os backups dele vão junto, e os do
   novo só começam no dia em que ele foi criado: tenha certeza de que não falta nada.

   ```bash
   az postgres flexible-server delete --resource-group casamento --name SERVIDOR-ANTIGO
   ```

Daqui em diante, `SEU-SERVIDOR` é o nome novo. Marque nele também o dia da manutenção (seção 9).

## 9. Atualizar e voltar atrás

Só atualize com o CI verde, e evite a semana do casamento. Se o `/admin` ainda passa pelo Cloudflare Access, leia antes
[o que muda no login](#se-o-site-já-usava-o-cloudflare-access).

Comece trazendo o código novo:

```bash
cd nossa-fase
git rev-parse --short HEAD          # anote: é para onde o código volta
git pull --ff-only
```

Se o site já estava no ar antes de existir a tela `/convite`, falta no servidor o arquivo com os dados da festa. Crie-o
uma vez, agora, e preencha como no passo 7 da seção 1. Sem ele, o site não sobe:

```bash
cp --no-clobber backend/data/event_info.example.json backend/data/event_info.json
chmod 644 backend/data/event_info.json
```

Depois construa e suba:

```bash
docker compose build --no-cache
date -u +%Y-%m-%dT%H:%M:%SZ         # anote: é para onde o banco volta, se for preciso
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

Quase sempre isso basta, mesmo que a versão nova tenha mudado o formato do banco: as mudanças são escritas para a versão
anterior continuar funcionando. Se o site antigo não funcionar com o banco novo, ou se a versão nova tiver estragado
dados, [restaure](#restaurar) também o banco e só então suba a versão antiga. A hora anotada já está no formato do
`--restore-time`. Os pedidos feitos depois da atualização ficam para trás. Para sair do modo "detached" depois:
`git switch main`.

Cuidado ao voltar para uma versão de antes do `/quadro` com presentes do quadro já gravados: ela não conhece o nome no
quadro, e o banco recusa o **Apagar dados pessoais** desses pedidos até a versão nova subir de novo.

**Ninguém cria, muda nem apaga tabelas à mão em produção**, nem vocês, nem um agente de IA, seja pelo `banco`, pelo
portal ou pelo Cloud Shell. O SQL vai para o Git como [migração](DATABASE.md#escrever-uma-migração), passa por revisão
no pull request e é o próprio site que o aplica, ao subir. Assim o banco é sempre o que os testes aprovaram. A única
exceção é a limpeza do passo 6 da seção 7, antes de o site ser divulgado.

A Azure também atualiza o banco, uma vez por mês, de madrugada. Ele reinicia, e o site fica um pouco sem ele e volta
sozinho. Para isso nunca cair na noite da festa, que é um sábado, marque a madrugada de terça, às 4h de Brasília. Faça
já: a mudança só vale da manutenção seguinte em diante.

```bash
az postgres flexible-server update --resource-group casamento --name SEU-SERVIDOR --maintenance-window Tue:07:00
```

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
| `/admin` não envia código ou recusa o código | Confira `NOSSAFASE_COUPLE_EMAILS`, `NOSSAFASE_PLANNER_EMAILS`, `NOSSAFASE_RESEND_API_KEY`, o domínio verificado no Resend e se a verificação foi feita no mesmo navegador em até 10 minutos |
| Disparos de WhatsApp ficam em "Modo simulado (mock)" ou webhook da Meta dá 401 | Defina `NOSSAFASE_WHATSAPP_PROVIDER='meta'` com `NOSSAFASE_META_WA_TOKEN`, `NOSSAFASE_META_WA_PHONE_ID`, `NOSSAFASE_META_WA_APP_SECRET` e `NOSSAFASE_META_WA_VERIFY_TOKEN` no `.env` e aponte o webhook da Meta para `https://nossafase.live/api/webhooks/whatsapp` |
| O site abre, mas a lojinha e o mural dão erro, com `PoolTimeout` no log | O banco está fora do ar ou reiniciando. No Cloud Shell, `az postgres flexible-server show --resource-group casamento --name SEU-SERVIDOR --query state` precisa responder `Ready`. Se for `Stopped`, ligue com `az postgres flexible-server start --resource-group casamento --name SEU-SERVIDOR`. Quando ele volta, o site volta sozinho. Já estava `Ready`? Confira o firewall, duas linhas abaixo |
| `abertura do banco` no log, e a API não sobe | O motivo vem na mesma linha. `password authentication failed`: a senha do `.env` não é a do usuário do site. `failed to resolve host`: nome do servidor errado, ou senha com `@` ou `/`. `certificate verify failed`: confira o fim do endereço em [Abrir o banco](#abrir-o-banco). `ConnectionTimeout`: firewall, na linha abaixo, ou banco parado, na linha acima |
| `ConnectionTimeout` ou `no pg_hba.conf entry` | O firewall do banco não conhece o IP da máquina, que muda se ela for recriada. Veja o IP com `az vm show --resource-group casamento --name nossafase --show-details --query publicIps` e libere-o com `az postgres flexible-server firewall-rule create --resource-group casamento --server-name SEU-SERVIDOR --name maquina --start-ip-address IP_DA_MAQUINA`. Leva até 5 minutos para valer |
| `não é uma URL do PostgreSQL` no log | A senha do banco tem um caractere especial. No `.env`, troque-o pelo código dele (`%` vira `%25`, `@` vira `%40`, `/` vira `%2F`) ou crie outra só com letras e números |
| `remaining connection slots are reserved` ou `too many clients` | As 35 conexões acabaram. Feche os `banco` abertos, deixe `NOSSAFASE_DB_POOL_MAX_SIZE` vazia ou abaixo de 25 e reinicie a API: `docker compose up --detach --force-recreate backend` |
| `migração` e um número no log, e a API não sobe | O PostgreSQL recusou essa mudança e a desfez por inteiro. Volte à versão anterior (seção 9). Se o motivo for `LockNotAvailable`, algo está usando a tabela: feche os `banco` abertos, que o site tenta de novo sozinho |
| O servidor de banco foi apagado por engano | A Azure guarda os backups dele por 5 dias, sem garantia: corra para [restaurar o servidor apagado](https://learn.microsoft.com/azure/postgresql/backup-restore/how-to-restore-deleted-server) |
| Convidados na mesma rede veem "muitas tentativas" | Na festa, todos saem pelo mesmo IP do Wi-Fi. Aumente os limites antes do evento, como em [No dia da festa](#no-dia-da-festa-o-qr-code-do-quadro). Se for na devolução, a variável é `NOSSAFASE_RATE_LIMIT_REFUNDS`; se for ao abrir o convite, `NOSSAFASE_RATE_LIMIT_INVITE`; as duas ficam no mesmo arquivo |

O log tem linhas longas. Para ver só o motivo de uma falha do banco:

```bash
docker compose logs backend | grep -oE '(abertura do banco|migração [0-9]+): .*' | tail -n 1
```

Mudou o `.env`? Rode `docker compose up --detach` de novo: um `restart` não relê o arquivo. Se mudou `SITE_URL` ou algum
`LEGAL_...`, acrescente `--build`, porque esses valores são gravados nas páginas durante a construção.

**Vazou uma chave?** Revogue-a no painel do serviço primeiro, gere outra, troque no `.env` e suba de novo. Para trocar a
senha do site no banco, `banco psql -c '\password'` pede a nova duas vezes. A do administrador se troca no Cloud Shell,
com uma `$senha` criada como na seção 1:
`az postgres flexible-server update --resource-group casamento --name SEU-SERVIDOR --admin-password "$senha"`. Se dados
de convidados podem ter sido expostos, siga também o
[plano de incidentes](LGPD_COMPLIANCE.md#7-se-houver-um-incidente-de-segurança): há prazo para avisar.

### No dia da festa: o QR code do `/quadro`

O QR code da festa leva todo mundo para `https://nossafase.live/quadro`, quase ao mesmo tempo. Quem está no Wi-Fi do
salão chega ao site pelo mesmo IP, e os limites contam por IP: com os valores normais, o 11º envio em 10 minutos já
recebe "muitas tentativas". Quem usa a internet do celular costuma chegar por outros endereços.

Antes do dia, no servidor, edite o `backend` em `docker-compose.prod.yml`. As duas primeiras linhas já estão lá, vazias;
a terceira é nova. No `.env` elas não funcionam, porque dali não chegam à API.

```yaml
      NOSSAFASE_RATE_LIMIT_ORDERS: "300"
      NOSSAFASE_RATE_LIMIT_REQUESTS: "1200"
      NOSSAFASE_SSE_MAX_STREAMS_PER_IP: "40"
```

Rode `docker compose up --detach` antes de os convidados chegarem: a API reinicia, e o site fica alguns segundos fora do
ar.

| Variável | Normal | Na festa | O que limita, por IP |
| --- | --- | --- | --- |
| `NOSSAFASE_RATE_LIMIT_ORDERS` | `10` | `300` | Envios de pagamento a cada 10 minutos, somando a lojinha e o `/quadro`. Cartão recusado também conta |
| `NOSSAFASE_RATE_LIMIT_REQUESTS` | `240` | `1200` | Chamadas à API por minuto |
| `NOSSAFASE_SSE_MAX_STREAMS_PER_IP` | `6` | `40` | Telas que acompanham o pagamento ao vivo, de até 200 no site inteiro. As outras consultam o pedido a cada 3 segundos |

**A conta.** Assim, cerca de 100 pessoas no mesmo Wi-Fi podem esperar o pagamento ao mesmo tempo, em vez de 18: 40 ao
vivo e 60 consultando, com 20 chamadas por minuto cada uma. E cada uma dessas 100 tem três envios a cada 10 minutos,
para o caso de precisar tentar de novo.

**O nginx não precisa mudar.** Ele aceita, por IP, 60 conexões ao mesmo tempo na API e 20 chamadas por segundo, com
folga para uma rajada de 100 (`frontend/nginx/nginx.conf`). As 40 telas ao vivo deixam 20 conexões para os envios, e
1.200 chamadas por minuto são as mesmas 20 por segundo. Pôr mais que isso no `backend` não adianta: quem barraria seria
o nginx.

Dois cuidados no dia:

- **Cartões recusados.** O limite de envios também define quando o cartão fica "em pausa" para uma rede. Nos valores
  normais, 10 recusas em 10 minutos param só o Wi-Fi do salão. Com `300`, ele só para em 30, que é o limite do site
  inteiro, e aí o cartão para em todo lugar. O Pix continua.
- **E-mails.** Cada presente pago manda o recibo e um aviso a cada endereço de `NOSSAFASE_COUPLE_EMAILS`. Confira no
  Resend se a cota do dia aguenta a festa. Passou dela, os e-mails atrasam, e o site tenta de novo por 3 dias.

**Depois da festa, volte ao normal**, porque os números maiores valem para qualquer IP, não só para o do salão:

```bash
git restore docker-compose.prod.yml    # desfaz tudo o que foi mudado nesse arquivo
docker compose up --detach
```

## 11. Apagar os dados e encerrar

`/privacidade` promete que os dados pessoais saem do site em **25/11/2027**, 180 dias depois da festa. Nada faz isso
sozinho: coloquem um lembrete na agenda dos dois. O `scripts/lgpd_purge.py` apaga nome, e-mail, telefone, apelido, recado, nome
no quadro e o resto do que identifica alguém, e deixa presentes, valores e datas. **Antes de rodá-lo, tirem do banco os
[nomes do quadro](#os-nomes-do-quadro)**, porque depois não há de onde tirar. Com o site no ar, no servidor:

```bash
cd nossa-fase
# 1. Simula: só conta, sem mudar nada. Funciona em qualquer data
docker compose exec -T backend python - --dry-run < scripts/lgpd_purge.py
# 2. Apaga. Antes do prazo, recusa
docker compose exec -T backend python - < scripts/lgpd_purge.py
# 3. Descarta já as versões antigas das linhas, que o PostgreSQL guardaria por um tempo
banco psql -c 'VACUUM (ANALYZE) orders, buyers, refund_requests, pix_automatic_plans, order_tokens'
```

**Os backups ainda têm os dados por um tempo**, e não dá para apagar uma cópia da Azure à mão. As antigas somem sozinhas
em 30 dias, mais até 3 para a Azure apagar os arquivos: depois de um expurgo em 25/11/2027, isso termina em 28/12/2027.
Se precisarem restaurar um instante de antes do expurgo nesse tempo, rodem o passo 2 de novo.

**Com o Pix Automático em andamento, o expurgo não atrapalha as cobranças.** De um pedido pago, com a autorização ativa e
parcela ainda por criar, fica só o código do cliente no Asaas, que não identifica ninguém fora de lá. O site o apaga
sozinho depois de criar a última parcela, e rodar o script de novo também o apaga.

O passo 2 não tem volta. A saída só traz contagens: guardem-na como registro. Se ela avisar que sobraram pedidos à
espera de pagamento, rodem os passos 2 e 3 de novo quando eles vencerem.

Falta o que o script não alcança: o servidor antigo de alguma restauração (seção 8), alguma cópia do banco que vocês
tenham feito e os avisos de presente na caixa de e-mail de vocês. A Política promete que tudo isso também sai. A lista de
nomes do quadro sai assim que ele ficar pronto.

**Um convidado pediu antes?** Use o botão **Apagar dados pessoais** nos detalhes do pedido, no `/admin`. Com o painel
fora do ar, o script faz o mesmo:

```bash
docker compose exec -T backend python - --order CODIGO-DO-PEDIDO < scripts/lgpd_purge.py
```

### Os nomes do quadro

O site não mostra a lista de nomes do quadro da casa: ela sai do banco, da view `v_quadro_apoiadores`, que junta os
presentes pagos da lojinha e do `/quadro`. Rodem no computador de vocês, para não deixar uma cópia no servidor:

```bash
ssh noivos@IP_DA_MAQUINA 'bash -ic "banco psql --no-align --tuples-only"' > nomes-do-quadro.txt <<'SQL'
SELECT CASE origin WHEN 'shop' THEN 'CONFIRMAR: ' ELSE '' END || nome_sugerido
FROM v_quadro_apoiadores
WHERE nome_sugerido IS NOT NULL
ORDER BY origin = 'shop', coalesce(paid_at, created_at), order_id;
SQL
```

**Abram o arquivo e confiram se os nomes estão lá antes de rodar o expurgo.** Ele é criado mesmo quando o comando falha,
e vazio não serve: depois do expurgo não há segunda chance. O `bash -ic` é o que faz o atalho
[`banco`](#abrir-o-banco) existir por `ssh`; um aviso sobre `job control` no terminal é normal.

O arquivo sai com um nome por linha, na ordem dos pagamentos e sem valores. Primeiro vêm os do `/quadro`: o nome que a
pessoa escreveu ou, se ela deixou em branco, o de quem pagou, como o site avisa antes do pagamento. Os marcados com
`CONFIRMAR:` vieram da lojinha e são só uma sugestão: é o apelido do mural ou, sem ele, o nome de quem pagou. Perguntem à
pessoa antes de usar.

Leiam a lista inteira antes de mandar para a gráfica. O nome do quadro não passa pela moderação do mural, e quem deu
mais de um presente aparece mais de uma vez. Presente devolvido e dados apagados não entram.

> **A lista tem dados pessoais.** Mandem à gráfica só os nomes já conferidos, não deixem o arquivo em pasta
> compartilhada e apaguem-no quando o quadro ficar pronto. As outras regras estão em
> [`LGPD_COMPLIANCE.md`](LGPD_COMPLIANCE.md#os-nomes-do-quadro).

### Pix Automático: o site fica no ar até a última parcela

> **Desligar o site interrompe as cobranças.** Quem cria cada parcela do Pix Automático é o site, 7 dias antes do
> vencimento. A última vence até **11 meses depois da última compra**: um presente em 12x feito no dia da festa termina
> em 29/04/2028, bem depois do expurgo. Até lá, servidor, banco, túnel, domínio, conta e chave do Asaas precisam
> continuar valendo.

Vejam quantas parcelas faltam e quando vence a última. Zero quer dizer que podem desligar:

```bash
banco psql -c "
  SELECT count(*) AS faltam, max(i.due_date) AS ultima
  FROM pix_automatic_installments AS i
  JOIN pix_automatic_plans AS p ON p.order_id = i.order_id
  JOIN orders AS o ON o.id = i.order_id
  WHERE o.status = 'paid' AND p.status = 'active' AND i.status IN ('scheduled', 'created')"
```

Para terminar mais cedo:

- **Antes da festa**, limitem o parcelamento com `NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS`, por exemplo `'6'`.
- **Para não abrir novos parcelamentos**, usem `NOSSAFASE_PIX_AUTOMATIC_ENABLED='false'`. Os que já existem continuam
  sendo cobrados.
- **Para encerrar os que existem**, cancelem cada autorização no `/admin`. O convidado é avisado, o presente vale com o
  que foi pago e vocês deixam de receber o resto.

Se só faltam parcelas e vocês não querem mais pedidos novos, bloqueiem na Cloudflare, em **Security > Security rules**, o
método `POST` nos caminhos `/api/orders` e `/api/orders/quadro`. Não desativem o túnel: é por ele que chega o aviso de
cada parcela paga.

### Desligar de vez

1. Confiram, com a consulta acima, que não falta nenhuma parcela do Pix Automático.
2. Baixem do Asaas os relatórios que o contador pedir e tirem do banco os [nomes do quadro](#os-nomes-do-quadro).
3. Desativem o túnel na Cloudflare, para não entrar pedido novo, e rodem o passo 2 do expurgo com `--include-pending`,
   que inclui os pedidos ainda não pagos. Não usem essa opção com o site recebendo pedidos.
4. Apaguem as cópias e os avisos citados acima. Se quiserem guardar o banco, façam a cópia só depois do expurgo: na
   máquina, `banco pg_dump > ~/nossafase.sql`; no computador de vocês, `scp noivos@IP_DA_MAQUINA:nossafase.sql .`
5. Apaguem a máquina e o banco, que estão no mesmo grupo, com `az group delete --name casamento`. Os backups do banco
   vão junto, e a Azure ainda os guarda por 5 dias. Revoguem as chaves do Asaas, do Resend e da Cloudflare.
