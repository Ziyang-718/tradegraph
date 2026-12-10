// Transshipment hubs: transit-country exports of dual-use goods to Russia/Belarus,
// 2021 (pre-invasion) vs 2023, by HS4 heading. UN Comtrade, USD.
MATCH (t:Country {role: 'transit'})-[x:EXPORTS]->(s:Country {role: 'sanctioned'})
WHERE x.currency = 'USD' AND x.year IN [2021, 2023]
WITH t, x.hs4 AS hs4,
     sum(CASE WHEN x.year = 2021 THEN x.value ELSE 0 END) AS v2021,
     sum(CASE WHEN x.year = 2023 THEN x.value ELSE 0 END) AS v2023
WHERE v2023 > 1000000
MATCH (p:Product {hs4: hs4})
RETURN t.name AS transit, hs4, p.description AS product,
       round(v2021) AS usd_2021, round(v2023) AS usd_2023,
       round(v2023 / CASE WHEN v2021 < 100000 THEN 100000 ELSE v2021 END, 1) AS growth_x
ORDER BY growth_x DESC LIMIT 20
