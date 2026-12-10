// Parties that are NOT on any list themselves but are owned or controlled by a
// sanctioned party: exactly the ones a plain list lookup misses.
MATCH (owner:Entity {sanctioned: true})-[r:OWNS|DIRECTS]->(sub:Entity)
WHERE NOT sub.sanctioned AND sub.schema IN ['Company', 'Organization', 'LegalEntity']
RETURN owner.name AS sanctioned_owner, type(r) AS link, sub.name AS unlisted_party,
       sub.url AS evidence
ORDER BY sanctioned_owner LIMIT 25
