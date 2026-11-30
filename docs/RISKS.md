# Риски и резервные сценарии
| Риск | Признак / срок решения | Резерв / владелец |
|---|---|---|
| Backend запрещён заказчиком | 17:00 | Mikle утверждает client-only: GeoTIFF.js, File/Blob window reads, Web Workers, custom imagery provider; proj4 только при необходимости и согласовании. Урезать scope, сначала RGB + scalar; не обещать те же возможности. Федос пишет browser decoder/metadata, Mikle Cesium, Anna сложные CRS/benchmark. |
| COG запрещён | 17:00 | direct rio-tiler, LRU; исключить derived files, сравнить cache/no cache. |
| Реальный DEM-рельеф обязателен | 17:00 | A-05 становится P0, Mikle выделяет frontend terrain module, Anna bounded DEM heightmap/mesh spike, Федос height endpoint по новому контракту; сначала ограниченный участок одного DEM, CRS/vertical units/NoData проверены. Урезать COG/UI/P2. Если не успеваем — честно показать частичную поддержку. |
| Windows GIS wheels не ставятся | 45 мин | проверить Python x64, чистый venv, pip, binary wheel совместимость; conda-forge в отдельном env (согласовать); Docker только если доступен, Anna помогает вечером; не ставить неизвестные DLL. |
| rio-tiler renderer не работает | нет PNG к 20:00 | минимальный TiTiler локально с теми же стилями/прокси, либо Rasterio WarpedVRT window; если разрешено — предгенерированные XYZ для выбранных файлов. Сохранять API, фиксировать изменения и замеры. |
| Огромный striped TIFF медленный | spike inventory/первый tile | COG при разрешении, bounded concurrency, не читать весь raster; не конвертировать всё заранее. |
| Нет CRS/нестандартная геопривязка | metadata | явный unsupported; запросить подтверждение заказчика, не угадывать. |
| Цветовые швы/неправильные маски | T05/T06 | fixed global stretch, nearest, тест synthetic; COG не включать пока не пройдёт. |
| Нет данных или сломан download | первый час | синтетические TIFF + один доступный реальный, пометить not_tested; не подменять реальные результаты. |
| Cesium сеть/токен/assets | F-01, offline smoke | baseLayer false, ellipsoid, локальные workers; отключить внешние виджеты; без внешней подложки работает raster. |
| Нет памяти/падает GPU | во время pan | ограничить число активных слоёв, resolutionScale (например 0.75 после сравнения), requestRenderMode, ограничить tile zoom/cache; не скрывать качество. |
| Конфликт Git / race | любой merge | fetch/merge в свою ветку, повтор тестов, no force. Если main сломан — revert/fix. |
| Anna недоступна | 14:00 01.12 | core работает без неё; Федос оставляет baseline, Mikle делает минимум benchmark; P2 вычеркнуть. |
| Дедлайн близко | 18:00/22:00 | убрать неготовые features из UI, сохранить last green tag; не переписывать проект. |
| Нет интернета/другой ПК на защите | уточнить 17:00 | локальный комплект, зависимости заранее, два smoke, видео и скриншоты. |

Если резерв меняет контракт или стек, Mikle фиксирует решение, владельцы согласуют изменения до кода. Резерв — план, не гарантия реализации.
