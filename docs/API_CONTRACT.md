# API v1 — единый контракт
API v1 согласован командой в INIT-02 как внутренний контракт для backend, frontend и тестов. Статусы P0–P2 описывают объём работ. `/openapi.json` отражает маршруты, реализованные в запущенной версии.

Владелец реализации Федос; Mikle утверждает изменения с Anna. JSON UTF-8, snake_case, HTTP prefix `/api`; same-origin через Vite. Все примеры синтетические. P0 endpoints обязательны; P1/P2 только при реализации. Ошибки не скрывать. TypeScript типы зеркалят схемы. Не изменять без записи решения.

Машиночитаемая схема доступна на backend по `GET /openapi.json`. Swagger UI (`/docs`) и ReDoc (`/redoc`) отключены, чтобы API не зависел от внешних CDN.

## ID и согласованность ответов

`id` — первые 24 шестнадцатеричных символа SHA-256 от строки относительного пути исходного TIFF внутри проверенного `data/original/`, закодированной в UTF-8. Разделитель — `/`, написание компонентов пути — как на диске. Проверять коллизии при построении каталога. ID из запроса разрешается через каталог. Изменение содержимого и перенос корневой папки сохраняют ID, перемещение или переименование TIFF внутри неё меняют его. Оптимизированная версия сохраняет ID исходного растра. Абсолютный путь в ID и ответ API не входит.

Для одного растра в рамках одного снимка данных `revision` и `default_style_id` совпадают во всех успешных ответах, где этот растр представлен, включая каталог, metadata и `/styles`. `revision` — непрозрачная версия снимка. Она меняется при изменении исходника, sidecars, выбранного источника или настроек стиля, влияющих на результат. `default_style_id` равен ID из `styles.items` либо `null`, если стиля по умолчанию нет. Для `unsupported` и `error` в каталоге `default_style_id` равен `null`, а `revision` может быть `null`, если её нельзя определить. При расхождении ревизий между запросами frontend откладывает создание слоя до получения согласованных данных.

## GET /api/health (P0)
200 `{"status":"ok","api_version":1}`. Доступен без растров. Не обещает, что все файлы читаются.

## GET /api/rasters (P0)
200 `{"items":[{"id":"0123456789abcdef01234567","name":"example.tif","status":"ready","kind":"scalar","size_bytes":102400,"bounds_wgs84":[30.0,59.0,30.1,59.1],"revision":"r1","default_style_id":"gray","error":null}]}`. `status` ready/unsupported/error. У проблемного элемента nullable bounds/kind/revision, error с code/message. Не выдавать абсолютные пути. Сортировать по name, затем id. Пустая папка → items: [].

При каждом запросе проверять актуальность каталога. Добавление, удаление и изменение файлов учитываются при следующем запросе без перезапуска. Для неизменившихся файлов можно повторно использовать метаданные и результаты вычислений при корректной инвалидации по изменениям исходника и его sidecars. Полное чтение всех растров, пересчёт неизменившихся метаданных и watcher не требуются.

## GET /api/rasters/{id} (P0)
200 для `ready` и `unsupported`. Нечитаемые метаданные возвращают `422 READ_FAILED`, неизвестный ID — `404 RASTER_NOT_FOUND`.

Пример `ready`.
```json
{
 "id":"0123456789abcdef01234567", "name":"example.tif", "status":"ready", "kind":"scalar",
 "size_bytes":102400,"width":1000,"height":1000,"band_count":1,
 "crs":"EPSG:32636", "bounds_wgs84":[30.0,59.0,30.1,59.1],
 "bands":[{"index":1,"dtype":"float32","color_interp":"gray","description":null,"nodata":-9999,"unit":null,"stretch":[10.0,80.0]}],
 "is_tiled":true,"block_shapes":[[256,256]],"overviews":[2,4,8],"compression":"deflate", "is_cog":null,
 "source":"original","revision":"r1","min_zoom":0,"max_zoom":17,"default_style_id":"gray","warnings":[],"error":null
}
```
`kind` enum rgb, rgba, scalar, palette, multiband, unknown. Семантика DEM/thermal отдельно в warnings или description; не выводить как подтверждённую без данных. `bounds_wgs84` — `[west,south,east,north]` в градусах EPSG:4326. `bands.index` 1-based; `stretch` [min,max] или null; nodata finite number либо null (NaN описать warning/маской). Не возвращать NaN/Inf JSON. `block_shapes` [rows,cols] per band; overviews первого канала, различия отметить. `is_cog` true только при подтверждённом layout, false при установленном отсутствии, иначе null. source original/optimized. Для `ready` `min_zoom=0`, `max_zoom` вычисляется из разрешения в пределах `0..22`. При неопределённости использовать консервативный предел и предупреждение.

### Схема ответа `unsupported`

HTTP 200 с полным набором ключей. Указывать подтверждённые значения, использовать `null` для неизвестных nullable-полей и заполнять `error` безопасным объяснением. `min_zoom`, `max_zoom` и `default_style_id` всегда `null`. Frontend показывает причину, provider для `unsupported` не создаёт.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": [
    "id", "name", "status", "kind", "size_bytes", "width", "height",
    "band_count", "crs", "bounds_wgs84", "bands", "is_tiled", "block_shapes",
    "overviews", "compression", "is_cog", "source", "revision", "min_zoom",
    "max_zoom", "default_style_id", "warnings", "error"
  ],
  "properties": {
    "id": {"type": "string", "minLength": 1},
    "name": {"type": "string", "minLength": 1},
    "status": {"const": "unsupported"},
    "kind": {"enum": ["rgb", "rgba", "scalar", "palette", "multiband", "unknown", null]},
    "size_bytes": {"type": ["integer", "null"], "minimum": 0},
    "width": {"type": ["integer", "null"], "minimum": 1},
    "height": {"type": ["integer", "null"], "minimum": 1},
    "band_count": {"type": ["integer", "null"], "minimum": 0},
    "crs": {"type": ["string", "null"]},
    "bounds_wgs84": {
      "type": ["array", "null"], "minItems": 4, "maxItems": 4,
      "items": {"type": "number"}
    },
    "bands": {"type": ["array", "null"], "items": {"$ref": "#/$defs/band"}},
    "is_tiled": {"type": ["boolean", "null"]},
    "block_shapes": {
      "type": ["array", "null"],
      "items": {
        "type": "array", "minItems": 2, "maxItems": 2,
        "items": {"type": "integer", "minimum": 1}
      }
    },
    "overviews": {"type": ["array", "null"], "items": {"type": "integer", "minimum": 1}},
    "compression": {"type": ["string", "null"]},
    "is_cog": {"type": ["boolean", "null"]},
    "source": {"enum": ["original", "optimized", null]},
    "revision": {"type": ["string", "null"]},
    "min_zoom": {"type": "null"},
    "max_zoom": {"type": "null"},
    "default_style_id": {"type": "null"},
    "warnings": {"type": "array", "items": {"type": "string"}},
    "error": {
      "type": "object",
      "required": ["code", "message"],
      "properties": {
        "code": {"const": "UNSUPPORTED_RASTER"},
        "message": {"type": "string", "minLength": 1}
      }
    }
  },
  "$defs": {
    "band": {
      "type": "object",
      "required": ["index", "dtype", "color_interp", "description", "nodata", "unit", "stretch"],
      "properties": {
        "index": {"type": "integer", "minimum": 1},
        "dtype": {"type": ["string", "null"]},
        "color_interp": {"type": ["string", "null"]},
        "description": {"type": ["string", "null"]},
        "nodata": {"type": ["number", "null"]},
        "unit": {"type": ["string", "null"]},
        "stretch": {
          "type": ["array", "null"], "minItems": 2, "maxItems": 2,
          "items": {"type": "number"}
        }
      }
    }
  }
}
```

`name` содержит имя файла. Для известных `bounds_wgs84` и `block_shapes` сохраняется порядок координат и размеров из ответа `ready`. Если задан `stretch`, его нижняя граница строго меньше верхней.

## GET /api/rasters/{id}/styles (P0)
200:
```json
{"default_style_id":"gray","items":[{"id":"gray","label":"Канал 1 — серый","mode":"gray","bands":[1],"stretch":[[10,80]],"colormap":null,"legend":null},{"id":"elevation","label":"Цветовая шкала","mode":"color","bands":[1],"stretch":[[10,80]],"colormap":"viridis","legend":{"min":10,"max":80,"unit":null}}],"allow_custom_bands":true,"revision":"r1"}
```
`mode` rgb/gray/color/palette. `bands` ровно 1 (gray/color/palette) или 3 (rgb), не включает alpha. Stretch per band, [lo,hi] finite lo<hi либо null для native uint8/palette. colormap null или `viridis`/`terrain`/`inferno` из согласованного allowlist, если реально реализован. legend null или min/max/unit. Не отдавать неподдерживаемые стили. Alpha берётся из подтверждённой интерпретации/маски.

Для `ready` без доступных пресетов вернуть HTTP 200 с `items: []`, `default_style_id: null`, `revision` снимка и `allow_custom_bands`. `allow_custom_bands` равен `true`, если из доступных каналов можно составить допустимый стиль. В этом случае frontend ждёт явного выбора каналов. Если `items` пуст и `allow_custom_bands` равен `false`, frontend показывает предупреждение и оставляет слой выключенным. Если причина в отсутствии валидной выборки, её указывают в `warnings` metadata.

| HTTP | Код | Причина |
|---|---|---|
| 404 | `RASTER_NOT_FOUND` | Неизвестный ID |
| 422 | `UNSUPPORTED_RASTER` | Растр имеет статус `unsupported` |
| 422 | `READ_FAILED` | Метаданные растра нечитаемы |
| 500 | `INTERNAL` | Неожиданный сбой |

## GET /api/rasters/{id}/tiles/{z}/{x}/{y}.png (P0)
XYZ WebMercatorQuad, EPSG:3857. `x` растёт на восток, `y` на юг. Размер тайла 256×256, формат PNG RGBA. `0<=z<=min(max_zoom,22)`, `0<=x,y<2^z`.

Пример query `style=gray&rev=r1`. Для `ready` без `style` использовать `default_style_id`. Если он равен `null`, запрос без `style` возвращает `422 INVALID_STYLE`. Для выбора каналов использовать `style=gray&bands=2` или `style=rgb&bands=3,2,1`. При `allow_custom_bands` эти комбинации допустимы без готового пресета. Без `bands` проверять `style` как ID пресета. При передаче `bands` разрешены только `rgb` и `gray`. Проверять число и индексы каналов, применять stretch из metadata. Параметры не содержат путей и выражений. `rev` опционален для CLI. Frontend отправляет актуальную ревизию, устаревшее значение возвращает `409 STALE_REVISION`.

200 `image/png` для тайла вне покрытия поддерживаемого слоя означает прозрачный PNG. При повреждении или ошибке чтения возвращается ошибка. HTTP 404 для неизвестного ID, 422 для невалидных индексов, стиля или неподдерживаемого растра, 409 для устаревшей ревизии, 503 при перегрузке, 500 при неожиданном сбое. P1 добавляет `X-Cache: HIT|MISS|BYPASS` и `Server-Timing: tile;dur=...` в миллисекундах серверного времени. `Cache-Control: no-store` сохраняется и при включении серверного LRU. Cesium может переиспользовать текстуру. Ключ кеша включает ID, ревизию, z/x/y, канонический стиль и каналы, версию конфигурации рендера.

### Географические границы и CesiumJS (P0)

Допустимые широты Web Mercator примерно от −85,051129° до +85,051129°. Для частичного полярного покрытия ограничить фактическую область визуализации и `bounds_wgs84` для `ready` допустимыми широтами. Растры полностью за пределами этой области и растры, пересекающие антимеридиан, имеют статус `unsupported`.

Использовать `UrlTemplateImageryProvider` с `WebMercatorTilingScheme`, `Rectangle.fromDegrees(...bounds_wgs84)`, размерами 256×256, `hasAlphaChannel: true`, `minimumLevel: 0`, `maximumLevel` из metadata и `enablePickFeatures: false`. URL с `{z}/{x}/{y}` и закодированными query-параметрами использует прямой `y`. Смена opacity применяется к слою. При смене стиля, каналов или ревизии создаётся новый provider с новым URL.

### Восстановление после `STALE_REVISION`

На один пользовательский выбор слоя допускается один автоматический цикл восстановления. Объединить параллельные ошибки тайлов одного выбранного слоя. При `409 STALE_REVISION` один раз запросить metadata и `/styles`, сверить их `revision` и `default_style_id` и пересоздать provider с новой ревизией, если слой остаётся `ready` и выбранный стиль доступен. Не повторять запросы по устаревшему URL.

Если Cesium сообщает об ошибке загрузки без HTTP-статуса, использовать тот же единственный цикл для проверки ревизии. Пересоздавать provider только при изменении ревизии и согласованных данных. При повторной ошибке, несогласованной или неизменившейся ревизии либо недоступности выбранного стиля остановить автоматическое восстановление и сообщить причину. После нового пользовательского выбора цикл снова доступен.

## GET /api/metrics (P1; P0 замеры могут быть скриптом)
200 `{"uptime_s":12.3,"tile_requests":10,"tile_success":9,"tile_errors":1,"cache_hits":3,"cache_misses":6,"cache_bypass":0,"cache_bytes":1234,"latency_p50_ms":8.0,"latency_p95_ms":30.0,"sample_count":9}`. Счётчики с запуска, latency по последним <=1000 успешным тайлам, null пока нет выборки. Frontend опрашивает раз в 2–3 секунды только при доступности endpoint, не генерирует фиктивные значения. FPS отдельная оценка клиента во время движения; idle при requestRenderMode не сравнивать с активным FPS.

## Дополнения (не обещаны в P0)
`POST /api/rasters/{id}/optimize`, `GET /api/jobs/{job_id}`, `POST /api/rasters/upload` — зарезервированы, не реализовывать без уточнения и согласования схемы. Baseline оптимизация — отдельный локальный CLI/script и перезапуск/refresh, не HTTP. Демо может выбрать verified COG конфигурацией. Если endpoint отсутствует, UI кнопку скрывает.

## Ошибки
Все ошибки API, включая стандартные ошибки валидации FastAPI, возвращаются в JSON-формате `{"error":{"code":"ERROR_CODE","message":"..."}}` с соответствующим HTTP-статусом. Сообщение не раскрывает абсолютные пути, traceback и внутренние детали реализации. Коды RASTER_NOT_FOUND, UNSUPPORTED_RASTER, INVALID_TILE, INVALID_STYLE, STALE_REVISION, BUSY, READ_FAILED, INTERNAL. UI показывает понятное сообщение и позволяет выбрать другой слой. Не повторять бесконечно запросы 4xx.

## Mock и совместимость
Mikle пишет mock в frontend/src/mocks с теми же полями, отдельный явный флаг; никогда автоматически подменять ошибку backend mock-данными. Федос тестирует JSON и PNG через TestClient, Mikle — интеграцию реальным ответом. При изменении согласованного API v1 совместно обновить журнал решений, контракт, схемы, mock и тесты в согласованной ветке.
