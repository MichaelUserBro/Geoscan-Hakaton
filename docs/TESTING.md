# Проверки и критерии приёмки
Команды целевые, требуют реализованных модулей. Перед merge соответствующая проверка обязательна. Перед релизом — все P0 и принятые P1. Синтетические fixtures создавать в temp dir через Rasterio; не коммитить заказчиковские TIFF.

## Backend
Из корня ` .\.venv\Scripts\python.exe -m pip check `; ` .\.venv\Scripts\python.exe -m pytest backend/tests -q ` (настроить import path в pytest config; Федос). Использовать FastAPI TestClient/httpx, temp data dir. Минимальный набор:
| ID | Проверка | Ожидание |
|---|---|---|
| T01 | /health без данных | 200, API v1 |
| T02 | каталог пуст/один валидный/повреждённый TIFF | 200, изоляция ошибок, только TIFF, sidecars не items |
| T03 | synthetic RGB uint8 CRS EPSG:4326 | bounds WGS84, корректный порядок каналов |
| T04 | synthetic projected CRS, например EPSG:32636 | tile и bounds правильны; сравнение с известной точкой |
| T05 | scalar uint16/float32, known gradient | fixed stretch, без швов, NoData/NaN transparent |
| T06 | RGBA с частичной alpha; multiband 4/5 без alpha | alpha корректная; четвёртый не маска без metadata |
| T07 | custom bands, invalid indexes/style | правильные цвета, 422 invalid |
| T08 | отсутствует CRS/повреждённый TIFF | unsupported/error, не ложный слой |
| T09 | tile вне extent, z/x/y invalid, unknown id, stale rev | прозрачный 200 вне extent; 422/404/409 по контракту |
| T10 | PNG decode | 256×256 RGBA, content-type image/png |
| T11 | cache (если реализован) | HIT/MISS, bounded eviction, style/revision isolation |
| T12 | COG (если реализован) | metadata/masks/sample values сохранены; original untouched |
| T13 | path traversal/недоверенный ID, symlink outside | не читать вне root; не выдавать пути |
| T14 | 4+ параллельных запроса | нет зависаний/утечек handles, ограниченная память; 503 допустим при перегрузе |

## Frontend
`cd frontend; npm.cmd ci; npm.cmd run typecheck; npm.cmd run build` (Mikle добавляет `typecheck` → `tsc --noEmit` и проверяет strict). Manual smoke в Edge/Chrome: пустой каталог, реальный каталог, ошибки backend, переключение слоёв/opacity, смена style, flyTo, pan/zoom, отсутствие сети (отключить внешний интернет, loopback оставить), DevTools console/network без неожиданных 404/500, assets локальны. На restart Cesium нет утечки providers/слоёв, controls не блокируют карту. При stale rev обновить, не зациклить. Mock исключительно явный dev режим.

## Совместная проверка реальных данных
Для каждого из 10: открыть metadata, проверить CRS/bounds по известному участку или независимой ГИС (например QGIS если доступен), проверить внешний вид, pan/zoom, NoData, bands и легенду, зафиксировать latency/traffic при выбранном сценарии. Таблица `benchmarks/compatibility.csv`: filename, kind, expected, actual, status(pass/partial/unsupported/error/not_tested), evidence, reason. Не ставить pass только за получение PNG — географическое положение и значения должны быть разумны. Если реальные данные не доступны, отметить not_tested. Визуальные скрины без приватных данных либо локально.

## Релизный smoke (два успешных запуска)
1. Выбрать ноутбук; проверить место для TIFF и COG, Python/Node/GPU. Запустить с чистого checkout конкретного SHA (данные копировать отдельно); install зависимостей при наличии сети заранее. `npm ci` и `pip check`, `build`.
2. Отключить внешнюю сеть; открыть app в production preview; проверить локальные Worker/Assets/Widgets/ThirdParty.
3. Показать RGB, scalar/DEM, multiband, invalid file; переключение, метрики, легенду; перезагрузить страницу. Проверить воспроизводимость повторным запуском.
4. Зафиксировать SHA, дату, hardware, тесты, известные ограничения; тег вручную; записать резервное видео. Не удалять последнюю стабильную версию. Условные метрики не включать в релизный UI.
