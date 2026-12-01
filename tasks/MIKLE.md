# Mikle — Team Lead / Frontend
Твоя цель: показать реальный GeoTIFF в Cesium до конца 30.11, затем профессиональный интерфейс и стабильную интеграцию. Владелец frontend/, общих документов, scripts/ и архитектуры. Не реализовывай backend параллельно с Федосом. Все часы МСК; время задач ориентировочное, включает исследование/проверки. Читай MASTER_PLAN, ARCHITECTURE, API_CONTRACT, AGENTS.

## INIT — 30.11, 12–13 (P0)
Ветка/первичный коммит: только человек. Распакуй комплект в корень репозитория, проверь .gitignore, установи main, commit/push; сообщи SHA. Назначь роли в чате, уточни окно Anna, дай ссылку на docs. Определи demo laptop позже. Проверь доступ к данным, не складывай TIFF в Git. Согласуй API v1 и отправь Федосу пример metadata/tile. Создай ветку `feat/frontend-bootstrap` от main. Готово: у всех один начальный SHA, все знают свои папки, дедлайн и контрольные точки.

### INIT-01 — Project Scaffold (P0)
Ветка `chore/project-scaffold`. Подготовить общий каркас по ARCHITECTURE: каталоги frontend, backend, тестов, benchmarks, scripts и локальных данных, минимальные точки входа, манифесты зависимостей и `GET /api/health` по API_CONTRACT. Проверить локальный запуск и Vite proxy в dev и preview. Каркас служит общей основой для задач F-01, B-01 и A-01.

### INIT-02 — Finalize API v1 (P0)
Ветка `docs/finalize-api-v1`. Внутренний API v1 согласован командой и описан в API_CONTRACT и ADR-17–26. Перед параллельной разработкой сверить README, тестовую матрицу, критерии задач участников и передачу инвентаризации B-01 → A-01. Критерии завершения документации — согласованные правила без блокирующих расхождений и успешный `git diff --check`. ADR-13–16 ждут ответов заказчика.

## F-01 — 13–15 (P0): запускаемый Cesium
Файлы frontend/package.json, lock, vite.config.ts, src/main.ts, src/cesium/viewer.ts, CSS. Используй vanilla-ts Vite из каркаса, подключи Cesium и локальные static assets по официальному примеру. Проверь совместимые версии, lock, TS strict и существующий `typecheck`. Проверь Vite proxy `/api` для dev и preview, порты 5173/8000 и bind loopback. Установи CSS widgets; копируй Workers, Assets, ThirdParty, Widgets и CESIUM_BASE_URL. Создай Viewer с baseLayer false, отключи сетевой geocoder и picker, ellipsoid. Не нужен токен. Контейнер карты имеет ненулевой размер; resize. Камера вращается и зумит; проверить DevTools и отключённую внешнюю сеть. Запусти build/typecheck. Готово: globe виден, assets доступны локально, нет ошибок WebGL/404. Коммит `feat(frontend): bootstrap offline Cesium viewer`. Если 45 минут блокер — минимальный официальный Vite example; не трать время на CSS.

## F-02 — 15–20 (P0): API client + первый raster
Ветка `feat/frontend-raster-layer`. Создай TS types и клиент по согласованному API v1 для health/list/details/styles, общий разбор ошибок и AbortController для устаревших запросов. Метрики подключаются в F-05. Mock использует те же схемы по явному dev flag. Выведи список, loading/empty/error. Для `ready` со стилем проверь `revision` и `default_style_id`, затем собери `UrlTemplateImageryProvider` с `WebMercatorTilingScheme`, `Rectangle.fromDegrees` и прямым XYZ по контракту. Для `unsupported` покажи причину. Для пустого `items` жди допустимого выбора каналов либо оставь слой выключенным и покажи предупреждение. При переключении удаляй старый provider/layer, flyTo использует bounds из API.

Объедини параллельные `409 STALE_REVISION` в один цикл загрузки metadata и `/styles`, сверки и пересоздания provider. Проверь такой же лимит для ошибки Cesium без HTTP-статуса и остановку после повторной ошибки. До готовности backend используй synthetic/mock, затем с Федосом выполни сценарии CesiumJS из TESTING. Полную интеграционную проверку восстановления ревизии на реальном API проводи после готовности `/styles` в B-04. Готово, когда реальный слой работает по согласованному API, контрольный тайл расположен верно, неподдерживаемый слой не создаётся и запросы остаются локальными. На встречу 17:00 — CUSTOMER_QUESTIONS, обновить DECISIONS к 17:30, уведомить владельцев. Если backend не готов к 20:00 — оставить mock только для разработки и вместе выбрать резерв.

## F-03 — 20–23 (P0): слои и базовая визуализация
Ветка `feat/frontend-layer-controls`. Левый sidebar: каталог и слой, переключатель видимости, opacity 0..1, кнопка «К слою». Details: width/height, bytes, CRS, count, dtype, mask/warnings, classification. Style selector из API, custom gray single band/rgb three bands; индексы 1-based, не включать подтверждённый alpha в список данных. При выборе пересоздай provider с новым URL; при opacity меняй только alpha. Ограничь активные слои при проблеме GPU, порядок явный. UI текст через textContent. Добавь loading, ошибки tile/provider; не бесконечно ретраить 4xx. Готово: RGB и scalar/DEM работают, multi можно выбирать по мере готовности B-04; ошибки видны. 23–00: joint smoke, тег mvp-1 только если работает. Фиксировать ограничения, не отмечать pass по mock.

## F-04 — 01.12 00–03 (P1 / часть ночи)
Ветка `feat/frontend-polish`. Тёмный UI: карта максимальна, компактные боковые панели, шапка со статусом backend, понятная легенда/цвета, предупреждения, клавиатурные focus states. Проверить 1366×768 и 1920×1080. Поддержка смены/удаления слоя, сохранение выбора в памяти, не добавлять БД. Настроить resize и requestRenderMode при необходимости; проверить requestRender при изменениях. Не делать ночной рефакторинг контрактов. Остановиться к 03:00 либо раньше при усталости, сон до ~10. Сохранить SHA.

## F-05 — 10–14 (P1): показатели и полнота
Ветка `feat/frontend-metrics`. Подключи GET /metrics только когда реализован; poll 2–3 s с остановкой при ошибке/уходе; показать реальные cache hit/miss, p50/p95, latency label. Если endpoint отсутствует — «недоступно», не числа. FPS — оценка только при движении; idle не выдавать за производительность. Legend для доступных стилей, диапазон и units только из metadata. Проверь смену bands и revision. Вместе с Федосом проходишь compatibility; если какая-то категория не работает — приоритет исправления выше дизайна. Готово: UI корректно отображает весь API и не скрывает limitations.

## F-06 — 14–18 (P0 release)
Интеграция Anna/Fedos: после handoff узнать source revision; при переключении optimized refresh metadata/provider. Реальный terrain только по ADR и при готовом контракте. `npm ci`, typecheck, build, preview; проверить локальные assets и proxy. Корневой `start.ps1` добавлен в PR #6. Ручной запуск в двух терминалах описан в README. Не меняй Python lock без Федоса. Снимки UI и camera scenario для демо; сырьё не публиковать без разрешения. К 18:00 решить, какие P1 войдут в release.

## F-07 — 18–23:59 (P0)
18–20: полный smoke на demo laptop, интеграция данных и метрик. 20–22: исправить только blocker, собрать production preview, проверка всех P0. В 22:00 freeze; до 23:30 только критические фиксы согласованно. Проверь clean checkout, оба запуска offline, Git status/remote SHA, тег release-demo. 23:30 release freeze, сдать до 23:59. Сохранить видео/скрины, список известного unsupported, реальные таблицы Anna. После сдачи — доклад по DEFENSE_PLAN. Не рисковать рабочей версией ради одной фичи.

## Критерии лично
- Нет обязательной сети, реальная карта и корректная геопривязка.
- Все обязательные API связаны, UI сообщает ошибки, не подменяет mock.
- Показ разных классов, смена style, opacity, flyTo, метрики (где доступны).
- Все разработчики знают актуальный SHA, scope и блокеры; main стабилен.
- Ты можешь объяснить provider/XYZ, assets, кеширование, ограничения GPU и решения команды.
