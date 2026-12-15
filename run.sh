#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
COMPOSE_FILE="infra/compose/local.yml"
ENV_FILE="${IDP_ENV_FILE:-config/rtx5070.conf}"

if command -v docker >/dev/null 2>&1; then
  DOCKER=(docker)
elif command -v docker.exe >/dev/null 2>&1; then
  DOCKER=(docker.exe)
elif [[ -x "/c/Program Files/Docker/Docker/resources/bin/docker.exe" ]]; then
  DOCKER=("/c/Program Files/Docker/Docker/resources/bin/docker.exe")
else
  echo "Docker не найден" >&2
  exit 1
fi

if "${DOCKER[@]}" compose version >/dev/null 2>&1; then
  COMPOSE=("${DOCKER[@]}" compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
elif command -v docker-compose.exe >/dev/null 2>&1; then
  COMPOSE=(docker-compose.exe)
elif [[ -x "/c/Program Files/Docker/Docker/resources/bin/docker-compose.exe" ]]; then
  COMPOSE=("/c/Program Files/Docker/Docker/resources/bin/docker-compose.exe")
else
  echo "Docker Compose не найден" >&2
  exit 1
fi

compose() {
  "${COMPOSE[@]}" -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
}

env_value() {
  local key="$1"
  local fallback="$2"
  local value
  value="$(grep "^${key}=" "$ENV_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2- || true)"
  printf '%s' "${value:-$fallback}"
}

usage() {
  cat <<'EOF'
Использование: ./run.sh <команда> [аргументы]

  up / down / restart       Запустить, остановить или перезапустить стек
  logs / ps                 Логи worker / состояние контейнеров
  build                     Собрать worker и vLLM в Docker
  text [--force]            Только очищенные TXT
  entities [--force]        Только JSON с 29 типами реквизитов
  all [--force]             TXT и JSON в одном прогоне
  process --mode MODE       Одноразовый прогон с явным режимом
  watch --mode MODE         Наблюдать data/input
  generate                  Сгенерировать 7 типовых документов и expected.json
  validate [аргументы]      Проверить output; записать quality_report.json
  download [аргументы]      Скачать Qwen4-35B-A3B-FP8 через Docker, без host pip
  bench [аргументы]         Замерить реальный endpoint vLLM
  test                      Все тесты в Docker, без GPU
  shell                     Shell в worker-контейнере

Примеры:
  ./run.sh download
  ./run.sh up
  ./run.sh text --force
  ./run.sh entities --force
  ./run.sh all --force
  ./run.sh validate --input /input --expected /input/expected.json
  ./run.sh bench --repeat 3 --concurrency 4
EOF
}

cmd="${1:-help}"
shift || true

case "$cmd" in
  up) compose up -d --build ;;
  down) compose down ;;
  restart) compose up -d --build ;;
  logs) compose logs -f worker ;;
  ps) compose ps ;;
  build) compose build worker vllm-vl ;;
  text|entities|all)
    compose up -d vllm-vl
    compose run --rm worker idp --mode "$cmd" "$@"
    ;;
  process)
    compose up -d vllm-vl
    compose run --rm worker idp "$@"
    ;;
  watch)
    compose up -d vllm-vl
    compose run --rm worker idp --watch "$@"
    ;;
  generate)
    compose run --rm --no-deps --entrypoint python worker \
      scripts/generate_test_documents.py --output data/test_documents "$@"
    ;;
  validate)
    MSYS_NO_PATHCONV=1 compose run --rm --no-deps --entrypoint python worker scripts/validate_results.py \
      --output /output "$@"
    ;;
  download)
    compose build worker
    "${DOCKER[@]}" run --rm -v "$ROOT:/workspace" local/idp-app:latest \
      python scripts/download_vl_model.py "$@"
    ;;
  bench)
    endpoint="$(env_value IDP_VL_ENDPOINT http://vllm-vl:8000/v1)"
    model="$(env_value IDP_VL_MODEL Qwen4-35B-A3B-FP8)"
    MSYS_NO_PATHCONV=1 compose run --rm --no-deps --entrypoint python worker scripts/bench_vlm.py \
      --endpoint "$endpoint" --model "$model" "$@"
    ;;
  test)
    compose run --rm --no-deps --entrypoint python worker \
      -m pytest -q "$@"
    ;;
  shell) compose run --rm --no-deps worker bash ;;
  help|--help|-h) usage ;;
  *) echo "Неизвестная команда: $cmd" >&2; usage; exit 1 ;;
esac
