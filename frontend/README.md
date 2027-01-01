# Frontend — Nossa Fase

Angular 22 (standalone, signals, zoneless) pré-renderizado e servido como arquivos estáticos. As regras do
repositório estão em `../AGENTS.md` e o contrato da API em `../docs/API_CONTRACT.md`.

## Comandos

| Comando             | O que faz                                                                     |
| ------------------- | ----------------------------------------------------------------------------- |
| `npm ci`            | Instala pelo lockfile e ativa os hooks do Git                                 |
| `npm start`         | Desenvolvimento em `http://localhost:4200`, com `/api` indo para a porta 8000 |
| `npm run lint`      | ESLint, incluindo templates e acessibilidade                                  |
| `npm run format`    | Prettier (`format:check` só confere)                                          |
| `npm run typecheck` | `tsc --noEmit` do app, dos testes e do e2e                                    |
| `npm test`          | Vitest com cobertura mínima                                                   |
| `npm run build`     | Gera `dist/nossa-fase/browser/`                                               |
| `npm run e2e`       | Playwright contra um site no ar                                               |

## Variáveis de ambiente

- `SITE_URL` (build): origem pública, sem caminho, como `https://nossafase.live`. `scripts/finalize-build.mjs`
  troca `https://example.invalid` por ela nas metatags Open Graph. O WhatsApp só mostra a prévia com a URL certa.
- `LEGAL_*` (build): quem responde pelos dados pessoais, em `/privacidade` e `/termos`. A lista está em
  `scripts/site-config.mjs`. Com `SITE_URL` em https, o nome e o e-mail são obrigatórios.
- `E2E_BASE_URL` (e2e): padrão `http://127.0.0.1:8080`.
- `CI`: usa o Chromium do Playwright no e2e e não instala hooks.

## Saída do build

`/`, `/lojinha`, `/mural`, `/quadro`, `/privacidade` e `/termos` são pré-renderizados (`index.html` em cada
pasta). As outras rotas (`/mochila`, `/pedido/:id`, `/devolucao`, `/admin` e desconhecidas) usam
`index.csr.html`. No nginx: `try_files $uri $uri/index.html /index.csr.html`. O único script inline é o de
`src/index.html`, que evita piscar a tela PRESS START ao recarregar; `nginx/csp.mjs` o libera pelo hash.
`'unsafe-inline'` só existe em `style-src`.

Só o Quadro dos Apoiadores aparece em buscadores. O resto do site sai com `noindex`, e `public/robots.txt`
libera apenas `/quadro` e os arquivos de que a página precisa. Por isso `/quadro/pedido/:id` tem um fallback
próprio no nginx, `quadro.csr.html`: uma cópia de `index.csr.html` sem o `noindex`.

O último passo do build, `scripts/finalize-build.mjs`, faz essa cópia, anuncia no HTML o código de cada página
de entrada (`modulepreload`) e para tudo se:

- faltar uma das páginas pré-renderizadas ou o `index.csr.html`;
- o `robots` de uma página não for o esperado;
- um valor de `LEGAL_*` não aparecer em `/privacidade` e em `/termos`;
- o JavaScript usar uma chave `nossafase.*` que `/privacidade` não declara;
- o código de uma página de entrada (`app-home` ou `app-quadro`) não estiver em um arquivo só.

## Organização

- `src/styles/`: tokens (cor, forma, elevação, movimento), tema do Tailwind e utilitários pixel art.
- `src/app/core/`: dinheiro em centavos, cliente da API, acompanhamento de pedido, stores e áudio.
- `src/app/shared/`: componentes `pm-*` e diretivas de movimento. Importe de `shared/index.ts`.
- `src/app/shell/`: pílulas flutuantes, botões de som e rodapé.
- `src/app/features/`: uma pasta por funcionalidade.

CPF, nome completo, e-mail e cartão nunca entram em store, `localStorage` ou log: vão do formulário direto para
`ApiClient.createOrder`, na Mochila, ou `ApiClient.createQuadroOrder`, no Quadro dos Apoiadores.

O quadro não lê nem muda a Mochila. O valor e o nome escritos nele ficam só em memória, no `QuadroSessionStore`;
para o `localStorage` vão o código do pedido e uma chave aleatória contra cobrança repetida.

## Hooks

O husky é o dono do `core.hooksPath`. `.husky/pre-commit` roda lint-staged e `tsc` quando há arquivos de
`frontend/` no commit e, em seguida, chama o `pre-commit` do repositório via `uvx`. Não rode `pre-commit install`.
