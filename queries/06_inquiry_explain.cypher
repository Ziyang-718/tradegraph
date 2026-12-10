// Everything the risk engine looks at for one inquiry, as a single graph pattern.
// Run with: python -m tradegraph query queries/06_inquiry_explain.cypher --params '{"id":"INQ-003"}'
MATCH (i:Inquiry {id: $id})-[:FROM_BUYER]->(b:Entity), (i)-[:FOR_PRODUCT]->(p:Product),
      (i)-[:SHIP_TO]->(c:Country)
OPTIONAL MATCH path = ANY SHORTEST (b)-[:OWNS|DIRECTS|LINKED_TO|REPRESENTS|FAMILY_OF]-{1,3}
               (s:Entity WHERE s.sanctioned AND s.id <> b.id)
RETURN i.id AS inquiry, b.name AS buyer, p.hs4 AS hs4, c.name AS ship_to,
       [n IN nodes(path) | n.name] AS control_path, length(path) AS hops, s.url AS evidence
ORDER BY hops LIMIT 3
