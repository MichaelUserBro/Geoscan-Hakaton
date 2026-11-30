# Чек-лист команды (заполняют разработчики)
Не отмечать готовность без фактических проверок и SHA. Условные пункты помечать N/A с причиной. Владелец записи обновляет свой блок после согласования, чтобы не конфликтовать с другими. До 17:00 нет ответов заказчика.

## 30 ноября
- [x] INIT Mikle: main, docs, .gitignore, роли и общая база `c88036d`. Передача примеров API Федосу отдельно не подтверждена.
- [x] INIT-01 — каркас `70c0b60`. Подтверждены `npm ci`, `typecheck`, `build`, запуск backend и ответ `/api/health` напрямую и через Vite dev и preview.
- [x] INIT-02 — согласованный API v1 и ADR-17–26 в `c88036d`.
- [x] F-01 — критерии проверены на `5b371ed`. PR #1 слит в `main` коммитом `4aa53f2`.
  - F-01.4 — в production preview подтверждены автономный запуск Cesium, отрисовка WebGL 2.0, управление камерой, resize и локальная загрузка ресурсов. [Метрики и методика](../benchmarks/summary.md)
  - F-01.4 — реальный backend вернул HTTP 200 с `{"status":"ok","api_version":1}` напрямую на порту `8000` и через `/api/health` на порту `5173` в dev и preview. Схема `/openapi.json` подтвердила GeoRaster v1. `/docs` и `/redoc` вернули HTTP 404.
  - F-01.5 — стандартный `npm ci`, typecheck и production build прошли на Node.js `22.23.5` и npm `10.9.9`. Манифесты зависимостей совпали до и после установки.
- [ ] B-01 Python imports, health, исходная инвентаризация и запись HANDOFF.
- [ ] Встреча: CUSTOMER_QUESTIONS и DECISIONS обновлены.
- [ ] B-02 каталог и metadata.
- [ ] B-03 первый реальный XYZ PNG.
- [ ] F-02 реальный TIFF отображается правильно.
- [ ] B-04 gray/16-bit/multi/NoData.
- [ ] F-03 flyTo/visibility/opacity/styles.
- [ ] A-01/A-02 (если доступна): приём HANDOFF B-01 → A-01, аудит инвентаризации и spikes.
- [ ] 23:59 совместный MVP smoke, тег при готовности.

## 1 декабря
- [ ] F-04/F-05 UI, метрики и легенда (если доступны).
- [ ] B-05 корректность и coverage, P0 tests.
- [ ] B-06 bounded cache/metrics или documented fallback.
- [ ] Handoff GIS files с SHA, Anna подтверждает.
- [ ] A-03 COG или устранение критического пробела.
- [ ] B-07/F-06 совместная интеграция, production build.
- [ ] A-04 реальные benchmark results + environment.
- [ ] A-05 terrain только если принято решение.
- [ ] К 20:00 compatibility всех 10: pass/partial/unsupported/error/not_tested.
- [ ] F-07/B-08/A-06 release smoke и offline на ноутбуке.
- [ ] 22:00 freeze, никаких новых фич.
- [ ] 23:30 релизный SHA, тег, две успешные проверки, данные локально.
- [ ] 23:59 сдача. После — только защита в рамках регламента.

## Релизные доказательства (заполнить)
- SHA / tag:
- Устройство / OS / Python / Node:
- Backend tests:
- Frontend build/typecheck:
- Реальные файлы проверено X из 10:
- Ограничения:
- Raw benchmark location:
- Demo video location:
- Заказчик подтвердил / не подтвердил:
