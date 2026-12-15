# Sample data: sources, licences and retrieval dates

This directory holds one week (local days 2024-06-01 to 2024-06-07) of raw responses, in
the same layout as the download cache, so that `uv run gcstorage smoke` runs offline. The
code in this repository is MIT-licensed; these data files are not, and keep the terms of
their sources.

## visiona/GCANARIA5M/*.txt

Source: Red Eléctrica (REE), demanda.ree.es Canary real-time demand and generation,
Gran Canaria system (GCANARIA5M), retrieved 2026-12-15.

Endpoint: `https://demanda.ree.es/WSvisionaMovilesCanariasRest/resources/demandaGeneracionCanarias?curva=GCANARIA5M&fecha=YYYY-MM-DD`.
REE's legal notice (https://www.ree.es/en/legal-notice-privacy-policy, section 5.1)
allows use for academic content, not for commercial purposes, provided REE is named
clearly as the source, the meaning is not altered, and the date is stated. The bodies are
stored byte for byte as served.

## era5/*/*.json

Weather data by Open-Meteo.com (https://open-meteo.com/, CC BY 4.0), retrieved
2026-12-15 from the historical archive API with `models=era5`. Contains modified
Copernicus Climate Change Service information 2024. ERA5: Hersbach, H. et al. (2020),
Quarterly Journal of the Royal Meteorological Society 146(730), doi:10.1002/qj.3803.

## Integrity

`SHA256SUMS` lists every data file; check with `sha256sum -c SHA256SUMS` from this
directory. Each file also has a `.sha256` sidecar that the cache reader verifies.
