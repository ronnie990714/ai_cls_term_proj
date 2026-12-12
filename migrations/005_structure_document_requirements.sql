USE bid;
ALTER TABLE bid_document_requirement ADD COLUMN IF NOT EXISTS structured_json JSON NULL;
