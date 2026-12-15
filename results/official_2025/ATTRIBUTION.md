# Source of official_monthly_mwh.csv

Source: Red Eléctrica (REE), e·sios, indicators 2200 ("Energía Renovable No Integrable
por restricciones técnicas en tiempo real RTT SNP"), 2201 ("... Balance SNP") and 2202
("... Total SNP"), geo Gran Canaria (8795), monthly, retrieved 2026-12-15 through the
e·sios API (https://api.esios.ree.es). Values as published, read as MWh.

Hourly demand and thermal output in `calibrated_hourly.csv.gz` are averages of e·sios
real-time indicators 1740 and 1743 to 1749 for the same geo, retrieved the same day.

Reused for academic, informational and non-commercial purposes under REE's legal notice
(https://www.ree.es/en/legal-notice-privacy-policy, section 5.1), with REE named as the
source and the retrieval date stated. The MIT licence of this repository covers the
code, not these data.
