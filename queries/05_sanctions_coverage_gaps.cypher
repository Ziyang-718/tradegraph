// Coverage gaps between authorities: parties sanctioned by the US (OFAC) but not by
// the EU, among parties that have a known control link. Useful for EU exporters
// whose US-nexus counterparties may still be off their own list.
MATCH (e:Entity)-[:SANCTIONED_UNDER]->(:Program)-[:ISSUED_BY]->(:Country {iso2: 'US'})
WHERE EXISTS { (e)-[:OWNS|DIRECTS|LINKED_TO]-() }
  AND NOT EXISTS { (e)-[:SANCTIONED_UNDER]->(:Program)-[:ISSUED_BY]->(:Country {iso2: 'EU'}) }
RETURN e.name AS party, e.schema AS type, e.countries AS countries, e.url AS evidence
LIMIT 20
