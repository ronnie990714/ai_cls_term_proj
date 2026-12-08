USE bid;
CREATE TABLE IF NOT EXISTS bid_document_extract (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  notice_id BIGINT UNSIGNED NOT NULL,
  notice_raw_id BIGINT UNSIGNED NOT NULL,
  content_hash BINARY(32) NOT NULL,
  parser_version SMALLINT UNSIGNED NOT NULL,
  source_kind ENUM('official','upload') NOT NULL,
  skipped_json LONGTEXT NOT NULL,
  truncated BOOLEAN NOT NULL,
  extracted_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  UNIQUE KEY uq_bid_document_payload (notice_id, notice_raw_id, parser_version, content_hash),
  KEY ix_bid_document_version (notice_id, notice_raw_id, parser_version, id),
  FOREIGN KEY (notice_id) REFERENCES bid_notice(id),
  FOREIGN KEY (notice_raw_id) REFERENCES bid_notice_raw(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS bid_document_block (
  extract_id BIGINT UNSIGNED NOT NULL,
  block_no INT UNSIGNED NOT NULL,
  filename VARCHAR(500) NOT NULL,
  location VARCHAR(100) NOT NULL,
  source_url TEXT NULL,
  source_text LONGTEXT NOT NULL,
  PRIMARY KEY (extract_id, block_no),
  FOREIGN KEY (extract_id) REFERENCES bid_document_extract(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS bid_document_requirement (
  extract_id BIGINT UNSIGNED NOT NULL,
  sequence_no INT UNSIGNED NOT NULL,
  block_no INT UNSIGNED NOT NULL,
  kind ENUM('eligibility','documents') NOT NULL,
  clause_label VARCHAR(100) NOT NULL,
  quotation TEXT NOT NULL,
  PRIMARY KEY (extract_id, sequence_no),
  FOREIGN KEY (extract_id, block_no) REFERENCES bid_document_block(extract_id, block_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
