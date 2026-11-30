# GeoRaster — командный старт
Версия плана 1.0 • 30.11.2026 • дедлайн кода 01.12.2026 23:59 МСК. GeoRaster — рабочее название.

## Сначала прочитать
1. [Общий план](docs/MASTER_PLAN.md), [архитектура](docs/ARCHITECTURE.md), [согласованный внутренний контракт API v1](docs/API_CONTRACT.md).
2. Свой план: [Mikle](tasks/MIKLE.md), [Федос](tasks/FEDOS.md), [Anna](tasks/ANNA.md).
3. [Git](docs/GIT_WORKFLOW.md), [правила команды](CONTRIBUTING.md), [AGENTS.md](AGENTS.md).
4. [Чек-лист](tasks/CHECKLIST.md), [журнал решений](docs/DECISIONS.md). При противоречии остановиться и спросить Mikle; новые решения фиксируются в журнале и соответствующем контракте.

## Что строим
Локальная браузерная ГИС: каталог GeoTIFF, анализ структуры, выбор способа визуализации, динамические XYZ PNG-тайлы в CesiumJS, метрики, оптимизация при необходимости. Цель — проверить все 10 видимых в наборе TIFF, а не гарантировать поддержку любого TIFF. Исходных файлов в комплекте документов нет.

## Первые действия
Mikle создаёт начальный коммит документации и .gitignore в пустом репозитории. Остальные клонируют после сообщения с SHA. Положить TIFF вместе с `.aux.xml`, `.msk`, `.ovr` (если есть) в `data/original/`, сохраняя исходные папки. Никаких больших данных в Git. Каждый устанавливает Git, Node 22 LTS начиная с 22.17 по текущему манифесту, Python 3.12 x64. Проверить `git --version`, `node --version`, `npm.cmd --version`, `py -3.12 --version`. Windows PowerShell, VS Code/другая IDE. Не менять глобальную execution policy.

## Локальный запуск
Если нужен API, запустите backend из корня репозитория в отдельном терминале.
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```
Для запуска frontend из корня репозитория откройте отдельный терминал и выполните команды ниже. Диапазон проекта — Node.js 22.x начиная с 22.17.0. Для F-01 проверены Node.js `22.23.5` и npm `10.9.9`.
```powershell
cd frontend
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```
Откройте http://127.0.0.1:5173. Базовый глобус F-01 запускается при выключенном backend. CesiumJS загружает ресурсы из `/cesiumStatic/` и строит поверхность эллипсоида локально. Для этого запуска достаточно loopback, подложка и токен Cesium Ion не требуются.

При запущенном backend `/api/health` доступен через прокси Vite в dev и preview. Машиночитаемая схема доступна на http://127.0.0.1:8000/openapi.json. Swagger UI и ReDoc отключены, чтобы исключить загрузку ресурсов с внешних CDN. После реализации каталога `GET /api/rasters` будет проверять его актуальность при каждом запросе, без перезапуска сервера.

В папке `frontend` выполните `npm.cmd run typecheck` и `npm.cmd run build`. Для production preview остановите dev и выполните `npm.cmd run preview`. Оба сервера используют `127.0.0.1:5173`, а прокси направляет `/api` на `127.0.0.1:8000`. Docker необязателен. [Базовые замеры F-01](benchmarks/summary.md)

## Документы
- [Классификация](docs/DATA_CLASSIFICATION.md), [тесты](docs/TESTING.md), [бенчмарки](docs/BENCHMARKS.md), [риски](docs/RISKS.md).
- [Вопросы заказчику](docs/CUSTOMER_QUESTIONS.md), [защита](docs/DEFENSE_PLAN.md), [источники](docs/SOURCES.md).
