# Журнал архитектурных решений (ADR)
Статус: ACCEPTED — команда согласовала; DEFAULT — рабочее решение, проверить на практике; PENDING — зависит от заказчика.

| ID | Статус | Решение / обоснование |
|---|---|---|
| ADR-01 | ACCEPTED | Mikle lead/frontend, Федос backend, Anna GIS/perf; не блокировать первый день Anna |
| ADR-02 | ACCEPTED | TypeScript/Vite/CesiumJS/CSS без framework — минимальный стек |
| ADR-03 | ACCEPTED | Python 3.12 FastAPI/Rasterio/rio-tiler/NumPy — известный API и GIS |
| ADR-04 | ACCEPTED | Local modular monolith, dynamic tiles, COG as needed; разрешение заказчика отдельно |
| ADR-05 | ACCEPTED | Windows native основной, Docker опционально |
| ADR-06 | ACCEPTED | Все люди коммитят/пушат/интегрируют main после sync и tests; PR опциональный; архитектуру согласует Mikle |
| ADR-07 | ACCEPTED | ИИ не совершает Git write operations, не меняет архитектуру самостоятельно |
| ADR-08 | ACCEPTED | Тёмный профессиональный GIS UI и performance panel; сначала MVP |
| ADR-09 | DEFAULT | GeoRaster — рабочее название; Node 22 LTS, localhost ports 5173/8000, XYZ 256 WebMercator |
| ADR-10 | DEFAULT | P0 каталог локальной папки, без upload; raw immutable, sidecars рядом, нет БД |
| ADR-11 | DEFAULT | Direct first, bounded LRU P1, COG отдельной копией по измерениям; 4 concurrent tile jobs / 128 MiB cache как начальные ограничения |
| ADR-12 | DEFAULT | Автоклассификация структуры + ручные bands; semantically unknown допустим |
| ADR-13 | PENDING | Backend allowed? |
| ADR-14 | PENDING | COG/preprocessing allowed? |
| ADR-15 | PENDING | Real DEM terrain mandatory? |
| ADR-16 | PENDING | Upload/hidden data/metrics/publishing/AI rules/defense conditions? |
| ADR-17 | ACCEPTED | `GET /api/rasters` проверяет актуальность каталога при каждом запросе. Для неизменившихся файлов допустимо повторно использовать результаты с корректной инвалидацией. Перезапуск и watcher для обновления не требуются. Владелец — Федос (B-02). |
| ADR-18 | ACCEPTED | Все ошибки API, включая валидацию FastAPI, используют `{"error":{"code":"ERROR_CODE","message":"..."}}` и сохраняют соответствующий HTTP-статус. Абсолютные пути, traceback и внутренние детали в ответы не попадают. Владелец — Федос, клиентская интеграция — Mikle (F-02). |
| ADR-19 | ACCEPTED | Swagger UI и ReDoc отключены для независимости от внешних CDN. Схема `/openapi.json` доступна. Владелец — Федос. |
| ADR-20 | ACCEPTED | Федос создаёт начальную инвентаризацию в B-01. Anna дополняет и анализирует её в A-01 после согласованной передачи. У файла один редактор на каждом этапе. Путь и порядок передачи уточнены в ADR-26. |
| ADR-21 | ACCEPTED | Metadata для `unsupported` возвращается с 200 и полной схемой из API_CONTRACT. `/styles` использует согласованные статусы и коды. Для `ready` без пресетов возвращается 200 с пустым `items` и `default_style_id: null`. Владельцы — Федос (B-02/B-04) и Mikle (F-02). |
| ADR-22 | ACCEPTED | ID — первые 24 hex-символа SHA-256 относительного пути исходника внутри `data/original/` в UTF-8, с разделителем `/` и написанием имён как на диске. Коллизии проверяются. Оптимизированная версия сохраняет ID исходника. Владелец — Федос (B-02/B-07). |
| ADR-23 | ACCEPTED | Каталог, metadata и `/styles` используют одинаковые `revision` и `default_style_id` в пределах снимка растра. `default_style_id` равен `null` или ссылается на доступный пресет. Владельцы — Федос (B-02/B-04) и Mikle (F-02). |
| ADR-24 | ACCEPTED | Один автоматический цикл восстановления слоя после `409 STALE_REVISION`. Параллельные ошибки объединяются, metadata и `/styles` обновляются один раз. Provider пересоздаётся по согласованной новой ревизии. Ошибка без HTTP-статуса использует тот же лимит проверки. При повторной ошибке автоматическое восстановление прекращается. Владелец — Mikle (F-02). |
| ADR-25 | ACCEPTED | P0 ограничен областью Web Mercator (примерно ±85,051129°). Частичное полярное покрытие обрезается по её границам. Растры вне области и пересекающие антимеридиан имеют статус `unsupported`. Совместимость XYZ, PNG и границ с CesiumJS проверяют Федос и Mikle. |
| ADR-26 | ACCEPTED | `benchmarks/private/inventory.csv` и необязательный `benchmarks/private/inventory-errors.json` исключены из Git. Федос передаёт файлы Анне по согласованному закрытому каналу. В `HANDOFF B-01 → A-01` указываются имена артефактов, SHA коммита скрипта, SHA-256 файлов и уровень доступа. После подтверждения Anna — единственный редактор. |

ADR-17–26 оформлены 30.11.2026 (МСК) по задаче INIT-02 с утверждением Team Lead. Внутренний API v1 согласован в [API_CONTRACT.md](API_CONTRACT.md). SHA появится после ручного коммита.

## Добавление решения
Дата МСК, ID, автор, контекст, принятое решение, альтернативы, последствия для задач, владелец, подтверждение Mikle и затронутых разработчиков, SHA. Не удалять историю, помечать superseded. После встречи заполнить PENDING. Приоритет: явные правила заказчика > согласованное новое ADR + обновлённый контракт > исходный план. При несогласованности остановить конфликтующую работу.
