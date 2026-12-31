# CropMonitor Anbar

QGIS plugin and Python tool that maps cultivated land and centre-pivot irrigation circles from free Sentinel-2 images, for the Directorate of Agriculture and the Governorate of Anbar (Iraq). It runs on your own computer; the images and results stay there.

**Status: draft (v0.8.24, experimental).** All thresholds are assumptions and no accuracy figure exists yet. Use the numbers to plan field checks, not as final statistics.

## What it gives you
- Cultivated area (winter crops, April; summer crops are experimental) per nahia or qadaa or any polygon layer.
- Detected pivot circles (confirmed and probable) and review flags (near water, reed, wadi, evergreen).
- Optional: pivots per farm for a farms/contracts layer (kept on your computer, never uploaded).
- An HTML report and an A4 map (PDF) per run. Arabic and English interface.
- The Run tab works in three steps: the area, the harvest year and the stage (April final, late February, December, November as the comparison, or your own dates), then the optional contracts layer. The dashboard has the same year, season and stage choice under its title.
- Before a run: one click checks images, blocks and disk space; after it: how many farms were not seen.
- Your contracts layer is linked once on the Run tab: you say which column means what (holder, numbers, sector, parcel and your own extra fields). Optional polygon layers of irrigation projects and sectors give a filter and totals per place.
- Early emergence (preliminary): a December to early March analysis against the November one shows ground that has turned green. With the April analysis each contract also gets a season path. Neither is verified in the field.
- A web dashboard (new in 0.8, Arabic), opened from the Results tab: statistics and a map by year and season, filters, entering the crop and irrigation type of a field, cutting, merging and pivot circles, a contracts tab (search, one card per contract, history by season, contract events, adding a missing contract by coordinates, an A4 contract map), passing the entries to another computer by flash drive, and loading the corrected layer back into QGIS. Also a two page season report of a district or sub-district, and a field visit list sent to phones as a Mergin Maps project whose answers come back into the dashboard. The user guide (chapters 16 and 17) covers it and the file structure.

## Install (QGIS 3.34 or newer, including QGIS 4.4, Windows)
**Option 1: add the repository once, get updates automatically**
1. QGIS > Plugins > Manage and Install Plugins > Settings > Add...
2. URL: `https://raw.githubusercontent.com/Faisalalyaseein/cropmonitor-anbar/main/plugins.xml`
3. Tick "Show also experimental plugins", then search "CropMonitor Anbar" and install.

**Option 2: from a ZIP**
1. Download `cropmonitor_qgis_0.8.24.zip` from [Releases](https://github.com/Faisalalyaseein/cropmonitor-anbar/releases/latest).
2. QGIS > Plugins > Manage and Install Plugins > Install from ZIP.

On first run press **Install components** (internet, about 5 to 10 minutes, once per computer).

## User guide (Arabic)
- Short illustrated guide (start here): `docs/CropMonitor_UserGuide_ar_301226_v7.pdf` (also `.docx`). Its screenshots use invented contracts and names, and still show the plugin panel and the dashboard header of 0.8.23; 0.8.24 rearranged both.
- Full guide (options, indices, file structure): `docs/CropMonitor_UserGuide_ar_231226_v5.pdf` (also `.docx`).

## The dashboard
It runs on your computer only (`http://127.0.0.1:8765/`) and uses your own contracts file (GeoPackage): the plugin finds it or asks for it, and checks it before using it. The dashboard also opens without one; inside and outside contracts are then not worked out, and the "Contracts file" button adds it later. Names and numbers are shown exactly as the file has them; a contract without a name is shown without one. There is **no sign-in** by default: anyone using the computer can open and edit it. Accounts and roles exist in the code and are switched on with `"login": true` in `dashboard.json`; do not put the dashboard on a network without them, HTTPS and a developer's review. The background map layers are fetched from Esri and OpenStreetMap. The logos in `dashboard/web/img` belong to their owners and are not covered by the licence. Third-party notices: Leaflet (`dashboard/web/vendor/leaflet/LICENSE.txt`), Cairo font (`dashboard/web/fonts/OFL_Cairo.txt`).

## دليل مختصر
إضافة QGIS تقدّر المساحات المزروعة والمحاور المحورية من صور Sentinel-2 المجانية لمديرية زراعة الأنبار ومحافظة الأنبار. التشغيل على جهازك والصور والنتائج تبقى عنده. نسخة تجريبية: الحدود افتراضات ولم تُقَس الدقة. طريقة التثبيت أعلاه، والشرح الكامل في الدليل.

## Data and privacy
No farm, contract or field-sample data is in this repository, and none of what you enter in the dashboard leaves your computer. Imagery: Sentinel-2 L2A (ESA/Copernicus) via Microsoft Planetary Computer. Other sources used by the analysis: JRC Global Surface Water, ESA WorldCover, Impact Observatory/Esri land cover, Copernicus DEM GLO-30. The plugin bundles Anbar nahia and qadaa boundaries (`qgis_plugin/cropmonitor_qgis/data`).

## Develop
```
pip install -e .
pytest tests dashboard/tests   # the dashboard tests also need geopandas
```
`release/build_release.py` assembles the plugin ZIP (needs the built wheel in `release/wheels`).

## Credits and licence
Developed within the GIZ project "Improving Climate Resilience and Social Cohesion in Anbar (ICCA)" with the Directorate of Agriculture and the Governorate of Anbar. Author: Faisal Alaa. Licence: GPL-3.0 (see `LICENSE`).
Issues and questions: use the GitHub Issues tab.
