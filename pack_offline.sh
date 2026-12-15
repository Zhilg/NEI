#!/usr/bin/env bash
set -euo pipefail

# Собрать офлайн-комплект для exFAT/NTFS из Git HEAD, образов и весов Qwen4.
# Скрипт ничего не скачивает: transfer/models/qwen4_fp8 должен уже существовать.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$ROOT/idp_offline_$(date +%Y%m%d_%H%M%S).tar.gz}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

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

"${DOCKER[@]}" image inspect local/idp-app:latest local/vllm-vl:latest >/dev/null
if [[ ! -f "$ROOT/transfer/models/qwen4_fp8/config.json" ]]; then
  echo "Не найдена локальная модель: $ROOT/transfer/models/qwen4_fp8/config.json" >&2
  exit 1
fi

echo "==> Код из $(git -C "$ROOT" rev-parse --short HEAD)..."
git -C "$ROOT" archive HEAD | tar -x -C "$WORK"
git -C "$ROOT" rev-parse HEAD > "$WORK/COMMIT.txt"
mkdir -p "$WORK/images" "$WORK/data/input" "$WORK/data/output" \
  "$WORK/transfer/models"

echo "==> Локальные веса Qwen4, без кэшей загрузки..."
cp -a "$ROOT/transfer/models/qwen4_fp8" "$WORK/transfer/models/"
rm -rf "$WORK/transfer/models/qwen4_fp8/.cache" \
  "$WORK/transfer/models/qwen4_fp8/hf-cache"
(
  cd "$WORK/transfer/models/qwen4_fp8"
  find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 \
    | sort -z | xargs -0 sha256sum > SHA256SUMS
)

echo "==> Docker-образы; единый архив для exFAT/NTFS..."
"${DOCKER[@]}" save local/idp-app:latest local/vllm-vl:latest \
  | gzip -1 > "$WORK/images/nei-images.tar.gz"

echo "==> Проверка gzip и SHA-256..."
gzip -t "$WORK/images/nei-images.tar.gz"
(
  cd "$WORK/images"
  sha256sum nei-images.tar.gz > SHA256SUMS
)

mkdir -p "$(dirname "$OUT")"
echo "==> Итоговый архив: $OUT"
tar -czf "$OUT" -C "$WORK" .
echo "Готово. Инструкция: docs/OFFLINE_2GPU.md"
