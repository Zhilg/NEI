# NEI — перенос на офлайн-сервер без интернета

Актуальный переносимый комплект рассчитан на **две GPU по 40 GB** и содержит код из Git, Docker-образы `local/idp-app:latest` и `local/vllm-vl:latest`, рабочие веса Qwen4, конфигурацию, тесты, инструкции и все input/output прогона 50 файлов.

Подробная инструкция по загрузке и запуску: `docs/OFFLINE_2GPU.md`.

## Что должно быть на целевом сервере

1. Linux, Docker, Docker Compose и NVIDIA Container Toolkit.
2. **Две GPU по 40 GB**; по умолчанию используются индексы `0` и `1`, tensor parallel 2.
3. Официальная `Qwen/Qwen4-35B-A3B-FP8` уже находится в комплекте: `transfer/models/qwen4_fp8`.
4. Каталог `data/input` с исходными документами.

Режим обратной совместимости CUDA отключён. Интернет для загрузки образов и запуска не требуется.

## Структура комплекта

```text
NEI-offline-2gpu/
├── images/
│   ├── nei-images.tar.gz.part-00  # части по 3500 MiB для FAT32
│   ├── nei-images.tar.gz.part-01
│   └── SHA256SUMS
├── src/ scripts/ tests/ infra/ config/ docs/
├── data/input/ data/output/       # входы и результаты прогонов
├── transfer/models/qwen4_fp8/     # рабочие веса Qwen4, около 57 ГБ
├── COMMIT.txt
└── docs/OFFLINE_2GPU.md
```

Количество частей образа определяется их фактическим размером; `part-02` и следующие создаются при необходимости.

## Быстрый запуск

Выполнять из корня комплекта:

```bash
# Проверка частей и загрузка двух образов
(cd images && sha256sum -c SHA256SUMS)
cat images/nei-images.tar.gz.part-* | gzip -t
cat images/nei-images.tar.gz.part-* | gzip -dc | docker load

# Проверить включённые в комплект веса
test -f transfer/models/qwen4_fp8/config.json
test -f transfer/models/qwen4_fp8/tiktoken.model

# Проверка Compose и запуск обеих GPU
export DC='docker compose -f infra/compose/local.yml -f infra/compose/offline-2gpu.yml --env-file config/offline-2gpu.conf'
$DC config --quiet
$DC up -d

# Однократный прогон вместо watch
$DC run --rm --no-deps worker idp --mode all

# Только TXT / только JSON / независимая проверка
$DC run --rm --no-deps worker idp --mode text
$DC run --rm --no-deps worker idp --mode entities
$DC run --rm --no-deps --entrypoint python worker \
  scripts/validate_results.py --output /output --input /input --mode all
```

Результаты появляются в `data/output/txts`, `data/output/entities`, `data/output/results.jsonl` и `data/output/quality_report.json`.

## Повторная сборка комплекта на машине с Docker

```bash
docker build -t local/idp-app:latest .
docker build -t local/vllm-vl:latest -f infra/dockerfiles/vllm-vl/Dockerfile .
./pack_offline.sh /путь/к/idp_offline.tar.gz
```

`pack_offline.sh` использует `git archive HEAD`, экспортирует оба образа, делит их на части по 3 500 MiB, проверяет gzip и создаёт SHA-256. Скрипт копирует локальные веса из `transfer/models/qwen4_fp8`, но ничего не скачивает. Для незафиксированных изменений сначала создайте коммит.
