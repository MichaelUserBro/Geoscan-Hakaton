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

## Добавление решения
Дата МСК, ID, автор, контекст, принятое решение, альтернативы, последствия для задач, владелец, подтверждение Mikle и затронутых разработчиков, SHA. Не удалять историю, помечать superseded. После встречи заполнить PENDING. Приоритет: явные правила заказчика > согласованное новое ADR + обновлённый контракт > исходный план. При несогласованности остановить конфликтующую работу.
