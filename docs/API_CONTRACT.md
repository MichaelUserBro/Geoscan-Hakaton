# API v1 — единый контракт
Владелец реализации Федос; Mikle утверждает изменения с Anna. JSON UTF-8, snake_case, HTTP prefix `/api`; same-origin через Vite. Все примеры синтетические. P0 endpoints обязательны; P1/P2 только при реализации. Ошибки не скрывать. TypeScript типы зеркалят схемы. Не изменять без записи решения.

## GET /api/health (P0)
200 `{"status":"ok","api_version":1}`. Доступен без растров. Не обещает, что все файлы читаются.

## GET /api/rasters (P0)
200 `{"items":[{"id":"0123456789abcdef01234567","name":"example.tif","status":"ready","kind":"scalar","size_bytes":102400,"bounds_wgs84":[30.0,59.0,30.1,59.1],"revision":"r1","error":null}]}`. `status` ready/unsupported/error. У проблемного элемента nullable bounds/kind/revision, error с code/message. Не выдавать абсолютные пути. Сортировать по name, затем id. Пустая папка → items: []. Каталог refresh по запросу либо startup + ручной перезапуск, явно указать выбранное поведение в README; P0 не требует watcher.

## GET /api/rasters/{id} (P0)
200 для ready/unsupported, 422 для нечитаемых metadata, 404 unknown. Поля ready:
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
`kind` enum rgb, rgba, scalar, palette, multiband, unknown. Семантика DEM/thermal отдельно в warnings или description; не выводить как подтверждённую без данных. Bounds — west,south,east,north в градусах EPSG:4326; не native CRS. `bands.index` 1-based; `stretch` [min,max] или null; nodata finite number либо null (NaN описать warning/маской). Не возвращать NaN/Inf JSON. `block_shapes` [rows,cols] per band; overviews первого канала, различия отметить. `is_cog` true только при подтверждённом layout, false при установленном отсутствии, иначе null. source original/optimized. `revision` непрозрачная строка меняется при изменении исходника, sidecars, выбранной версии или расчёта styles. `max_zoom` вычислять из разрешения и ограничить 0..22; если сомнение, консервативный cap и warning. `min_zoom=0`. Для unsupported значения, которые нельзя определить, nullable; frontend учитывает status, provider не создаёт.

## GET /api/rasters/{id}/styles (P0)
200:
```json
{"default_style_id":"gray","items":[{"id":"gray","label":"Канал 1 — серый","mode":"gray","bands":[1],"stretch":[[10,80]],"colormap":null,"legend":null},{"id":"elevation","label":"Цветовая шкала","mode":"color","bands":[1],"stretch":[[10,80]],"colormap":"viridis","legend":{"min":10,"max":80,"unit":null}}],"allow_custom_bands":true,"revision":"r1"}
```
`mode` rgb/gray/color/palette. `bands` ровно 1 (gray/color/palette) или 3 (rgb), не включает alpha. Stretch per band, [lo,hi] finite lo<hi либо null для native uint8/palette. colormap null или `viridis`/`terrain`/`inferno` из согласованного allowlist, если реально реализован. legend null или min/max/unit. Не отдавать неподдерживаемые стили. `allow_custom_bands` true для доступных числовых каналов. Alpha берётся из подтверждённой интерпретации/маски. Если нет valid sample — style может отсутствовать и статус/warning объясняет.

## GET /api/rasters/{id}/tiles/{z}/{x}/{y}.png (P0)
XYZ WebMercatorQuad, EPSG:3857; x растёт на восток, y на юг, 256×256 PNG RGBA. `0<=z<=min(max_zoom,22)`, `0<=x,y<2^z`. Запрос с необязательными `style=gray&rev=r1`. Без style — default. Для выбора каналов `style=gray&bands=2` или `style=rgb&bands=3,2,1` (custom style rgb/gray должны приниматься даже если нет готового пресета, при allow_custom_bands). Без bands — готовый style id. При передаче bands разрешены только rgb/gray, число индексов валидируется; stretch из глобальных band metadata. Параметры не содержат путей/выражений. rev опционален для CLI; frontend обязан передавать актуальный; устаревший → 409, обновить metadata. 200 image/png для тайла вне покрытия (прозрачный PNG), но не для повреждения/ошибки чтения. 404 id, 422 invalid index/style/unsupported, 409 stale rev, 503 перегрузка, 500 unexpected. PNG header Content-Type; P1 `X-Cache: HIT|MISS|BYPASS` и `Server-Timing: tile;dur=...` (ms, серверное время, не полный рендер). До кеша Cache-Control: no-store; после — серверный LRU с тем же no-store для воспроизводимого теста. Клиент Cesium всё равно может переиспользовать текстуру. Ключ кеша = id+revision+z/x/y+canonical style/bands+render config version. Смена opacity — только frontend; смена style/bands/rev — новый provider/URL.

Cesium: `UrlTemplateImageryProvider` с WebMercatorTilingScheme, `Rectangle.fromDegrees(...bounds)`, minimumLevel 0, maximumLevel из metadata, `enablePickFeatures:false`; `url` с `{z}/{x}/{y}` и encoded query. Не использовать reverseY. Для разных источников один контракт.

## GET /api/metrics (P1; P0 замеры могут быть скриптом)
200 `{"uptime_s":12.3,"tile_requests":10,"tile_success":9,"tile_errors":1,"cache_hits":3,"cache_misses":6,"cache_bypass":0,"cache_bytes":1234,"latency_p50_ms":8.0,"latency_p95_ms":30.0,"sample_count":9}`. Счётчики с запуска, latency по последним <=1000 успешным тайлам, null пока нет выборки. Frontend опрашивает раз в 2–3 секунды только при доступности endpoint, не генерирует фиктивные значения. FPS отдельная оценка клиента во время движения; idle при requestRenderMode не сравнивать с активным FPS.

## Дополнения (не обещаны в P0)
`POST /api/rasters/{id}/optimize`, `GET /api/jobs/{job_id}`, `POST /api/rasters/upload` — зарезервированы, не реализовывать без уточнения и согласования схемы. Baseline оптимизация — отдельный локальный CLI/script и перезапуск/refresh, не HTTP. Демо может выбрать verified COG конфигурацией. Если endpoint отсутствует, UI кнопку скрывает.

## Ошибки
JSON `{"error":{"code":"INVALID_STYLE","message":"..."}}`; обернуть validation errors FastAPI в согласованный формат или согласовать явное исключение до frontend интеграции. Не выдавать traceback/локальные пути. Коды RASTER_NOT_FOUND, UNSUPPORTED_RASTER, INVALID_TILE, INVALID_STYLE, STALE_REVISION, BUSY, READ_FAILED, INTERNAL. UI показывает понятное сообщение и позволяет выбрать другой слой. Не повторять бесконечно запросы 4xx.

## Mock и совместимость
Mikle пишет mock в frontend/src/mocks с теми же полями, отдельный явный флаг; никогда автоматически подменять ошибку backend mock-данными. Федос тестирует JSON и PNG через TestClient, Mikle — интеграцию реальным ответом. При изменении API совместно обновить doc, схемы, mock, тесты в согласованной ветке. Версия 1 фиксируется до первой интеграции.
