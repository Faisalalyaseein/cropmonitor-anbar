# CropMonitor Anbar

QGIS plugin and Python tool that maps cultivated land and centre-pivot irrigation circles from free Sentinel-2 images, for the Directorate of Agriculture and the Governorate of Anbar (Iraq). It runs on your own computer; the images and results stay there.

**Status: draft (v0.3.4, experimental).** All thresholds are assumptions and no accuracy figure exists yet. Use the numbers to plan field checks, not as final statistics.

## What it gives you
- Cultivated area (winter crops, April; summer crops are experimental) per nahia or qadaa or any polygon layer.
- Detected pivot circles (confirmed and probable) and review flags (near water, reed, wadi, evergreen).
- Optional: pivots per farm for a farms/contracts layer (kept on your computer, never uploaded).
- An HTML report and an A4 map (PDF) per run. Arabic and English interface.

## Install (QGIS 3.34 or newer, including QGIS 4.4, Windows)
**Option 1: add the repository once, get updates automatically**
1. QGIS > Plugins > Manage and Install Plugins > Settings > Add...
2. URL: `https://raw.githubusercontent.com/Faisalalyaseein/cropmonitor-anbar/main/plugins.xml`
3. Tick "Show also experimental plugins", then search "CropMonitor Anbar" and install.

**Option 2: from a ZIP**
1. Download `cropmonitor_qgis_0.3.4.zip` from [Releases](https://github.com/Faisalalyaseein/cropmonitor-anbar/releases/latest).
2. QGIS > Plugins > Manage and Install Plugins > Install from ZIP.

On first run press **Install components** (internet, about 5 to 10 minutes, once per computer).

## User guide (Arabic)
`docs/CropMonitor_UserGuide_ar_101226_v3.pdf` (also `.docx`).

## دليل مختصر
إضافة QGIS تقدّر المساحات المزروعة والمحاور المحورية من صور Sentinel-2 المجانية لمديرية زراعة الأنبار ومحافظة الأنبار. التشغيل على جهازك والصور والنتائج تبقى عنده. نسخة تجريبية: الحدود افتراضات ولم تُقَس الدقة. طريقة التثبيت أعلاه، والشرح الكامل في الدليل.

## Data and privacy
No farm, contract or field-sample data is in this repository. Imagery: Sentinel-2 L2A (ESA/Copernicus) via Microsoft Planetary Computer. Other sources used by the analysis: JRC Global Surface Water, ESA WorldCover, Impact Observatory/Esri land cover, Copernicus DEM GLO-30. The plugin bundles Anbar nahia and qadaa boundaries (`qgis_plugin/cropmonitor_qgis/data`).

## Develop
```
pip install -e .
pytest
```
`release/build_release.py` assembles the plugin ZIP (needs the built wheel in `release/wheels`).

## Credits and licence
Developed within the GIZ project "Improving Climate Resilience and Social Cohesion in Anbar (ICCA)" with the Directorate of Agriculture and the Governorate of Anbar. Author: Faisal Alaa. Licence: GPL-3.0 (see `LICENSE`).
Issues and questions: use the GitHub Issues tab.
