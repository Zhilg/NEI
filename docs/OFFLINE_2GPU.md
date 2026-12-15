# Офлайн-запуск на двух GPU

Переносной комплект содержит код, Docker-образы `local/idp-app:latest` и `local/vllm-vl:latest` с поддержкой Qwen4, а также рабочие веса `Qwen/Qwen4-35B-A3B-FP8` в `transfer/models/qwen4_fp8`. Кэши загрузки не нужны и не переносятся. При другом каталоге на целевом сервере измените `IDP_VL_MODEL_DIR` в `config/offline-2gpu.conf`.

## Требования

- Linux с Docker и NVIDIA Container Toolkit;
- **две GPU по 40 GB**, по умолчанию `0` и `1`;
- Docker Compose;
- официальная `Qwen/Qwen4-35B-A3B-FP8`, served name `Qwen4-35B-A3B-FP8`, уже включена в `transfer/models/qwen4_fp8`.

Режим `VLLM_ENABLE_CUDA_COMPATIBILITY` отключён. Обе GPU используются одним vLLM с `--tensor-parallel-size 2`.

## Установка и запуск

Выполнять из корня распакованного комплекта:

```bash
# Проверка и загрузка единого архива образов без интернета
gzip -t images/nei-images.tar.gz
gzip -dc images/nei-images.tar.gz | docker load

# Каталоги входа/выхода и полная проверка включённых весов
mkdir -p data/input data/output
test -f transfer/models/qwen4_fp8/config.json
test -f transfer/models/qwen4_fp8/tiktoken.model
(cd transfer/models/qwen4_fp8 && sha256sum -c SHA256SUMS)

# Проверка конфигурации: две GPU, tensor parallel 2, compatibility=0
docker compose \
  -f infra/compose/local.yml \
  -f infra/compose/offline-2gpu.yml \
  --env-file config/offline-2gpu.conf \
  config --quiet

# Запуск всех режимов в watch: извлечение текста и сущностей
docker compose \
  -f infra/compose/local.yml \
  -f infra/compose/offline-2gpu.yml \
  --env-file config/offline-2gpu.conf \
  up -d
```

Входные файлы помещаются в `data/input`, результаты появляются в `data/output/txts` и `data/output/entities`.

## Режимы и проверка

```bash
# Только текст / только сущности / всё сразу: задать IDP_PROCESS_MODE
export IDP_PROCESS_MODE=all  # допустимо: text, entities, all

# Независимая проверка уже созданных артефактов
docker compose \
  -f infra/compose/local.yml \
  -f infra/compose/offline-2gpu.yml \
  --env-file config/offline-2gpu.conf \
  run --rm --no-deps --entrypoint python worker \
  scripts/validate_results.py --output /output --input /input --mode all

# Остановка
docker compose \
  -f infra/compose/local.yml \
  -f infra/compose/offline-2gpu.yml \
  --env-file config/offline-2gpu.conf \
  down
```

Если GPU имеют другие индексы, измените `IDP_VLLM_VL_GPU_0` и `IDP_VLLM_VL_GPU_1` в `config/offline-2gpu.conf`. Сеть `idp_internal` внутренняя, `HF_HUB_OFFLINE=1` и `TRANSFORMERS_OFFLINE=1` уже заданы; интернет для запуска не требуется.
