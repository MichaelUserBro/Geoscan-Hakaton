# Данные и классификация
Источник: скриншоты задания и папок, переданные командой. Не инспектировали bytes TIFF. Названия/папки — подсказки, не фактические метаданные. Размеры, CRS, тип, bands, layout и наличие COG неизвестны. Входные материалы: https://disk.360.yandex.ru/d/Zhyc4ejuktGGog (ссылка из задания; файлы получить командой).

| Файл (как видно на скриншоте) | Группа/гипотеза | Проверить |
|---|---|---|
| 111.tif | в наборе DEM, неизвестно | count/dtype/CRS/units |
| Luchanovo_p3_DEM_elev.tif | DEM | float/int, scale, NoData, vertical datum |
| P376_2207_MagadanNatalka_DEM-1-8.tif | DEM | размер, CRS, mask, overviews |
| mong_50cm_DEM-1-0.tif | DEM | mask, resolution, CRS |
| Thermal_Gray.tif | 2_chanels_16_bit | какой канал данные, alpha? scale/offset, units |
| 15 квартал 10 выдел OPTO CIR.tif | 4_chanels_16_bit | порядок спектров, alpha, stats |
| 3bands.tif | 4_chanels_8_bit | реальный count и colorinterp |
| P122_1805_Banjaluka_ortho-2-14.tif | 4_chanels_8_bit | RGB/alpha, CRS |
| Micasence_REDEDGE.tif | multu_chanels | descriptions, bands, metadata |
| Sequoia_Sample_GEOTIFF_01.tif | multu_chanels | bands, mask, CRS |
Сохранять `.tif.aux.xml` рядом с TIFF; при наличии `.ovr`, `.msk`, world files — тоже. Не переименовывать отдельно от sidecars. Не считать XML отдельным растром.

## Инвентаризация B-01 / A-01
Рабочий файл — `benchmarks/private/inventory.csv`. При необходимости ошибки записываются в `benchmarks/private/inventory-errors.json` без абсолютных путей и приватных деталей. Оба пути исключены из Git. Конфиденциальные данные передаются только по согласованному закрытому каналу. Для публикации нужно отдельное разрешение.

1. Федос завершает исходную инвентаризацию в B-01 и прекращает редактировать рабочий файл перед передачей.
2. В записи `HANDOFF B-01 → A-01` Федос указывает имена артефактов, SHA коммита скрипта, SHA-256 переданных файлов и уровень доступа. Сами файлы передаёт по согласованному закрытому каналу.
3. Anna подтверждает получение и контрольные суммы. После подтверждения она дополняет и анализирует рабочую таблицу в A-01 как единственный редактор. Федос сохраняет переданный снимок для чтения. Смена редактора оформляется явной передачей.

Обход data/original; для каждого файл/size, width/height, count, dtypes, colorinterp, descriptions, units, scales/offsets, nodatavals, mask flags, block_shapes, compression, overviews, crs, affine, bounds, WGS84 bounds, tags (ограниченно), layout COG если подтверждён. Rasterio `open` в read-only; `src.read()` без окна запрещён для больших данных. Для sample — ограниченный out_shape/окна; всё равно возможна дорогая распаковка блоков, мерить отдельно. При возможности `gdalinfo -json` без stats. Не копировать необработанные XML в Git без разрешения.

## Две оси классификации
Техническая — факты о количестве/типе bands, интерпретации, геопривязке, storage. Семантическая — назначение (DEM, thermal, multispectral), только при наличии units, tags, документации или подтверждения пользователя. Не делать ML: прозрачные правила полезнее. Имена файлов — hint с пометкой. Классы сложности L1 RGB/RGBA uint8; L2 scalar/palette uint8; L3 высокобитные scalar/RGB, DEM/thermal; L4 выбор каналов, неоднозначные masks/projections; L5 геометрия рельефа (не базовое отображение). Оси ортогональны: CRS и layout повышают сложность независимо от числа каналов.

## Алгоритм
1. Нечитаемый файл получает статус `error`. При отсутствии надёжной геопривязки или CRS использовать `unsupported` с объяснением. Проверить конечность WGS84 bounds. Частичное полярное покрытие ограничить допустимой областью Web Mercator (примерно ±85,051129°). Растры целиком за пределами этой области и растры, пересекающие антимеридиан, получают `unsupported` по API v1.
2. Явные red/green/blue по `colorinterp` → RGB с указанными индексами, alpha только при подтверждённом alpha. Если palette и доступна color table — palette; nearest. Если один числовой band → scalar. Если 2/4+ bands без доказанного RGB(A) → multiband, default gray первого пригодного не-alpha канала, ручной выбор. Явный gray+alpha → scalar. Не отождествлять count=4 с alpha. Не применять NDVI к случайным каналам.
3. Статистика для числовых каналов на уровне файла: bounded sample (например максимум 512×512 на канал, отдельные окна если узкие valid области); исключить masked/NaN/Inf, alpha не считать обычным каналом. Для uint8 RGB default [0,255]; для других — P2/P98 valid, fallback min/max если P2=P98, constant band — нейтральное значение и warning с корректным диапазоном для renderer. Нет валидных пикселей → явно сообщить; не рисовать выдуманную картинку. Сохранить выборку/способ расчёта. Не вычислять диапазон на каждый тайл.
4. Renderer читает выбранные каналы через rio-tiler, reprojection to tile, применяет один и тот же stretch для всех тайлов и маску. `u8=round(255*clip((v-lo)/(hi-lo),0,1))`. Прежде чем cast, обработать invalid. Для rgb три канала с фиксированным stretch; gray 1 канал; color применяет colormap к scalar; palette индекс → RGBA по таблице (не интерполировать категории). Если отдельная alpha полупрозрачная — сохранять её интенсивность при поддержке; учитывать mask/nodata и alpha, не просто выбрасывать нули. Тестировать реальные semantics rio-tiler (маска выбранных каналов и intersection); политика маски: пиксель валиден если все используемые каналы валидны, alpha ограничивает прозрачность. Если библиотека объединяет иначе, исправить/явно зафиксировать. Bilinear допустим для непрерывных/фото, nearest для масок/палитр; baseline nearest, затем проверка качества. PNG RGBA. NoData/outside прозрачный, не чёрный.
5. Смысл DEM — цветовая карта высот (если units известны, показать), это не реальная геометрия. Thermal — показывать raw values/units, не °C без доказанной калибровки. CIR — не называть natural RGB, если порядок не доказан.

## COG (A-03)
Начать с direct; оптимизировать только если измерена задержка/чтение либо обнаружены крупные strips без overviews. `is_tiled` не доказывает COG. Проверить доступность COG driver через Rasterio/GDAL. Создать новый файл в data/optimized, lossless compression, internal tiled layout, overviews, BigTIFF при необходимости; nearest для категорий, подходящий resampling для continuous. Не терять metadata/masks; проверить оригинал vs COG по точкам/тайлам/границам, не подменять до проверки. Сохранять map id -> optimized path локально. Отдельно измерять preprocessing time, disk overhead, cold/warm tiles. Не обещать COG ускорение без результата. При недостатке времени оставить direct.
