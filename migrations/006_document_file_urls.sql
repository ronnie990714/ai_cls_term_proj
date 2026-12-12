USE bid;
ALTER TABLE bid_document_extract
  ADD COLUMN IF NOT EXISTS files_json JSON NULL;

UPDATE bid_document_extract AS extract
JOIN (
  SELECT extract_id, JSON_ARRAYAGG(
    JSON_OBJECT('filename', filename, 'url', source_url) ORDER BY first_block
  ) AS files_json
  FROM (
    SELECT extract_id, filename, source_url, MIN(block_no) AS first_block
    FROM bid_document_block
    WHERE source_url IS NOT NULL AND source_url <> ''
    GROUP BY extract_id, BINARY filename, BINARY source_url, filename, source_url
  ) AS files
  GROUP BY extract_id
) AS saved ON saved.extract_id = extract.id
SET extract.files_json = saved.files_json
WHERE extract.files_json IS NULL;
