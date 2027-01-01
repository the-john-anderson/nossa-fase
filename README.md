# Nossa Fase

Lista de presentes simbólicos e mural de recados do casamento de **John & Laila, 29 de Maio de 2027**. A história dos
dois em três fases de pixel art, um mural sem filtro (quase), uma lojinha sem nenhuma seriedade e um pagamento por Pix
(à vista ou parcelado com Pix Automático), boleto ou cartão com toda a seriedade do mundo. Na festa, um QR code leva ao
Quadro dos Apoiadores (`/quadro`): um presente de valor livre e um lugar, com nome gigante, no quadro da casa dos dois.
O endereço é <https://nossafase.live>.

## Rodar

Só precisa de Docker com Compose:

```bash
docker compose up --build
```

Abra <http://127.0.0.1:8080>. Pagamento e e-mail são simulados: dá para fazer um pedido inteiro sem nenhuma conta nem
chave. O banco fica na porta 5432; se ela já estiver ocupada, ponha `NOSSAFASE_DB_PORT=5433` antes do comando. Para
apagar tudo, inclusive o banco: `docker compose down --volumes`.

Quem já rodava a versão com SQLite sobe a primeira vez com `docker compose up --build --remove-orphans`, para tirar o
container de backup, e apaga os dados antigos com `docker volume rm nossafase_data nossafase_backups`. Os pedidos
antigos não passam para o banco novo.

## Desenvolver

Requer [uv](https://docs.astral.sh/uv/), Node 26 (LTS) e Docker.

```bash
# Banco em 127.0.0.1:5432, para a API e para os testes
docker compose up --detach --wait postgres

# API em http://127.0.0.1:8000
cd backend && uv sync --locked && uv run uvicorn app.main:app --reload

# Site em http://127.0.0.1:4200, com /api apontando para a API acima
cd frontend && npm ci && npm start
```

A API cria e atualiza as tabelas ao subir. Para usar outro banco, defina `NOSSAFASE_DATABASE_URL`.

O `npm ci` instala os hooks do Git. Eles checam só os arquivos do commit e chamam o
[pre-commit](https://pre-commit.com) pelo `uvx`; não rode `pre-commit install`.

| Onde | Checagens |
| --- | --- |
| `backend/` | `uv run ruff check .` · `uv run ruff format --check .` · `uv run basedpyright` · `uv run lint-imports` · `uv run pytest` |
| `frontend/` | `npm run lint` · `npm run format:check` · `npm run typecheck` · `npm test` · `npm run build` |
| `frontend/`, com o Compose no ar | `npm run e2e` |
| `scripts/` | `uv run ruff check .` · `uv run ruff format --check .` · `uv run basedpyright` · `uv run pytest` |

O `uv run pytest`, nas duas pastas, precisa do banco no ar. Cada teste cria e apaga um banco só dele, sem tocar no que
você usa. Para usar outro servidor, defina `NOSSAFASE_TEST_DATABASE_URL`, com um usuário que possa criar bancos.

Para rodar tudo de uma vez, com as mesmas 13 checagens do GitHub Actions, inclusive as de ponta a ponta:

```bash
./scripts/ci_local.sh
```

Precisa de Docker, uv, Node e Google Chrome. O site de teste, na porta 8099, e os bancos das checagens sobem à parte e
são removidos no fim. Para repetir só uma checagem, passe o nome: `./scripts/ci_local.sh e2e`. Arquivo novo só entra no
Semgrep e no Trivy depois do `git add`.

## Onde fica cada coisa

| Caminho | Conteúdo |
| --- | --- |
| `backend/` | API em Python 3.15 e FastAPI, com PostgreSQL 19. O catálogo é `backend/data/catalog.json` |
| `frontend/` | Site em Angular 22, estático, servido pelo nginx (`frontend/nginx/`) |
| `scripts/` | Prévia do WhatsApp, expurgo de dados pessoais e as checagens do CI na sua máquina |
| `docker-compose.yml` | Ambiente local, com PostgreSQL e mocks |
| `docker-compose.sandbox.yml` | Teste local com o sandbox do Asaas (e Resend opcional) |
| `docker-compose.prod.yml` | Camada de produção: PostgreSQL da Azure, Cloudflare Tunnel, Asaas e Resend |

## Documentação

- [docs/DEPLOY.md](docs/DEPLOY.md): pôr no ar, do servidor ao primeiro Pix, e cuidar depois.
- [docs/SANDBOX.md](docs/SANDBOX.md): testar Pix, Pix Automático, boleto e cartão no seu computador, com o sandbox do Asaas (e, opcionalmente, e-mails pelo Resend).
- [docs/ASSETS.md](docs/ASSETS.md): onde cada desenho, música e som é feito, e como mudar.
- [docs/LGPD_COMPLIANCE.md](docs/LGPD_COMPLIANCE.md): dados pessoais, prazos, pedidos de titulares e o que conferir antes de abrir.
- [docs/API_CONTRACT.md](docs/API_CONTRACT.md): contrato entre o site e a API.
- [docs/DATABASE.md](docs/DATABASE.md): tabelas, gravações ao mesmo tempo, migrações e acesso de agentes de IA ao banco.
- [AGENTS.md](AGENTS.md): regras para quem altera o código, pessoa ou IA.

## Licença

[MIT](LICENSE): use, copie e adapte à vontade, mantendo o aviso de direitos autorais.
