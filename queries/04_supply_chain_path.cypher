// The full route of one product: who supplies the transit hub, and where the hub
// sends it on. Parameter-free example for HS 8542 (integrated circuits) via Armenia.
MATCH (src:Country)-[a:EXPORTS {hs4: '8542', year: 2023}]->(t:Country {iso2: 'AM'})
      -[b:EXPORTS {hs4: '8542', year: 2023}]->(dst:Country {role: 'sanctioned'})
WHERE a.currency = b.currency
RETURN src.name AS source, a.source AS dataset, round(a.value) AS into_hub,
       t.name AS hub, round(b.value) AS out_to_sanctioned, dst.name AS destination
ORDER BY into_hub DESC
