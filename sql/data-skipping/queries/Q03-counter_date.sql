SELECT count() AS matched_rows, sum(ResolutionWidth) AS width_sum
FROM {database:Identifier}.{table:Identifier}
WHERE CounterID = 3922 AND EventDate >= '2013-07-23' AND EventDate < '2013-07-24';
