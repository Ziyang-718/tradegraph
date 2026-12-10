// Longest ownership chains between sanctioned parties (2-4 hops).
MATCH p = (a:Entity)-[:OWNS*2..4]->(b:Entity)
WHERE a.sanctioned AND b.sanctioned
RETURN [n IN nodes(p) | n.name] AS chain, length(p) AS hops
ORDER BY hops DESC LIMIT 15
