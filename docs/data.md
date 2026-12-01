# Game data: editing and sources

Each game reads one generated JSON file. Edit the inputs in `data/`, then rerun the build script; do not edit the generated files by hand. `tests/test_*.py` rebuild the data and fail if the generated file is out of date.

| Game | Inputs | Build | Output |
|---|---|---|---|
| Universities | `data/raw/moe_u1_114.csv`, `data/raw/wikidata_higher_ed_tw.json`, `data/coord_overrides.json`, `data/university_aliases.json` | `python tools/build_universities.py` | `games/universities/schools.json` |
| Live houses | `data/review/livehouses.csv` (rows with `keep` = `Y`), `data/livehouse_coords.json` | `python tools/build_livehouses.py` | `games/livehouses/livehouses.json` |
| Festivals | `data/review/festivals.csv` (`keep` = `Y` is a regular question, `N` a bonus question), `data/festival_aliases.csv`, `data/festival_coords.json`, `data/festival_images.json` | `python tools/build_festivals.py` | `games/festivals/festivals.json` |

The build scripts list every problem they find before stopping and write nothing on failure. They check, among other things, that each answer can be typed in Discord exactly as written (`scores.parse_guesses` returns it unchanged), that a short name shared by two items is dropped from both, and that each coordinate lies inside the county in the list. `python tools/validate_review_lists.py` checks the two review CSVs on their own.

Notes for editing:

- Save CSV files as UTF-8 (in Excel: "CSV UTF-8"). Aliases are separated by `|`.
- Every coordinate entry carries a `source` field. Add one when you add or fix a coordinate.
- In the live house list, a brand with two or more branches must be answered with brand plus branch (`LegacyTera`, `Legacy台中`); the bare brand name is not accepted.

## Festival wristband images

`data/festival_images.json` maps a festival id to an image record (`kind` is `kv` for a key visual or `wristband` for a wristband photo, plus `edition_year`, `image_url`, `source_page` and an optional CSS `pos`). The image itself goes in `games/festivals/img/<id>.webp`, long side at most 720 px. The build fails if a record has no file or a file has no record.

The repository ships an empty `festival_images.json` and no images, because the key visuals are copyrighted by the festival organizers. `data/festival_image_sources.json` keeps the records I used (image URL and source page for each festival). To use them for a private game night, download the images yourself, convert them to WebP, copy the records you need into `festival_images.json`, and rebuild.

## Sources and licenses

- University directory: Ministry of Education, Department of Statistics, 114 school year (2025) higher education directory (`stats.moe.gov.tw/files/school/114/u1_new.ods`), under the Open Government Data License, version 1.0. Copy in `data/raw/moe_u1_114.csv`.
- University coordinates: mostly Wikidata (CC0), query result in `data/raw/wikidata_higher_ed_tw.json`. Nine schools use OpenStreetMap locations instead, recorded with their source in `data/coord_overrides.json`.
- Live house and festival lists: compiled from public web pages (venue sites, ticketing sites, news). The source URLs for each row are in the `sources` column of `data/review/*.csv`.
- Live house and festival coordinates: OpenStreetMap (looked up with Nominatim) and Wikidata. Each entry records its source.
- OpenStreetMap data is © OpenStreetMap contributors and available under the Open Database License (ODbL): https://www.openstreetmap.org/copyright
- County boundaries: [taiwan-atlas](https://github.com/dkaoster/taiwan-atlas) by Daniel Kao, MIT license, derived from National Land Surveying and Mapping Center data. The license file is copied into each game folder as `LICENSE-taiwan-atlas.txt`.
