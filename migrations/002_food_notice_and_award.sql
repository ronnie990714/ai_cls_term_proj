USE bid;

CREATE TABLE IF NOT EXISTS bid_food_notice (
  notice_id BIGINT UNSIGNED PRIMARY KEY,
  classification ENUM('food_code', 'food_title', 'eat') NOT NULL,
  FOREIGN KEY (notice_id) REFERENCES bid_notice(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bid_award (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  notice_id BIGINT UNSIGNED NOT NULL,
  ingest_run_id BIGINT UNSIGNED NOT NULL,
  result_key BINARY(32) NOT NULL,
  lot_no VARCHAR(32) NULL,
  rebid_no VARCHAR(32) NULL,
  opened_at DATETIME NULL,
  awarded_on DATE NULL,
  award_amount DECIMAL(20,2) UNSIGNED NULL,
  estimated_opening_price DECIMAL(20,2) UNSIGNED NULL,
  award_rate_pct DECIMAL(10,5) NULL,
  participant_count INT UNSIGNED NULL,
  result_status VARCHAR(100) NULL,
  payload LONGTEXT NOT NULL,
  UNIQUE KEY uq_bid_award_result (notice_id, result_key),
  FOREIGN KEY (notice_id) REFERENCES bid_food_notice(notice_id),
  FOREIGN KEY (ingest_run_id) REFERENCES bid_ingest_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
