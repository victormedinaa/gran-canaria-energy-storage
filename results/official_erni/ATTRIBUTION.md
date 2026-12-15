# Source of monthly_mwh.csv

Source: Red Eléctrica (REE), e·sios, indicators 2200 ("Energía Renovable No Integrable
por restricciones técnicas en tiempo real RTT SNP"), 2201 ("... Balance SNP") and 2202
("... Total SNP"), geo Gran Canaria (8795), monthly, January 2025 to October 2026,
retrieved 2026-12-15 through the e·sios API (https://api.esios.ree.es). Values as
published, read as MWh. Months are Europe/Madrid calendar months as e·sios labels them.

`monthly_mwh.csv` and `annual_mwh.csv` (yearly sums and the share booked as balance)
are written from the local cache by `uv run gcstorage official-series`.

Reused for academic, informational and non-commercial purposes under REE's legal notice
(https://www.ree.es/en/legal-notice-privacy-policy, section 5.1), with REE named as the
source and the retrieval date stated. The MIT licence of this repository covers the
code, not these data.
