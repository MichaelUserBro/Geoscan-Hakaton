# Архитектура v1
Статус: стек и роли согласованы; разрешение backend, COG, upload и трактовка 3D ожидают заказчика. Параметры ниже — инженерные defaults, проверяем на реальных данных.

## Стек и границы
- Frontend: TypeScript, Vite, CesiumJS, HTML/CSS. Текущий манифест требует Node 22 LTS начиная с 22.17. Без React/Vue/Angular. Допустим `vite-plugin-static-copy` для assets. Mikle фиксирует точные версии и package-lock после smoke.
- Backend: Python 3.12 x64, FastAPI + uvicorn, Rasterio, rio-tiler, NumPy, pytest и httpx для тестов. При необходимости Pillow для PNG; утверждение дополнительного пакета в чате. Федос фиксирует совместимые версии requirements.txt после установки, `pip check`; не выдавать вымышленные номера версий. Не ставить отдельно Python GDAL без необходимости.
- Локальная файловая система, один процесс uvicorn без multiple workers для согласованности in-memory метрик/кеша. Vite proxy `/api` на 127.0.0.1:8000 для dev и preview. Оба bind loopback. Никаких внешних URL в API и обязательной сети.
- Статичные Cesium Workers, Assets, ThirdParty, Widgets копируются при build; CSS widgets импортируется, CESIUM_BASE_URL указывает на локальную папку. Viewer с `baseLayer: false`, `baseLayerPicker: false`, геокодером отключённым, ellipsoid terrain; фоновый глобус без сети. Сетевые карты — необязательный переключатель, не условие демо.

## Поток
```text
local TIFF + sidecars -> catalog -> metadata -> classify/styles
                                      |                 |
                                 original/COG      style revision
                                      +--------+--------+
                                               v
                         XYZ request -> validate -> cache lookup
                                               v (miss)
                           rio-tiler window/overview + reprojection
                                               v
                           selected bands -> stable stretch + mask
                                               v
                          PNG RGBA 256 x 256 -> Cesium ImageryLayer
```
Не считывать весь массив для выдачи одного тайла. GDAL читает блоки; объём чтения зависит от исходного layout. Чтение через `with`/закрытие дескрипторов на запрос; не шарить открытый Rasterio dataset между потоками. Синхронный `def` endpoint или управляемый threadpool; ограничить одновременно активное декодирование первоначально четырьмя запросами, затем измерить; ограничить ожидание/возвратить 503 при перегрузе. Не блокировать event loop. Ограничить GDAL cache и размер собственных кешей (например 128 MiB каждый для старта, настройка после замера).

## Файловая структура / владельцы
```text
frontend/                     Mikle (включая package-lock, vite.config.ts)
  src/main.ts                 запуск, связь модулей
  src/cesium/viewer.ts        globe/scene, offline assets
  src/cesium/layers.ts        provider, lifecycle, opacity, camera
  src/components/             DOM: список, инспектор, настройки, метрики
  src/services/api.ts         типы и запросы
  src/styles/                 CSS
  src/mocks/                  тестовые данные по API, только dev mode
backend/                      Федос (включая requirements.txt)
  app/main.py                 приложение, роутеры, startup
  app/config.py               пути и лимиты
  app/api/                    HTTP endpoints
  app/models/                 Pydantic схемы
  app/services/catalog.py     ID -> file, scan, version
  app/services/tiles.py       orchestration, cache/metrics
  app/services/cache.py       bounded LRU
  app/gis/metadata.py         структура и bounded stats
  app/gis/classifier.py       технический класс и styles
  app/gis/renderer.py         чтение/визуализация
  app/gis/optimizer.py        Anna после согласования
  tests/                      Федос, Anna отдельные test_gis_* по договорённости
benchmarks/                   Anna (синтетические и сырые результаты без исходных данных)
scripts/                      Mikle; Anna — свои benchmark/COG scripts по договорённости
data/original/                неизменяемые локальные данные
data/optimized/               COG, временные файлы
data/cache/                   если появится дисковый кеш (P2)
docs/, tasks/, AGENTS.md       Mikle утверждает, остальные предлагают изменения
```
Имена — целевые, не существующие реализации. До handoff Федос владелец GIS baseline; в чате перечислить передаваемые файлы и commit SHA. Anna по умолчанию владеет optimizer.py, benchmarks/; renderer/classifier только по явной передаче. Начальную инвентаризацию внутри `benchmarks/private/` ведёт Федос, затем передаёт её Anna по [порядку B-01 → A-01](DATA_CLASSIFICATION.md). Федос продолжает HTTP, catalog и cache. Общие схемы/зависимости/конфиг согласовываются до изменения.

## Внутренние границы
`catalog.resolve(id)` возвращает доверенный путь и revision либо доменную ошибку. `read_metadata(path)` возвращает метаданные, `build_styles(metadata, stats)` формирует доступные режимы. `render_tile(path, z, x, y, style)` возвращает PNG bytes и не зависит от FastAPI. `tiles` выбирает источник (original/verified optimized), проверяет границы, кеширует и считает метрики. Один `id` соответствует исходному растру и сохраняется при переключении на оптимизированную версию. Каталог, metadata и стили используют общие `revision` и `default_style_id` для одного снимка. HTTP-схемы и правила обновления описаны в [API v1](API_CONTRACT.md).

## Режимы работы
Baseline direct: все поддерживаемые TIFF через один provider, даже если исходник COG. Optimize P1: отдельный COG, проверка соответствия CRS/bounds/bands/dtype/mask; включение только после измерения. Переключать источник атомарно, новый revision, сбрасывать устаревшие кеши; frontend пересоздаёт provider. Не путать COG с отдельной пирамидой PNG. Предварительная конвертация не скрывается из времени.

## Безопасность и устойчивость
Каталог рекурсивно сканирует только `.tif` и `.tiff` внутри `data/original/`. Symlinks и junctions за пределами корня исключаются. ID определяется по утверждённому алгоритму относительного пути из API_CONTRACT и разрешается через каталог. Не выполнять произвольные path/URL, XML читать штатным GIS reader, данные хранить локально. При повреждении одного файла каталог выдаёт статус `error` для него и продолжает перечислять остальные. NoData/NaN не конвертируются в валидный цвет. Не угадывать CRS. Ограничить XYZ `z<=22` и применять только допустимые стили. Upload закрыт до решения.

В P0 частичное полярное покрытие ограничивается областью Web Mercator (примерно ±85,051129°). Растры целиком за пределами этой области и растры, пересекающие антимеридиан, имеют статус `unsupported`. Для RPC/GCP без обычной affine геопривязки остаётся отдельная проверка поддержки.
