# Contrato da API — Nossa Fase

Fonte da verdade entre `backend/` e `frontend/`. Base: mesma origem, prefixo `/api`.

## Convenções

- **Dinheiro**: sempre string decimal com 2 casas e ponto (`"50.00"`). Nunca número JSON. Regex `^\d{1,7}\.\d{2}$`.
- **Datas**: ISO 8601 em UTC com `Z`. **IDs**: UUIDv7. **JSON**: `snake_case`, campos extras rejeitados.
- **Erros**: `application/problem+json` (RFC 9457): `type`, `title`, `status`, `detail`, `instance`, `request_id`,
  `trace_id`, e opcionalmente `errors: [{ "field": "payer.cpf", "message": "..." }]` em 422 e `"not_charged": true`
  nas duas rotas que criam pedido (veja `POST /api/orders`).
  `type` é estável: `urn:nossafase:error:<slug>`. `detail` é em pt-BR e pode ser mostrado ao convidado.
  O valor recebido nunca é ecoado (pode ser CPF ou cartão).
- **Slugs**: `validation` 422, `unknown-item` 422, `message-rejected` 422, `immortal-needs-message` 422,
  `privacy-outdated` 422, `total-changed` 422, `below-floor` 422, `above-limit` 422, `installments-invalid` 422,
  `idempotency-key-missing` 400, `idempotency-conflict` 409, `order-pending` 409, `refund-unavailable` 409,
  `pix-automatic-unavailable` 409, `payment-declined` 402, `payment-unavailable` 503, `rate-limited` 429 (+ `Retry-After`),
  `payload-too-large` 413, `not-found` 404,
  `method-not-allowed` 405 (+ `Allow`), `unauthorized` 401, `forbidden` 403, `internal` 500.
- Toda resposta leva `X-Request-ID`.

## `GET /api/health` e `GET /api/ready`

`{ "status": "ok" }`. `ready` verifica o banco (503 se falhar).

## `GET /api/catalog`

```jsonc
{
  "categories": [{ "id": "sala", "name": "Sala & Entretenimento", "tagline": "..." }],
  "items": [{
    "id": "sofa-soneca", "category_id": "sala", "name": "...", "description": "...",
    "price": "3200.00", "sprite": "sofa-soneca",         // nome do desenho no frontend, não um arquivo
    "captions": [{ "min_percent": 1, "text": "..." }],   // crescente; vale a maior faixa <= percentual
    "overkill_caption": "...",                           // piada secreta para > 100%
    "upsell": false                                       // true: R$ 30–50, oferecido antes do checkout
  }],
  "chips": [{ "id": "basica", "label": "Cota Básica", "percent": 10 }],
  "default_percent": 35,
  // Os três recados pagos, do mais simples ao mais caro: common 1.00, gold 50.00 e legendary 100.00.
  "immortal_tiers": [{ "id": "gold", "name": "Recado Imortal Dourado", "price": "50.00", "description": "..." }],
  "limits": { "message_max_length": 280, "nickname_max_length": 40, "max_lines": 20, "max_order_total": "50000.00" },
  "payment": {                                            // vem do adapter ativo do PaymentGateway
    "methods": ["pix", "pix_automatic", "credit_card", "boleto", "two_cards"],  // mostre só as que vierem
    "min_charge": "5.00", "min_installment": "5.00",
    "max_installments": 21,                               // Visa e Mastercard
    "max_installments_other_brands": 12,                  // as demais; nunca maior que max_installments
    "pix_automatic_max_installments": 12,                 // 2..12 (NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS)
    "sandbox": true                                       // true: UI mostra "simular pagamento"
  }
}
```

Percentual é conceito de UI: o pedido envia **valor** em R$. O backend recalcula o percentual a partir do preço.
O arquivo `backend/data/catalog.json` contém `categories`, `items`, `chips`, `default_percent` e `immortal_tiers`;
`limits` vem da configuração e `payment` vem do gateway ativo.

O parcelamento não tem juros. O servidor confere a bandeira pelo número do cartão, só em memória, e recusa com
`installments-invalid`, antes de cobrar, mais parcelas do que ela aceita. A Elo conta como outra bandeira mesmo quando
o número começa com 4. A tela ajusta o seletor sozinha e não anuncia a diferença entre bandeiras.

`two_cards` divide o pedido entre dois cartões de crédito. Some de `methods` quando o split tem valor fixo, porque são
duas cobranças e o repasse sairia em dobro.

`pix_automatic` ("Parcelar o presente") divide o presente em 2 a `pix_automatic_max_installments` (`2..12`, padrão 12)
parcelas mensais sem juros e sem cartão de crédito, tudo dentro do próprio site (Jornada 3 do Asaas: um único QR Code
combina a 1ª parcela imediata com a autorização dos débitos automáticos seguintes). Cada parcela é de pelo menos
`min_installment` (R$ 5,00), então a forma só serve a partir de R$ 10,00. Se os centavos não dividirem em partes iguais, o
resto vai na 1ª parcela (`first_amount`) e as parcelas `2..N` têm valor fixo igual (`installment_amount`). É controlado
por `NOSSAFASE_PIX_AUTOMATIC_ENABLED` (padrão `true` no `mock` e `false` no `asaas`; `docker-compose.sandbox.yml` usa
`true` por padrão para testes) e `NOSSAFASE_PIX_AUTOMATIC_MAX_INSTALLMENTS` (`2..12`, padrão 12). Some automaticamente
de `methods` quando `NOSSAFASE_ASAAS_SPLIT` está configurado, porque o Asaas proíbe split no QR Code imediato da
autorização. Em produção no Asaas, exige conta PJ aprovada (CNPJ ativo há pelo menos 6 meses), CNAE compatível e chave
Pix ativa — contas PF não são elegíveis.

Cartão de débito não é oferecido dentro do site: o Asaas não aceita dados de cartão de débito pela API (somente na
página de fatura hospedada dele).

## `POST /api/orders`

Header obrigatório `Idempotency-Key: <uuid>`. Mesma chave + mesmo corpo devolve o mesmo pedido, sem nova cobrança.
Mesma chave + corpo diferente: 409. O servidor guarda uma assinatura do corpo para comparar, e nela não entram CPF,
telefone do pagador, endereço da fatura, `privacy_version`, `expected_total`, nem de cada cartão mais que os quatro
últimos dígitos: mudar um desses campos ainda conta como o mesmo pedido. O pedido fica com a versão dos termos aceita no
primeiro envio.

```jsonc
{
  "immortal_tier": "common",                    // none | common | gold | legendary
  "message": "Felicidades!",                    // 1–280, sem links; null quando o nível é none
  "nickname": "Tia do Pavê",                    // até 40; null ou em branco: o mural mostra "Anônimo"
  "privacy_version": "2027-01-01",              // versão dos Termos e da Política que o convidado aceitou
  "expected_total": "321.00",                   // opcional: o total que a tela mostrou, com o recado
  "lines": [{ "item_id": "sofa-soneca", "amount": "320.00" }],  // 1–20, item_id único, amount >= 0.01
  "payer": { "full_name": "...", "cpf": "00000000000", "email": "...", "phone": "11999999999" },  // nunca público
  "payment": { "method": "pix" }                // um dos cinco formatos abaixo
}
```

```jsonc
{ "method": "pix" }
{ "method": "pix_automatic", "installments": 3 }  // 2..pix_automatic_max_installments (2..12)
{ "method": "boleto" }
{ "method": "credit_card", "installments": 3,
  "card": { "holder_name": "...", "number": "...", "expiry_month": "05", "expiry_year": "2030", "cvv": "..." },
  "billing": { "postal_code": "00000000", "address_number": "123" } }
{ "method": "two_cards",
  "cards": [                                    // sempre dois; card igual ao do credit_card
    { "amount": "200.00", "installments": 1, "card": { ... } },
    { "amount": "121.00", "installments": 3, "card": { ... } }
  ],
  "billing": { ... } }                          // uma só, para os dois cartões
```

**Telefone do pagador e base de compradores.** `payer.phone` (10 ou 11 dígitos BR) é obrigatório em todas as formas de
pagamento. No cartão, é reaproveitado no `creditCardHolderInfo` enviado ao Asaas. Em toda tentativa de pedido aceita, o
servidor grava ou atualiza o comprador em `buyers` (chave `lower(email)`), somando `orders_count` (exceto repetição da
mesma `Idempotency-Key`) e acompanhando o status do pedido mais recente.

**Dois cartões.** Os dois `amount` somam o total do pedido, com o recado, e cada um é de pelo menos `min_charge`. Os
números precisam ser diferentes. `installments` é opcional (padrão 1), e os limites de parcelas valem por cartão, sobre o
valor dele.

**Campos nos erros `422`.** `errors[].field` aponta o campo. No pagamento: `payment.method` (forma indisponível),
`payment.installments` (cartão ou `pix_automatic`, fora da faixa ou abaixo de `min_installment`), `payment.card.*`,
`payment.billing.*` e, com dois cartões, `payment.cards` (números iguais), `payment.cards.N.amount`,
`payment.cards.N.installments` e `payment.cards.N.card.*`, com N `0` ou `1`. Cartão vencido aponta `card.expiry_year` ou
o `card` inteiro. Soma errada aponta `payment.cards.1.amount`. O slug é `validation`, menos no parcelamento:
`installments-invalid`. Um número de parcelas que a forma nunca aceita (fora de `1..21` no cartão ou de `2..12` no
`pix_automatic`) também é `validation`.

**Recado no mural.** É opcional. `immortal_tier: "none"` é o pedido sem recado: não soma nada, não publica nada e exige
`message` e `nickname` nulos (`422 validation` se vierem). Os outros níveis exigem `message`
(`422 immortal-needs-message` sem ela) e somam o preço do catálogo. O nome civil do pagador nunca vai para o mural, nem
quando falta o apelido.

**Aceite.** `privacy_version` é obrigatório (`422 validation` sem ele) e precisa ser a versão vigente; outra responde
`422 privacy-outdated`, sem cobrar, e a tela pede para recarregar e ler a versão nova. A exceção é a repetição de um
pedido que já pode ter sido cobrado: ele volta como sempre, mesmo com a versão antiga, para ninguém ser levado a pagar
de novo. O pedido guarda a versão e o instante do aceite em UTC.

**Total mostrado.** O site sempre manda `expected_total`. Se o preço de um recado mudou depois que a página abriu, o
servidor responde `422 total-changed`, sem cobrar, e a tela pede para recarregar. Vale a mesma exceção do aceite: um
pedido que já pode ter sido cobrado volta como sempre. Sem o campo, o servidor cobra o preço vigente.

`201` devolve `OrderView` e define o cookie `order_token` (`HttpOnly; SameSite=Strict; Path=/api/orders/{id}`,
`Secure` em produção; dura 30 dias só no boleto e 7 dias nas outras formas, inclusive `pix_automatic`). O cookie é a
única credencial para acompanhar o pedido: sem ele, `404`.

### `OrderView`

```jsonc
{
  "id": "0198...", "status": "pending",         // pending | paid | declined | expired | refunded
  "origin": "shop",                             // shop | quadro: por qual das duas rotas o pedido entrou
  "frame_name": null,                           // o nome para o quadro físico; null na lojinha ou se veio em branco
  "total": "370.00", "gifts_total": "320.00", "immortal_total": "50.00",   // immortal_total: o adicional do recado
  "method": "pix", "installments": 1,           // pix | pix_automatic | credit_card | boleto | two_cards; só passa de 1 em
                                                // credit_card e pix_automatic
  "lines": [{ "item_id": "...", "name": "...", "amount": "320.00", "overkill": false }],
  "immortal_tier": "gold",
  "pix": { "qr_code_base64": "...", "copy_paste": "...", "expires_at": "..." },
  "boleto": null,                               // ou { "digitable_line": 47 dígitos, "barcode": 44 dígitos,
                                                //      "due_date": "2027-05-10" }
  "cards": [],                                  // em two_cards, [{ "amount": "200.00", "installments": 1 }, ...]
  "pix_automatic": null,                        // em pix_automatic, objeto abaixo
  "created_at": "...", "paid_at": null,
  "refund": null                                // ou { "state", "requested_at" }: veja POST /api/refund-requests
}
// pix_automatic, em um pedido de R$ 370,00 em 3x feito em 10/05/2027:
// {
//   "status": "created",                       // created | active | cancelled | refused | expired
//   "first_amount": "123.34",                  // 1ª parcela: leva a sobra de centavos
//   "installment_amount": "123.33",            // cada uma das parcelas 2..N
//   "installments_paid": 0,
//   "paid_amount": "0.00",                     // soma das parcelas em "paid"
//   "start_date": "2027-06-10",                // AAAA-MM-DD: vencimento da 2ª parcela, o primeiro débito automático
//   "finish_date": "2027-07-20",               // AAAA-MM-DD: fim da autorização, 10 dias depois do último vencimento
//   "next_due_date": null,                     // AAAA-MM-DD da próxima parcela em aberto; null se status não for active
//   "installments": [                          // sempre todas, em ordem
//     { "number": 1, "amount": "123.34", "due_date": "2027-05-10", "status": "created", "paid_at": null },
//     { "number": 2, "amount": "123.33", "due_date": "2027-06-10", "status": "scheduled", "paid_at": null },
//     { "number": 3, "amount": "123.33", "due_date": "2027-07-10", "status": "scheduled", "paid_at": null }
//   ]
// }
```

`pix` vem no pedido `pending` de `pix` ou `pix_automatic` (neste último, traz o QR Code e o Copia e Cola da 1ª parcela
imediata + autorização dos débitos automáticos), e `boleto` só no `pending` de `boleto`; ambos são `null` enquanto o
gateway não entrega o código. `cards` e `pix_automatic` ficam no pedido em qualquer status (`cards` não traz nenhum dado
do cartão).

Para a data da última parcela, use o `due_date` dela em `installments`, e não `finish_date`.

| `status` da parcela | Quando |
| --- | --- |
| `scheduled` | Ainda não foi criada no Asaas. É como nascem as parcelas `2..N` |
| `created` | A cobrança existe e espera o pagamento. A 1ª parcela já nasce assim |
| `paid` | Paga |
| `refused` | O banco recusou o débito, ela venceu sem pagamento ou o Asaas não aceitou criá-la. Não há nova cobrança |
| `cancelled` | A autorização acabou antes dela, ou o pagador cancelou esse débito no banco |
| `refunded` | Foi paga e devolvida |

O que leva o pedido a `paid`:

- **Pix, boleto e um cartão:** só o **webhook**. Cartão recusado de imediato: `402`.
- **Pix Automático:** a 1ª parcela. Vale o que chegar antes: o `PAYMENT_RECEIVED` dela ou o
  `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED`, que só existe depois que ela é paga. Se nenhum chegar, o servidor
  consulta a autorização no Asaas (abaixo).
- **Dois cartões:** o próprio site, depois de cobrar os dois (abaixo).

Nome, CPF ou e-mail que o Asaas não aceita também respondem `402`, em qualquer forma de pagamento.

Tempo esgotado ao falar com o gateway é ambíguo no Pix, no Pix Automático, no boleto e em um cartão: o pedido segue
`pending` e **nunca** é cobrado de novo.

**Pix Automático.** Na criação do pedido, o site abre uma autorização de Pix Automático na Jornada 3 do Asaas com
QR Code imediato (1ª parcela + consentimento dos débitos mensais) em modo `MANUAL`. O QR Code vale por 24 horas. O total
exibido é igual ao total pago (sem juros): o resto de centavos entra em `first_amount` e as parcelas `2..N` têm
`installment_amount` fixo.

- **Cobrança das parcelas `2..N`:** o próprio servidor cria cada uma no Asaas 7 dias antes do vencimento, dentro das
  janelas do Asaas e do Banco Central (`POST /v3/payments`, com `pixAutomaticAuthorizationId` e
  `externalReference="<id do pedido>/p<n>"`). Com o site fora do ar, nenhuma é criada.
- **O Asaas não aceita criar a parcela:** o servidor tenta de novo, com intervalo que cresce de 5 minutos a 6 horas. Se
  a recusa continuar a menos de 2 dias do vencimento, a parcela vira `refused` e o casal recebe `pix_auto_alert`.
- **O Asaas não responde, ou recusa a chave de API:** a parcela segue `scheduled`, porque a cobrança pode já existir, e
  o servidor continua tentando. A menos de 2 dias do vencimento, o casal recebe um `pix_auto_alert` pedindo para conferir
  a chave, uma vez por parcela.
- **O débito falha:** recusada pelo banco, vencida ou excluída, a parcela vira `refused`; cancelada pelo pagador no
  banco, `cancelled`. Nos dois casos o casal recebe `pix_auto_alert`, o pedido segue `paid`, as parcelas seguintes
  continuam e essa não é cobrada de novo.
- **A autorização é recusada:** com o pedido `pending`, é o QR Code que venceu sem pagamento, e o pedido vira `expired`.
  Com a 1ª parcela paga, o presente vale com o que foi pago e nada mais é cobrado, chegue a recusa antes ou depois do
  aviso de pagamento.
- **O convidado cancela** a autorização no aplicativo do banco, quando quiser: vale o que foi pago, e as parcelas
  `scheduled` viram `cancelled`.
- **O prazo da autorização termina** com parcela por pagar: vale o que foi pago, e as `scheduled` viram `cancelled`.
- **E-mails:** nos três casos acima, com parcela já paga, saem `pix_auto_stopped` (ao convidado: o valor pago vale e não
  há novos débitos) e `pix_auto_alert` (ao casal). `pix_auto_alert` pode sair mais de uma vez por pedido, uma por
  problema novo: a mesma parcela perdida, contada por dois avisos do Asaas, não gera outro.
- **Os avisos do Asaas não chegam:** com a autorização ainda em `created` 30 minutos depois do pagamento, ou 30 minutos
  depois de vencido o QR Code (ou 24 horas e meia depois do pedido, se o código nunca chegou), o servidor consulta a
  autorização no Asaas e aplica o estado que encontrar. Faz o mesmo quando o Asaas recusa criar uma parcela. E, a partir
  de 2 dias depois do vencimento de uma parcela ainda `created`, consulta a cobrança dela.

**Boleto.** Vence em 3 dias no horário de São Paulo; se cair no fim de semana, na segunda-feira. A linha digitável fica
sempre na tela do pedido; o envio por e-mail (que começa com "Olá.", sem repetir o nome do pagador nem o recado) não é
garantido em todo boleto: há limite de 3 por endereço em 24 horas (sem diferenciar maiúsculas) e teto diário no site
inteiro (`NOSSAFASE_BOLETO_EMAILS_PER_DAY`, padrão 30). Acima do teto, o e-mail é pulado (`boleto_email_capped`), e na
fila de saída os outros e-mails passam na frente dos de boleto. O pagamento leva até 3 dias úteis para virar `paid`.
Vencido, o pedido vira `expired`, mas o banco ainda aceita o boleto por 5 dias úteis: se ele for pago, o pedido vira
`paid`. Não há PDF nem link do Asaas.

**Dois cartões.** O `POST` só **reserva** os dois valores, ao mesmo tempo:

- os dois aprovados: `201` com o pedido `pending`. O site cobra os dois em segundo plano, o que leva cerca de um minuto, e
  o pedido vira `paid`; se algum dos cartões cair em análise de risco, nenhum dos dois é cobrado até a análise terminar.
  Se um banco recusar nessa hora, o site grava a decisão de desfazer (`orders.undoing_at`) antes de devolver ou soltar o
  outro cartão, o pedido vira `declined` e o convidado recebe um e-mail (`payment_undone`) dizendo que o pagamento foi
  desfeito e nada ficou cobrado;
- um recusado na reserva: `402 payment-declined`, sem e-mail. O `detail` diz qual cartão (ou que foram os dois) e que nada
  foi cobrado em nenhum;
- um sem resposta: `503 payment-unavailable` com `not_charged`. A mesma chave pode tentar de novo.

Nos dois últimos casos, o site solta em seguida a reserva que tiver sobrado. Se não conseguir, ela expira sozinha em
cerca de 3 dias. Reserva não é cobrança.

`429 rate-limited` tem três origens. O nginx barra quem manda chamadas demais por segundo. O limite por cliente responde
antes de ler o pedido; no IPv6 ele conta o /64 do convidado e, com mais folga, o /56 e o /48. O freio de cartões recusados
vale para o site inteiro: depois de muitas recusas em pouco tempo, novas cobranças no cartão são recusadas sem falar com o
gateway, o `detail` sugere o Pix e a mesma chave pode ser cobrada depois. As cobranças em andamento ocupam vaga nele até o
banco responder, e uma rede sozinha para antes do site inteiro. Um pedido com dois cartões conta duas vezes. Pix, Pix
Automático, boleto e repetições de pedidos já cobrados ou recusados não passam por ele. Só contam recusas da própria
cobrança, não as dos dados do pagador. Em todos os casos este envio não cobrou nada, mas um envio anterior da mesma
chave pode ter cobrado: quem diz é o `not_charged`.

`"not_charged": true` no erro quer dizer que o servidor tem certeza de que nem este envio nem o pedido desta chave foram
cobrados: o cliente pode trocar de chave sem risco de pagar duas vezes. **Ausente quer dizer "não se sabe"**; nunca vem
`false`. Aparece em:

- `422 privacy-outdated` e `422 total-changed`, sempre;
- `503 payment-unavailable`, quando a cobrança não chegou ao gateway ou foi recusada por ele sem ser criada, e quando a
  reserva de um dos dois cartões ficou sem resposta;
- `429 rate-limited` do freio de cartões, sempre;
- `429 rate-limited` do limite de pedidos por IP, quando a chave é válida e o servidor não tem com ela nenhum pedido
  cobrado, em andamento ou incerto. O limite geral de chamadas não consulta o pedido e nunca traz o campo.

Erros gerados pelo nginx ou pela Cloudflare nunca trazem o campo. Mesmo com `not_charged`, a chave continua presa ao corpo
original: outro corpo com ela responde `409`, então a compra alterada precisa de uma chave nova.

## `POST /api/orders/quadro`

O presente do Quadro dos Apoiadores, a página `/quadro` do QR code da festa: um valor livre, sem itens, recado nem
apelido. O header `Idempotency-Key`, o aceite, o `not_charged` e o cookie seguem as regras de `POST /api/orders`.
Abaixo, só o que muda.

```jsonc
{
  "amount": "150.00",                           // o valor do presente, que é também o total cobrado
  "frame_name": "Tio Carlos e Tia Ana",         // opcional, até 60: o nome para o quadro físico da casa
  "privacy_version": "2027-01-01",              // versão dos Termos e da Política que o convidado aceitou
  "payer": { "full_name": "...", "cpf": "00000000000", "email": "...", "phone": "11999999999" },  // nunca público
  "payment": { "method": "pix" }                // ou o credit_card, no formato de POST /api/orders
}
```

**Valor.** O mínimo é R$ 5,00, ou `min_charge` se for maior (`422 below-floor`), e o máximo é `max_order_total`
(`422 above-limit`). Quem escolhe o valor é o convidado, então `expected_total` não existe aqui.

**Nome no quadro.** É o texto que o casal vai pôr no quadro da casa. O servidor troca quebras de linha e espaços
repetidos por um espaço, tira os caracteres invisíveis e só então conta: mais de 60 responde `422 validation` no campo
`frame_name`. Ausente, `null` ou em branco dão no mesmo: o pedido fica com `frame_name: null`, e nada mostra o nome de
quem pagou no lugar. O nome nunca é público, então não passa pela moderação do mural. Um endereço de site ou uma tag
HTML voltam como foram escritos: quem exibe faz o escape.

**Pagamento.** Só `pix` e `credit_card`, com os mesmos limites de parcelas. Outra forma responde `422 validation` no
campo `payment`.

**Limite e chave.** Os envios das duas rotas somam no mesmo limite de pedidos por cliente
(`NOSSAFASE_RATE_LIMIT_ORDERS`, padrão 10 a cada 10 minutos). A chave não pode ser reaproveitada entre elas: usada em
uma, responde `409 idempotency-conflict` na outra. O `amount` e o `frame_name` entram na assinatura do corpo.

**Erros.** Os mesmos de `POST /api/orders`, menos `unknown-item`, `message-rejected`, `immortal-needs-message` e
`total-changed`, que aqui não acontecem.

`201` devolve o `OrderView` com `origin: "quadro"`, o valor em `gifts_total` e em `total`, `lines` vazio e
`immortal_tier: "none"`, e define o cookie `order_token` por 7 dias. Consultar, acompanhar por SSE, simular o pagamento
e pedir a devolução usam as rotas que já existem. O recibo por e-mail leva a `/quadro/pedido/{id}`, sem credencial: a
página só abre no navegador que pagou, enquanto o cookie durar. O pedido **nunca** vai ao mural, e o banco recusa um do
quadro que tenha recado ou apelido.

## `GET /api/orders/{id}`

`OrderView` (cookie). Usado no fallback de polling (a cada 3 s) e ao recarregar a tela. Pedido recusado ou vencido some
30 dias depois de criado e passa a responder `404`.

Pix ou Pix Automático `pending` com `pix: null`, ou boleto `pending` com `boleto: null`, é um código que o gateway não
entregou a tempo. Nesse caso o `GET` responde na hora, sem esperar o gateway, e dispara em segundo plano uma nova
consulta (no máximo uma por pedido a cada 10 s; nunca outra cobrança). O código aparece em um `GET` seguinte, e o e-mail
do boleto só entra na fila então (se estiver dentro do teto diário). O SSE não avisa dessa chegada, porque o status não
muda: enquanto o campo da forma escolhida for `null`, o cliente mantém o polling mesmo com o SSE aberto. No cartão, com
um ou dois, os dois campos são sempre `null` e não há o que esperar.

## `GET /api/orders/{id}/events`

SSE (cookie). Emite `event: status` com `data: {"status":"pending"}` ao conectar e a cada mudança; comentário
`: ping` a cada 15 s; encerra depois de emitir estado final (`paid`, `declined`, `expired`, `refunded`).
Headers `Cache-Control: no-store` e `X-Accel-Buffering: no`.

## `POST /api/refund-requests`

Pedido de devolução do valor inteiro. Não usa cookie: código do pedido e e-mail do pagamento, juntos, identificam quem
pede. O e-mail é comparado sem diferenciar maiúsculas.

```jsonc
{
  "order_id": "0198...", "email": "...",
  "reason": "wrong_amount",   // duplicate | wrong_amount | site_failure | unrecognized | changed_mind | other
  "comment": "..."            // opcional, até 500 caracteres; só o casal lê
}
// 200
{ "method": "pix", "refund": { "state": "awaiting_couple", "requested_at": "..." } }
```

| `state` | Quando |
| --- | --- |
| `awaiting_couple` | Pix, Pix Automático e boleto, ou cartão cujo estorno automático falhou: o casal decide e estorna no painel do Asaas |
| `in_progress` | Cartão, um ou dois: o site pede o estorno ao Asaas sozinho e espera a confirmação |
| `closed` | O casal encerrou sem devolver |
| `done` | O pedido está `refunded` |

- Código que não existe, e-mail que não confere e pedido com os dados apagados dão a mesma resposta: `404 not-found`.
- Pedido que não foi pago, ou que já foi estornado sem passar por aqui: `409 refund-unavailable`.
- Cada pedido tem no máximo um pedido de devolução. Repetir responde `200` com a situação atual, sem mudar o motivo nem
  mandar outro e-mail.
- Pedir não muda o pedido: ele segue `paid`, com o recado no mural, até o webhook do estorno.
- No cartão, o gateway fora do ar é tentado de novo por até 1 dia. Recusa, falta de resposta além disso ou estorno aceito
  e não confirmado em 2 dias passam o caso ao casal (`awaiting_couple`), com um e-mail.
- Com dois cartões são dois estornos, e o pedido só vira `refunded` quando os dois são confirmados.
- No Pix Automático, só se devolve o que já foi pago: o casal estorna no painel do Asaas cada parcela paga, com
  confirmação por código. Quando todas as pagas voltam, o pedido vira `refunded` e o servidor cancela sozinho a
  autorização no Asaas, tentando até conseguir. Para parar os débitos antes disso, o convidado cancela no aplicativo do
  banco, ou o casal, em `DELETE /api/admin/orders/{order_id}/pix-automatic`.
- O e-mail de devolução concluída traz só o valor de fato devolvido.
- No boleto não há conta de origem para onde devolver: o Asaas pede ao convidado a conta que vai receber. O site não
  recebe esse dado.
- Há um limite próprio por cliente: `429 rate-limited`, sem relação com o limite de pedidos.

## `GET /api/mural?before=<uuid>&limit=<1..50, padrão 20>`

```jsonc
{
  "hall_of_fame": [MuralEntry],   // todos os gold e legendary, legendary primeiro, sem limite; vazio quando há `before`
  "entries": [MuralEntry],        // tier common, mais recentes primeiro
  "next_before": "uuid|null"
}
// MuralEntry: { "id", "nickname", "message", "item_names": ["..."], "tier": "common|gold|legendary", "published_at" }
```

`id` é próprio do mural (não é o do pedido). Só aparece recado de pedido pago, com mensagem e não oculto. `nickname`
nunca é nulo aqui: quem não informou apelido aparece como `Anônimo`. Pedido do quadro não tem recado e nunca aparece.
**Nunca** há valor nem percentual.

## `POST /api/webhooks/asaas`

Header `asaas-access-token` comparado em tempo constante (401 se errado). Idempotente por `event.id`; o efeito é
idempotente por pedido. Responde sempre `200 {"received": true}` depois de persistir, inclusive para eventos
desconhecidos ou sem pedido correspondente (senão a fila do Asaas pausa). Corpo ilegível responde `422 validation` de
propósito: a fila pausa e guarda o aviso, em vez de um pagamento se perder calado.

| Evento | Efeito |
| --- | --- |
| `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED` | `pending`/`expired`/`declined` → `paid`; publica o recado, se houver; enfileira e-mails |
| `PAYMENT_OVERDUE`, `PAYMENT_DELETED` | `pending` → `expired` |
| `PAYMENT_REPROVED_BY_RISK_ANALYSIS`, `PAYMENT_CREDIT_CARD_CAPTURE_REFUSED` | `pending` → `declined` |
| `PAYMENT_REFUNDED` | → `refunded` (final); tira o recado do mural; se estava `paid`, avisa o convidado por e-mail |
| `PAYMENT_CHARGEBACK_REQUESTED` | → `refunded` (final); tira o recado do mural, sem e-mail |

Correlação por `payment.externalReference` (id do pedido) e, se faltar, por `payment.id` ou `payment.installment`.
Valor divergente do esperado não confirma: registra alerta. No parcelado, cada parcela gera evento próprio.

Com dois cartões, cada cobrança tem a referência `<id do pedido>/1` ou `<id do pedido>/2`, e a tabela não se aplica: quem
cobra, confirma e recusa é o site. Só contam `PAYMENT_REFUNDED` e `PAYMENT_CHARGEBACK_REQUESTED` das cobranças ativas de
um pedido `paid`, que vira `refunded` quando o dinheiro dos dois cartões voltou (avisos de outras cobranças, como uma
reserva anterior solta, registram `other_charge_returned` e são ignorados). Se voltou só o de um, ele segue `paid`, com
`one_card_returned` no log (trazendo `position` `1` ou `2`).

No **Pix Automático**, a tabela acima vale por parcela:

| Evento | Efeito na parcela | Efeito no pedido |
| --- | --- | --- |
| `PAYMENT_CONFIRMED`, `PAYMENT_RECEIVED` | → `paid`; soma em `installments_paid` e `paid_amount` | Na 1ª, `paid`: publica o recado e enfileira os e-mails |
| `PAYMENT_OVERDUE`, `PAYMENT_DELETED` | Da 2ª em diante, em `created` → `refused`, com `pix_auto_alert` ao casal | Na 1ª, `pending` → `expired` |
| `PAYMENT_REFUNDED`, `PAYMENT_CHARGEBACK_REQUESTED` | → `refunded`, mesmo que o aviso do pagamento chegue depois | `refunded` só quando todas as parcelas pagas voltaram: tira o recado do mural, avisa o convidado (só no `PAYMENT_REFUNDED`) e cancela a autorização |

E há os avisos próprios da forma, que também precisam ser assinados:

| Evento | Efeito |
| --- | --- |
| `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED` | Autorização → `active`. Se o `PAYMENT_RECEIVED` da 1ª parcela ainda não chegou, confirma também a parcela e o pedido (`paid`) |
| `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED` | Autorização → `refused` e parcelas `scheduled` → `cancelled`. Pedido `pending` → `expired`; com a 1ª parcela paga, ele segue `paid` e saem `pix_auto_stopped` (convidado) e `pix_auto_alert` (casal) |
| `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED` | O mesmo, com a autorização em `cancelled`. Os e-mails só saem se faltava parcela por pagar |
| `PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED` | Autorização → `expired` e parcelas `scheduled` → `cancelled`. Pedido `pending` → `expired`; no `paid` com parcela em aberto, saem os mesmos dois e-mails |
| `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED` | Guarda o código do agendamento do débito. Parcela `scheduled` → `created` |
| `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED` | Parcela → `refused` e `pix_auto_alert` ao casal |
| `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CANCELLED` | Parcela → `cancelled` e `pix_auto_alert` ao casal |

`PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CREATED`, `PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CREATED` e
`PIX_AUTOMATIC_RECURRING_ELIGIBILITY_UPDATED` são recebidos e ignorados: não é preciso assiná-los.

O `pix_auto_alert` de uma parcela só sai com a autorização `active`: depois que ela acaba, o casal já sabe que o
resto não vem, e a parcela que vence ou é excluída vira `cancelled`. Se a resposta da criação se perder e sobrarem
duas autorizações do mesmo pedido, vale a que o convidado ativar, e os avisos da outra são ignorados.

As parcelas `2..N` são achadas pela referência `<id do pedido>/p<n>`. A 1ª e a autorização, que o Asaas cria sem ela, por
`contractId`, código da autorização ou do cliente. Uma parcela debitada depois de o pedido virar `refunded`, antes de o
cancelamento da autorização valer, é registrada como `paid`, entra em `received_total` e o casal é avisado; o pedido
segue `refunded`.

`refunded` é final mesmo quando o casal ganha a contestação do cartão: o `PAYMENT_CONFIRMED` ou `PAYMENT_RECEIVED` que o
Asaas manda em seguida não muda o pedido, só registra um aviso no log. Estorno parcial (`PAYMENT_PARTIALLY_REFUNDED`) não
tem efeito. Nos dois casos vale o extrato do Asaas.

## Admin (`/api/admin/*`)

Autenticação por código numérico de 6 dígitos enviado por e-mail (allowlist fechada via `NOSSAFASE_COUPLE_EMAILS` e
`NOSSAFASE_PLANNER_EMAILS`; sem tela de cadastro). A sessão fica no cookie `nossafase_admin_session` (`HttpOnly`,
`Secure` em produção, `SameSite=Lax`, `Path=/`, TTL de 24 horas). Sem sessão válida: `401 unauthorized`. Papel sem
permissão na rota: `403 forbidden`.

### Autenticação (`/api/admin/auth/*`)

- `POST /api/admin/auth/request-code` `{ "email": "..." }` → `202 Accepted` `{ "received": true }`. Seta cookie
  `nossafase_admin_login` (`HttpOnly`, `Secure` em produção, `SameSite=Strict`, `Path=/api/admin/auth`, TTL de 10 min)
  com o ID do desafio. Resposta sempre genérica para não enumerar e-mails; se estiver na allowlist, envia o código por
  e-mail (guarda apenas HMAC-SHA256, máximo de 5 tentativas). Rate limit próprio (`NOSSAFASE_RATE_LIMIT_LOGIN`)
- `POST /api/admin/auth/verify-code` `{ "email": "...", "code": "123456" }` → `200` `{ "email", "role": "couple" | "planner" }`.
  Exige o cookie `nossafase_admin_login` do mesmo navegador. Cria sessão em `admin_sessions`, limpa o cookie do desafio
  e seta `nossafase_admin_session`. Erro/expirado/excesso de tentativas: `401 unauthorized`
- `POST /api/admin/auth/logout` → `204 No Content`. Revoga a sessão atual no banco e apaga `nossafase_admin_session`
- `GET /api/admin/auth/me` → `200` `{ "email", "role": "couple" | "planner" }` (exige sessão válida; qualquer papel)

### Rotas exclusivas dos noivos (`role = couple`; `planner` recebe `403 forbidden`)

- `GET /api/admin/summary` → `{ "paid_total", "received_total", "gifts_total", "immortal_total", "paid_orders",
  "pending_orders", "refunded_orders", "open_refunds", "items": [{ "item_id", "name", "total", "contributions" }] }`.
  `paid_total` soma o valor bruto total dos pedidos `paid`, com as parcelas do `pix_automatic` que ainda vão vencer;
  `received_total`, só o que já entrou: no `pix_automatic`, as parcelas em `paid`, inclusive a debitada depois de o
  pedido virar `refunded`. Nenhum dos dois desconta taxas nem estornos parciais. `open_refunds` conta só as devoluções
  `awaiting_couple`. Os presentes do quadro entram nas contagens e em todos os totais, menos no `immortal_total`, que é
  dos recados, e em `items`, que é dos presentes da lojinha
- `GET /api/admin/orders?before=&limit=` → `{ "orders": [AdminOrder], "next_before" }`, com `AdminOrder` = `{ "id",
  "status", "origin", "frame_name", "nickname", "payer_name", "payer_email", "message", "immortal_tier", "total",
  "method", "installments", "lines": [{ "item_id", "name", "amount", "percent": "10.00" }], "created_at", "paid_at",
  "privacy_version", "privacy_accepted_at", "anonymized_at", "cards": [{ "amount", "installments" }],
  "pix_automatic": null | { ... }, "charge_ids": ["..."], "refund": null | { "state", "requested_at", "reason",
  "comment", "closed_at" } }`. `origin`, `cards` e `pix_automatic` são os mesmos do `OrderView`. `charge_ids` traz os
  códigos das cobranças (ou dos parcelamentos) no gateway: nenhum, se não houve cobrança; um; dois, com dois cartões;
  ou, no `pix_automatic`, o da autorização e o de cada parcela já criada (até 13). `limit` vai de 1 a 100 (padrão 50).
  São nulos: `frame_name` na lojinha ou se veio em branco; `nickname` e `message` sem recado; `payer_name`,
  `payer_email` e `frame_name` depois da anonimização, assim como `reason` e `comment` da devolução; os dois campos do
  aceite em pedidos anteriores a ele; `pix_automatic` fora da forma `pix_automatic`
- `DELETE /api/admin/orders/{order_id}/pix-automatic` → o `AdminOrder` atualizado. Cancela a autorização no Asaas
  (`DELETE /v3/pix/automatic/authorizations/{id}`), que passa a `cancelled`, com o motivo `CANCELLED_BY_ADMIN` gravado no
  banco, e as parcelas `scheduled` viram `cancelled`. O pedido `pending` vira `expired`; o `paid` com parcela em aberto
  segue `paid`, e o convidado recebe `pix_auto_stopped`. O que já foi pago não é devolvido. Erros: `404 not-found`;
  `409 pix-automatic-unavailable`, se o pedido não é de Pix Automático ou a autorização já acabou;
  `503 payment-unavailable`, se o Asaas não respondeu ou recusou: nada muda no site, e dá para repetir. Uma recusa `400`
  do Asaas só vale como sucesso se a consulta mostrar a autorização já encerrada
- `GET /api/admin/refunds` → `{ "open": [AdminOrder], "finished": [AdminOrder] }`. `open` traz todas as devoluções em
  `awaiting_couple` ou `in_progress`, as mais antigas primeiro; `finished`, as 50 últimas em `closed` ou `done`
- `PATCH /api/admin/refunds/{order_id}` `{ "closed": true }` → o `AdminOrder` atualizado. Encerra sem devolver; `false`
  reabre. É idempotente e não manda e-mail: quem responde ao convidado é o casal. Sem pedido de devolução, `404`; com o
  estorno em andamento ou já feito, `409 refund-unavailable`
- `GET /api/admin/mural?before=&limit=` → `{ "entries": [MuralEntry + { "hidden": bool, "order_id" }], "next_before" }`
- `PATCH /api/admin/mural/{id}` `{ "hidden": true }` → a entrada atualizada
- `GET /api/admin/buyers?before=&limit=&q=&status=` → `{ "buyers": [Buyer], "next_before": string | null }`, com
  `Buyer` = `{ "id", "email", "full_name", "phone", "has_paid_order", "orders_count", "last_order_status",
  "last_order_at", "linked_family_id", "created_at" }`. Ordenado por `(last_order_at DESC, id DESC)`; `before` usa
  cursor `<microssegundos>_<uuid>`. `q` busca sem acento por nome/e-mail e, só quando o texto parece um telefone
  (dígitos, espaços e `( ) + - .`), também pelos dígitos do telefone; `status` filtra por `paid` ou `unpaid`
- `PATCH /api/admin/buyers/{buyer_id}` `{ "full_name": "...", "phone": "11999999999" }` → o `Buyer` atualizado (`404`
  se não existir)
- `DELETE /api/admin/buyers/{buyer_id}` → `204 No Content` (`404` se não existir). Exclui o registro em `buyers` sem
  alterar pedidos históricos
- `POST /api/admin/buyers/{buyer_id}/promote` `{ "list_status": "invited" | "waitlist", "priority": 1..4, "group_name": "...", "max_slots": 1..30, "internal_notes": null }`
  → `201 Created` `{ "buyer_id", "linked_family_id", "family": AdminGuestFamily }`. Cria a família e o responsável a
  partir do comprador e grava `buyers.linked_family_id`. Se já vinculado: `409 buyer-already-linked`
- `DELETE /api/admin/orders/{id}/personal-data` → o `AdminOrder` já anonimizado. Atende o pedido do titular (LGPD,
  art. 18): apaga, sem volta, nome, e-mail, apelido, recado, nome no quadro, código Pix, boleto, código do cliente
  no Asaas, a assinatura do corpo, a credencial de acompanhamento e os e-mails do pedido, tira o recado do mural e remove
  o registro correspondente em `buyers` quando não restar outro pedido identificado daquele e-mail. Ficam os valores
  (inclusive o de cada cartão e o cronograma do Pix Automático), os itens, as datas, o registro do aceite e os
  identificadores da cobrança no gateway, para a conciliação, e a situação da devolução, sem o motivo nem o comentário.
  Id desconhecido responde `404`; pedido `pending`, `409 order-pending`: espere ele ser pago ou vencer.

  Uma exceção: o código do cliente no Asaas (`pix_automatic_plans.customer_id`) fica enquanto o pedido estiver `paid`, a
  autorização `active` e houver parcela `scheduled`, porque sem ele não dá para criá-la. Some sozinho quando a última é
  criada ou a autorização acaba. Não identifica ninguém fora do Asaas e não aparece em nenhuma resposta da API.

  É idempotente: repetir devolve o mesmo pedido, com o `anonymized_at` da primeira vez. Os dados saem das tabelas do
  banco em uma transação só, antes da resposta: se ela for `500`, repita a chamada. Eles ainda existem por um tempo nos
  backups e em sobras internas do banco, como explica o
  [`LGPD_COMPLIANCE.md`, seção 4](LGPD_COMPLIANCE.md#4-quando-um-convidado-pede-algo-arts-18-a-20).

  Dali em diante o cookie do convidado recebe `404`, e a chave de idempotência do pedido, `409`. Se o pagamento chegar
  depois, o pedido vira `paid` sem recado e sem recibo por e-mail; o casal é avisado, sem dados pessoais

### Rotas compartilhadas (`role = couple` e `role = planner`)

- `GET /api/admin/event-settings` → `EventSettings` (`target_capacity`, `weight_adult`, `weight_child`, `weight_baby`,
  `age_label_baby`, `age_label_child`, `age_label_adult`, `updated_at`)
- `PATCH /api/admin/event-settings` → atualiza capacidade, pesos decimais do buffet (`0.00..2.00`) e rótulos das faixas
  etárias
- `GET /api/admin/rsvp-rounds` → `{ "rounds": [RsvpRound] }`
- `POST /api/admin/rsvp-rounds` `{ "name": "...", "activate": true | false }` → `201 Created` `RsvpRound`
- `POST /api/admin/rsvp-rounds/{round_id}/activate` → `200` `RsvpRound` (torna a rodada ativa; confirmados em rodadas
  anteriores passam a aparecer como aguardando reconfirmação)
- `GET /api/admin/guests/summary` → `GuestSummary` com contadores duplos: vagas ponderadas pela regra do buffet
  (`buffet_confirmed_slots`, `buffet_pending_slots`, `buffet_committed_slots`, `buffet_remaining_slots` vs.
  `target_capacity`), total físico de pessoas (`physical_confirmed`, `physical_pending`, `physical_declined`,
  `physical_total`), quebras por faixa (`adult`, `child`, `baby`), `awaiting_reconfirmation`, `waitlist_families`,
  `waitlist_people` e `active_round`
- `GET /api/admin/guests/families?list_status=&group=&priority=&q=&rsvp_status=&needs_reconfirmation=` →
  `{ "families": [AdminGuestFamily], "active_round": RsvpRound, "settings": EventSettings }`
- `POST /api/admin/guests/families` → `201 Created` `AdminGuestFamily` (gera `invite_code` único de 8 chars sem `0/O/1/I`
  e `qr_token` opaco; `qr_token` nunca sai na API de listagem)
- `PATCH /api/admin/guests/families/{family_id}` → `200` `AdminGuestFamily` (`409 slots-exceeded` se `max_slots` for
  menor que a quantidade atual de membros)
- `POST /api/admin/guests/families/{family_id}/promote` → `200` `AdminGuestFamily` (`waitlist` → `invited` + `promoted_at`)
- `DELETE /api/admin/guests/families/{family_id}` → `204 No Content`
- `POST /api/admin/guests/families/{family_id}/members` → `201 Created` `AdminGuestMember` (`409 slots-exceeded` ou
  `409 head-already-exists`; adultos exigem telefone BR de 10–11 dígitos)
- `PATCH /api/admin/guests/members/{member_id}` → `200` `AdminGuestMember` (permite reativar membro `declined`).
  Só mudar o `rsvp_status` conta como resposta: com o mesmo valor, `last_confirmed_round_id` e `last_responded_at` ficam
  como estavam
- `DELETE /api/admin/guests/members/{member_id}` → `204 No Content`
- `GET /api/admin/guests/template.xlsx` → planilha modelo pronta (`.xlsx`)
- `POST /api/admin/guests/import/preview?filename=` → corpo bruto `.xlsx` ou `.csv` (até 5 MB no Nginx e no backend);
  retorna `ImportPreview` (`rows_checked`, `new_families`, `updated_families`, `new_members`, `updated_members`,
  `errors`) sem gravar (`422 invalid-spreadsheet` se corrompido ou formato inválido)
- `POST /api/admin/guests/import/commit?filename=` → grava em transação única e retorna `ImportCommitResult`. Um erro em
  qualquer linha recusa tudo (`422 validation`)
- Regras da importação, iguais na prévia e na gravação:
  - **Família**: vale o `Codigo_Convite`, que vem na exportação; código desconhecido é erro de linha. Sem ele, vale o nome
    (sem acento nem maiúscula), e nome usado por mais de uma família é erro de linha
  - **Pessoa**: vale o nome dentro da família. O telefone só identifica alguém cujo nome foi corrigido, com o mesmo
    primeiro nome: o dono do número não pode aparecer com o próprio nome na planilha, ter outra faixa etária nem dividir
    o número com outro candidato
  - **Coluna ausente ou célula vazia** não muda quem já existe. Os padrões (`convidado`, prioridade 2, grupo `Geral`,
    adulto) só valem para quem é novo. Exceção: `Telefone` é obrigatório em toda linha de adulto ou sem faixa etária
  - **Chefe**: um `S` em outra pessoa troca o chefe. Sem nenhum `S`, ou com o atual também marcado, ele continua
  - Passar de espera para convidado preenche `promoted_at`
  - Limites do arquivo: 2.000 linhas, 50 colunas e 10 MB descompactados
- `GET /api/admin/guests/export?format=xlsx|csv&list_status=&group=` → download `.xlsx` ou `.csv` (com proteção contra
  injeção de fórmula em planilhas)
- `POST /api/admin/whatsapp/dispatch` `{ "template_name": "convite_inicial" | "lembrete_rodada" | "vespera_qrcode", "recipient_filter": "all_invited" | "pending_in_round" | "confirmed", "include_qr_image_header": false }`
  → `200` `DispatchWhatsAppResult` (`template_name`, `trigger_type`, `round_id`, `targeted`, `sent`, `failed`,
  `skipped_declined`, `skipped_opt_out`, `skipped_no_phone`). Cada mensagem é gravada como `queued` antes do envio; se
  a gravação falhar, aquele destinatário não recebe, conta em `failed`, e o disparo segue com os outros. Envia para todos os membros com telefone cadastrado das
  famílias em `invited`, ignorando automaticamente `declined` e `whatsapp_opt_out = true`. O link enviado leva sempre
  para `/convite?c={invite_code}&m={member_id}`. Quando `template_name = "vespera_qrcode"` e
  `include_qr_image_header = true`, envia também o PNG do QR Code como cabeçalho de imagem do template Meta
- `GET /api/admin/whatsapp/messages?before=&limit=&family_id=&status=` → `{ "provider": "mock" | "meta", "messages": [WhatsAppMessage], "next_before": string | null }`.
  Histórico paginado com cursor `<microssegundos>_<uuid>`. `status` `queued` é a mensagem cujo resultado de envio ainda
  não foi gravado
- `POST /api/admin/checkin/pins` `{ "label": "Equipe Recepção - Entrada" }` → `201 Created` `IssuedCheckinPin`
  (`pin` numérico de 8 dígitos retornado uma única vez + `record`: `CheckinPin` válido por 24 horas; o banco armazena
  apenas o hash HMAC-SHA256 em `checkin_pins.pin_hash`)
- `GET /api/admin/checkin/pins` → `{ "pins": [CheckinPin] }` (nunca retorna o PIN em texto puro)
- `DELETE /api/admin/checkin/pins/{pin_id}` → `204 No Content` (revoga o PIN imediatamente; `404` se inexistente)
- `GET /api/admin/checkin/summary` → `CheckinSummary` (`checked_in_members`, `expected_confirmed_members`,
  `total_invited_members`, `exceptional_count`, `exceptional_entries`, `recent_events`)

## Check-in offline da recepção (`/api/checkin/*`)

Acesso estritamente isolado das rotas `/api/admin/*`. Usa o cookie `nossafase_checkin_session` (`HttpOnly`, `Secure` em
produção, `SameSite=Lax`, `Path=/api/checkin`, validade até `expires_at` do PIN). Um cookie de check-in sempre recebe
`401` em `/api/admin/*`, e revogar ou expirar o PIN invalida a sessão imediatamente.

- `POST /api/checkin/auth` `{ "pin": "1234-5678" }` → `200` `CheckinSession` (`pin_id`, `operator_label`, `expires_at`)
  + cookie `nossafase_checkin_session`. Protegido pelo bucket de rate limit `NOSSAFASE_RATE_LIMIT_LOGIN` (`401` para PIN
  inválido, revogado ou expirado)
- `POST /api/checkin/logout` → `204 No Content` (limpa o cookie `nossafase_checkin_session`)
- `GET /api/checkin/snapshot` → `200` `CheckinSnapshot` (`server_time`, `operator_label`, `families` não arquivadas com
  `invite_code`, `qr_code_hash = sha256("NF1:" + qr_token)`, `list_status`, `members` e último estado de check-in, além
  de `exceptional_entries`). Salvo em IndexedDB (`nossafase.checkin`) para operação 100% offline na tela `/checkin`
- `POST /api/checkin/sync` `{ "events": [SyncCheckinEventInput], "since": timestamptz | null }` → `200`
  `CheckinSyncResult` (`accepted_ids`, `delta_events`, `delta_truncated`, `server_time`). Recebe lotes de até 25 eventos idempotentes por
  `event_id` (UUID v4 gerado no aparelho) com `action` em `check_in` | `undo_check_in` | `exceptional_entry` e
  `occurred_at` em UTC; conflitos multi-aparelho se resolvem pelo maior `(occurred_at, event_id)` por `member_id`.
  `delta_events` traz até 500 eventos recebidos desde 60 segundos antes de `since`: a folga cobre envios simultâneos, e o
  aparelho elimina os repetidos por `event_id`. Com `delta_truncated: true` havia mais que isso, e o aparelho deve baixar
  `GET /api/checkin/snapshot` de novo

## Webhook WhatsApp (Meta Cloud API)

- `GET /api/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=...&hub.challenge=...` → `200 text/plain` devolvendo
  `hub.challenge` quando `hub.verify_token` bate com `NOSSAFASE_META_WA_VERIFY_TOKEN` (`401 unauthorized` caso contrário)
- `POST /api/webhooks/whatsapp` → `200` `{ "received": true }`. Exige assinatura HMAC-SHA256 válida no cabeçalho
  `X-Hub-Signature-256` (`sha256=<hex>`) calculada com `NOSSAFASE_META_WA_APP_SECRET` (`401 unauthorized` antes de ler
  o JSON). Atualiza o status em `whatsapp_messages` (`sent` → `delivered` → `read` ou `failed`) sem rebaixar entregas
  já avançadas, achando a mensagem pelo id da Meta ou pelo nosso (`biz_opaque_callback_data`), e marca `guest_members.whatsapp_opt_out = true` quando recebe a palavra-chave `PARAR`.
  Aceita lotes de até 3 MB, sem limite próprio de textos nem de listas

## Convite privado (`/api/invite/*`)

Os dados privados do evento (`backend/data/event_info.json`, carregado via `NOSSAFASE_EVENT_INFO_PATH`) só são entregues
após validação do `invite_code` de uma família com `list_status = 'invited'`. A sessão usa cookie `nossafase_guest_session`
(`HttpOnly`, `Secure` em produção, `SameSite=Lax`, `Path=/api/invite`, válido até `2027-05-31T02:59:59Z`,
o fim de 30/05/2027 em Brasília).

- `POST /api/invite/enter` `{ "invite_code": "K7M2P9Q4" }` → `200` `InviteSession` (`family`, `active_round`,
  `age_labels`, `event_info`) + cookie `nossafase_guest_session`. Rate limit próprio, separado do
  login do painel (`NOSSAFASE_RATE_LIMIT_INVITE`, padrão de 60 a cada 10 minutos por IP); código inexistente ou família em
  `waitlist`/`archived` responde `404 not-found`
- `POST /api/invite/logout` → `204 No Content` (limpa o cookie `nossafase_guest_session`)
- `GET /api/invite/session` → `200` `InviteSession` (exige cookie válido; caso contrário `401 unauthorized`)
- `PUT /api/invite/rsvp` `{ "actor_member_id": uuid | null, "responses": [{ "member_id", "rsvp_status": "confirmed" | "declined", "dietary_restrictions" }], "new_companions": [{ "full_name", "age_bracket", "phone", "dietary_restrictions" }] }`
  → `200` `InviteSession`. Bloqueia com `409 rsvp-locked` tentativa de mudar membro já `declined` para `confirmed`, e com
  `409 slots-exceeded` acompanhantes acima de `max_slots`. Quando um acompanhante adulto (`is_head = false`) cadastrado
  pelo próprio Chefe da Família (`added_by = 'head_of_family'`) recusa a presença com `actor_member_id != head.id`, e o
  chefe tem telefone sem opt-out e está `confirmed` ou `pending`, dispara automaticamente o alerta
  `alerta_acompanhante_recusado` via WhatsApp Cloud API ao chefe da família.
  O alerta sai em segundo plano: a resposta não espera por ele nem muda se ele falhar
- `GET /api/invite/qr.png` e `GET /api/invite/qr.svg` → QR Code da família em PNG ou SVG (exigem cookie válido)

## Só com gateway mock (`404` caso contrário)

`POST /api/dev/orders/{id}/confirm` → `204`. O cookie `order_token` tem `Path=/api/orders/{id}` e não chega aqui;
por isso a rota só é montada com `NOSSAFASE_PAYMENT_PROVIDER=mock`, que é recusado na inicialização em produção.
Simula o webhook pelo mesmo caso de uso (inclusive a confirmação da 1ª parcela e ativação do `pix_automatic`). Com dois
cartões não é preciso chamá-la: a rotina que cobra os dois também roda com o mock. No `mock`,
`NOSSAFASE_PIX_AUTOMATIC_ENABLED` vem ligado (`true`) por padrão.

O mock decide pelo fim do número do cartão: `0002` é recusado; `0044` fica sem resposta (`201` com o pedido `pending`; em
`two_cards`, `503` com `not_charged`); `0028`, em `two_cards`, passa na reserva e é recusado na cobrança. O boleto dele
tem só zeros e nenhum banco aceita.
