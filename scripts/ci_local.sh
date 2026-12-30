#!/usr/bin/env bash
# Roda nesta máquina as mesmas 13 checagens do GitHub Actions, inclusive as de ponta a ponta (E2E).
#
#   ./scripts/ci_local.sh                 tudo
#   ./scripts/ci_local.sh backend-testes  só as checagens citadas (os nomes estão em ALL, abaixo)
#
# Precisa de Docker, uv, Node e Google Chrome. O site de teste sobe num projeto Compose próprio (nossafase-ci), com
# porta, imagens e banco só dele, e a suíte do backend usa um PostgreSQL à parte. Tudo é removido no fim: o site e o
# banco que já estiverem no ar não são tocados.
#
# Variáveis opcionais:
#   CI_LOCAL_JOBS  checagens ao mesmo tempo (padrão: 4)
#   CI_LOCAL_PORT  porta do site de teste (padrão: 8099)
#   BASE_REF       branch de comparação da cobertura das linhas alteradas (padrão: main)

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JOBS="${CI_LOCAL_JOBS:-4}"
PORT="${CI_LOCAL_PORT:-8099}"
BASE_REF="${BASE_REF:-main}"
BASE_URL="http://127.0.0.1:${PORT}"
PROJECT=nossafase-ci
POSTGRES="$PROJECT-postgres-testes"

# O Compose não lê o .env do projeto: os testes não podem depender dos dados de produção.
export COMPOSE_ENV_FILES=/dev/null
# Porta 0 = qualquer uma livre: o banco do site de teste não disputa a 5432 com o de desenvolvimento.
export NOSSAFASE_IMAGE_TAG=ci NOSSAFASE_PORT="$PORT" NOSSAFASE_DB_PORT=0 SITE_URL="$BASE_URL"
export HUSKY=0 NG_CLI_ANALYTICS=false

# As que usam o site no ar ficam por último e em sequência, para não disputar CPU com as outras.
PARALLEL=(backend-qualidade backend-testes scripts frontend-qualidade frontend-testes frontend-build
  pip-audit npm-audit semgrep gitleaks config imagens)
ALL=("${PARALLEL[@]}" e2e)

WORK="$(mktemp -d)"
mkdir "$WORK/repo" "$WORK/trivy"

compose() { docker compose --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" -p "$PROJECT" "$@"; }

STARTED_COMPOSE=""
STARTED_POSTGRES=""
cleanup() {
  if [ -n "$STARTED_POSTGRES" ]; then
    docker rm --force --volumes "$POSTGRES" >/dev/null 2>&1 || printf 'Aviso: sobrou o contêiner %s.\n' "$POSTGRES" >&2
  fi
  if [ -n "$STARTED_COMPOSE" ]; then
    compose down --volumes --rmi all >/dev/null 2>&1 || printf 'Aviso: sobrou algo do projeto %s.\n' "$PROJECT" >&2
  fi
  # O Trivy grava o cache como root dentro do contêiner.
  docker run --rm --network none -v "$WORK/trivy:/cache" --entrypoint sh "$(pinned security TRIVY_IMAGE)" \
    -c 'rm -rf /cache/*' >/dev/null 2>&1 || printf 'Aviso: sobrou cache do Trivy em %s.\n' "$WORK" >&2
  rm -rf "$WORK"
}

# Versões e digests têm uma fonte só: os workflows do CI.
pinned() {
  local value
  value="$(sed -n "s/^ *$2: \([^ ]*\).*/\1/p" "$ROOT/.github/workflows/$1.yml" | head -n 1)"
  [ -n "$value" ] || {
    printf '%s não encontrado em .github/workflows/%s.yml\n' "$2" "$1" >&2
    return 1
  }
  printf '%s' "$value"
}

# O banco da suíte do backend e dos scripts, igual ao do CI: em memória e em uma porta livre.
start_postgres() {
  local image tries=0
  image="$(sed -n 's/^ *image: \(.*postgres:.*\)$/\1/p' "$ROOT/.github/workflows/ci-backend.yml" | head -n 1)"
  docker run --detach --name "$POSTGRES" --publish 127.0.0.1::5432 --tmpfs /var/lib/postgresql \
    --env POSTGRES_USER=nossafase --env POSTGRES_PASSWORD=nossafase \
    --env POSTGRES_INITDB_ARGS="--encoding=UTF8 --locale-provider=builtin --builtin-locale=C.UTF-8 \
--set=max_connections=300 --set=fsync=off --set=synchronous_commit=off --set=full_page_writes=off" \
    "$image" >/dev/null
  STARTED_POSTGRES=1
  until docker exec "$POSTGRES" pg_isready --host=127.0.0.1 --username=nossafase --quiet; do
    tries=$((tries + 1))
    [ "$tries" -lt 150 ] || {
      printf 'O PostgreSQL dos testes não respondeu em 30 s.\n' >&2
      return 1
    }
    sleep 0.2
  done
  NOSSAFASE_TEST_DATABASE_URL="postgresql://nossafase:nossafase@$(docker port "$POSTGRES" 5432/tcp)/postgres"
  export NOSSAFASE_TEST_DATABASE_URL
}

# O "npm ci" do CI, sem apagar o node_modules que um "ng serve" aberto esteja usando.
check_node_modules() {
  node - <<'JS'
const read = (file) => JSON.parse(require("node:fs").readFileSync(file, "utf8")).packages;
const wanted = read("package-lock.json");
const installed = read("node_modules/.package-lock.json");
const wrong = Object.keys(wanted).filter((name) =>
  name && !(wanted[name].optional && !installed[name]) && installed[name]?.version !== wanted[name].version);
if (wrong.length > 0) {
  console.error(`node_modules difere do package-lock.json (${wrong.length} pacotes). Rode: npm ci`);
  process.exit(1);
}
JS
}

check_backend-qualidade() {
  cd "$ROOT/backend"
  uv sync --locked
  uv run --no-sync ruff check .
  uv run --no-sync ruff format --check .
  uv run --no-sync basedpyright
  uv run --no-sync lint-imports
  uv run --no-sync deptry .
  uv run --no-sync vulture
  uv run --no-sync python -m slotscheck -m app
}

check_backend-testes() {
  cd "$ROOT/backend"
  uv sync --locked
  PYTHONDEVMODE=1 uv run --no-sync pytest
  uv run --no-sync diff-cover coverage.xml --compare-branch="origin/${BASE_REF}" --fail-under=90
}

check_scripts() {
  cd "$ROOT/scripts"
  uv sync --locked
  uv run --no-sync ruff check .
  uv run --no-sync ruff format --check .
  uv run --no-sync basedpyright
  uv run --no-sync pytest
  uv run --no-sync python generate_og_image.py --check
  docker run --rm --network none -v "$ROOT:/mnt:ro" "$(pinned ci-backend SHELLCHECK_IMAGE)" -x \
    scripts/ci_local.sh scripts/tests/nginx_hardening_test.sh
}

check_frontend-qualidade() {
  cd "$ROOT/frontend"
  check_node_modules
  npm run lint
  npm run format:check
  npm run typecheck
}

check_frontend-testes() {
  cd "$ROOT/frontend"
  check_node_modules
  npm test
}

check_frontend-build() {
  cd "$ROOT/frontend"
  check_node_modules
  # Como no CI, sem SITE_URL.
  env -u SITE_URL npm run build
}

audit_python() {
  local project="$1" requirements="$WORK/$1.txt"
  shift
  uv export --project "$ROOT/$project" --locked --quiet --all-groups --no-emit-project \
    --format requirements-txt --output-file "$requirements"
  uv run --no-sync pip-audit --strict --disable-pip --require-hashes --requirement "$requirements" "$@"
}

check_pip-audit() {
  cd "$ROOT/backend"
  uv sync --locked
  audit_python backend
  # Mesma exceção do CI, explicada em .github/workflows/security.yml.
  audit_python scripts --ignore-vuln CVE-2026-137940
}

check_npm-audit() {
  cd "$ROOT/frontend"
  npm audit --package-lock-only --audit-level=high
  npm audit --package-lock-only --omit=dev --audit-level=info
}

check_semgrep() {
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$WORK/repo:/src:ro" -w /src \
    "$(pinned security SEMGREP_IMAGE)" semgrep scan --error --metrics=off --disable-version-check \
    --config p/owasp-top-ten --config p/python --config p/typescript \
    --config p/dockerfile --config p/github-actions \
    --exclude-rule package_managers.dependabot.dependabot-missing-cooldown.dependabot-missing-cooldown \
    --exclude-rule package_managers.npm.npm-missing-minimum-release-age.npm-missing-minimum-release-age \
    --exclude-rule package_managers.renovate.renovate-missing-minimum-release-age.renovate-missing-minimum-release-age \
    --exclude-rule package_managers.uv.uv-missing-dependency-cooldown.uv-missing-dependency-cooldown \
    .
}

check_gitleaks() {
  docker run --rm --network none --user "$(id -u):$(id -g)" -v "$ROOT:/repo:ro" \
    "$(pinned security GITLEAKS_IMAGE)" git --redact --no-banner --verbose /repo
}

check_config() {
  docker run --rm --network none -v "$ROOT:/repo:ro" -w /repo "$(pinned security ACTIONLINT_IMAGE)" -color
  docker run --rm --network none -v "$ROOT:/repo:ro" -w /repo \
    "$(pinned security ZIZMOR_IMAGE)" --offline --persona=pedantic --config .github/zizmor.yml .github
  docker run --rm --network none -v "$ROOT:/repo:ro" -w /repo \
    "$(pinned security HADOLINT_IMAGE)" hadolint backend/Dockerfile frontend/Dockerfile
  docker compose -f "$ROOT/docker-compose.yml" -f "$ROOT/docker-compose.prod.yml" config --no-interpolate --quiet
  docker compose -f "$ROOT/docker-compose.yml" -f "$ROOT/docker-compose.sandbox.yml" config --no-interpolate --quiet
  docker run --rm -v "$WORK/repo:/repo:ro" -w /repo "$(pinned security TRIVY_IMAGE)" config \
    --severity HIGH,CRITICAL --exit-code 1 --skip-dirs '**/node_modules' .
}

check_imagens() {
  local image trivy
  trivy="$(pinned security TRIVY_IMAGE)"
  compose build
  for image in nossafase-backend nossafase-frontend; do
    docker run --rm -v /var/run/docker.sock:/var/run/docker.sock:ro -v "$WORK/trivy:/root/.cache/trivy" \
      "$trivy" image --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 \
      "${image}:${NOSSAFASE_IMAGE_TAG}"
  done
}

check_e2e() {
  cd "$ROOT/frontend"
  check_node_modules
  compose up --build --detach --wait --wait-timeout 180
  E2E_BASE_URL="$BASE_URL" npm run e2e
  cd "$ROOT"
  # Depois do Playwright: este teste esgota de propósito o limite de requisições do nginx.
  NGINX_BASE_URL="$BASE_URL" COMPOSE_PROJECT="$PROJECT" ./scripts/tests/nginx_hardening_test.sh
}

# Num processo próprio, para o "set -e" valer dentro da checagem mesmo com o resultado testado aqui fora.
run_check() {
  local name="$1" started="$SECONDS" status=0
  (
    set -euo pipefail
    "check_$name"
  ) >"$WORK/$name.log" 2>&1 &
  wait "$!" || status=$?
  if [ "$status" -eq 0 ]; then
    printf 'ok      %-20s %4ds\n' "$name" "$((SECONDS - started))"
  else
    printf 'FALHOU  %-20s %4ds\n' "$name" "$((SECONDS - started))"
    : >"$WORK/$name.failed"
  fi
}

selected=("$@")
[ "${#selected[@]}" -gt 0 ] || selected=("${ALL[@]}")
for name in "${selected[@]}"; do
  [[ " ${ALL[*]} " == *" $name "* ]] || {
    printf 'Checagem desconhecida: %s\nUse: %s\n' "$name" "${ALL[*]}" >&2
    rm -rf "$WORK"
    exit 2
  }
done

trap cleanup EXIT
# Interrompido: encerra também as checagens em segundo plano.
trap 'trap "" TERM; kill 0; exit 130' INT TERM

# Semgrep e Trivy veem o que iria para o GitHub: arquivos rastreados, com as mudanças ainda não commitadas.
# Arquivo novo só entra depois do "git add".
(cd "$ROOT" && git ls-files -z --cached | while IFS= read -r -d '' file; do
  [ ! -e "$file" ] || printf '%s\0' "$file"
done | tar --null --files-from=- --create --file=-) | tar --extract --directory="$WORK/repo"

if [[ " ${selected[*]} " =~ \ (imagens|e2e)\  ]]; then
  if [ -n "$(compose ps --all --quiet)" ]; then
    printf 'O projeto %s já está no ar: há outra rodada em andamento?\n' "$PROJECT" >&2
    exit 1
  fi
  STARTED_COMPOSE=1
fi

if [[ " ${selected[*]} " =~ \ (backend-testes|scripts)\  ]]; then
  if docker container inspect "$POSTGRES" >/dev/null 2>&1; then
    printf 'O contêiner %s já existe: há outra rodada em andamento?\n' "$POSTGRES" >&2
    exit 1
  fi
  start_postgres
fi

for name in "${selected[@]}"; do
  [ "$name" != e2e ] || continue
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done
  run_check "$name" &
done
wait
if [[ " ${selected[*]} " == *" e2e "* ]]; then run_check e2e; fi

failed=0
for name in "${selected[@]}"; do
  [ -e "$WORK/$name.failed" ] || continue
  failed=$((failed + 1))
  printf '\n===== %s =====\n' "$name"
  tail -n 200 "$WORK/$name.log"
done
if [ "$failed" -gt 0 ]; then
  printf '\n%d de %d checagens falharam.\n' "$failed" "${#selected[@]}"
  exit 1
fi
printf '\nAs %d checagens passaram.\n' "${#selected[@]}"
