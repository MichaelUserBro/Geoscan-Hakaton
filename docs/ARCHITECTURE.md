# Архитектура v1
Статус: стек и роли согласованы; разрешение backend, COG, upload и трактовка 3D ожидают заказчика. Параметры ниже — инженерные defaults, проверяем на реальных данных.

## Стек и границы
- Frontend: TypeScript, Vite, CesiumJS, HTML/CSS. Node 22 LTS (>=22.12, проверить текущие требования зависимостей). Без React/Vue/Angular. Допустим `vite-plugin-static-copy` для assets. Mikle фиксирует точные версии и package-lock после smoke.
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
Имена — целевые, не существующие реализации. До handoff Федос владелец GIS baseline; в чате перечислить передаваемые файлы и commit SHA. Anna по умолчанию владеет optimizer.py, benchmarks/; renderer/classifier только по явной передаче. Федос продолжает HTTP, catalog и cache. Общие схемы/зависимости/конфиг согласовываются до изменения.

## Внутренние границы
`catalog.resolve(id)` возвращает доверенный путь и revision, либо доменную ошибку. `read_metadata(path)` возвращает структурные метаданные; `build_styles(metadata, stats)` формирует доступные режимы. `render_tile(path, z, x, y, style)` -> PNG bytes; не зависит от FastAPI. `tiles` выбирает источник (original/verified optimized), проверяет границы, кеширует, считает метрики. Один raster id соответствует логическому исходнику; source_revision меняется при смене source/style metadata, путь наружу не отдаётся. Точные HTTP-схемы в API_CONTRACT.

## Режимы работы
Baseline direct: все поддерживаемые TIFF через один provider, даже если исходник COG. Optimize P1: отдельный COG, проверка соответствия CRS/bounds/bands/dtype/mask; включение только после измерения. Переключать источник атомарно, новый revision, сбрасывать устаревшие кеши; frontend пересоздаёт provider. Не путать COG с отдельной пирамидой PNG. Предварительная конвертация не скрывается из времени.

## Безопасность и устойчивость
Каталог сканирует только data/original recursively, .tif/.tiff; не следует symlinks/junctions за пределы root; ID строится из нормализованного относительного пути (SHA-256, например первые 24 hex, проверить коллизии), не имя от пользователя. Не выполнять произвольные path/URL, XML только штатным GIS reader, не загружать данные наружу. При повреждении одного файла каталог выдаёт статус error и остальные работают. NoData/NaN не конвертируются в валидный цвет. Не угадывать CRS. Ограничить XYZ z<=22 и не принимать arbitrary styles. Upload закрыт до решения. Поддержка antimeridian, полярных широт вне Web Mercator, RPC/GCP без обычной affine геопривязки — отдельная проверка/явное ограничение, не тихое искажение.
