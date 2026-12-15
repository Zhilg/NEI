# Офлайн-запуск на двух GPU

Переносной комплект содержит код и Docker-образы `local/idp-app:latest` и `local/vllm-vl:latest` с поддержкой Qwen4. Веса модели не входят в комплект: существующая на офлайн-сервере модель должна находиться в `transfer/models/qwen4_fp8`. При другом каталоге измените `IDP_VL_MODEL_DIR` в `config/offline-2gpu.conf`.

## Требования

- Linux с Docker и NVIDIA Container Toolkit;
- две GPU, по умолчанию `0` и `1`;
- Docker Compose;
- официальная `Qwen/Qwen4-35B-A3B-FP8`, served name `Qwen4-35B-A3B-FP8`, в `transfer/models/qwen4_fp8`.

Режим `VLLM_ENABLE_CUDA_COMPATIBILITY` отключён. Обе GPU используются одним vLLM с `--tensor-parallel-size 2`.

## Установка и запуск

Выполнять из корня распакованного комплекта:

```bash
# Загрузка образов без интернета; части по 3500 MiB совместимы с FAT32
cat images/nei-images.tar.gz.part-* | gzip -dc | docker load

# Каталоги входа/выхода (модель уже должна быть на сервере)
mkdir -p data/input data/output transfer/models/qwen4_fp8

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
