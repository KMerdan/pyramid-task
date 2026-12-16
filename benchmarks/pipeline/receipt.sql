SELECT j.id, (SELECT r.payload FROM receipts AS r WHERE r.job = j.id ORDER BY r.stamp DESC, r.seq DESC LIMIT 1) AS payload FROM jobs AS j ORDER BY j.id
