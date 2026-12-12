USE bid;

CREATE TABLE IF NOT EXISTS bid_opening_round (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  notice_id BIGINT UNSIGNED NOT NULL,
  lot_no VARCHAR(32) NOT NULL DEFAULT '',
  rebid_no VARCHAR(32) NOT NULL DEFAULT '',
  ingest_run_id BIGINT UNSIGNED NOT NULL,
  fetched_at DATETIME(6) NOT NULL,
  reported_count INT UNSIGNED NOT NULL,
  award_link_status ENUM('linked','no_data','no_award','unresolved') NOT NULL,
  UNIQUE KEY uq_bid_opening_round (notice_id, lot_no, rebid_no),
  FOREIGN KEY (notice_id) REFERENCES bid_food_notice (notice_id),
  FOREIGN KEY (ingest_run_id) REFERENCES bid_ingest_run (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS bid_submission (
  opening_round_id BIGINT UNSIGNED NOT NULL,
  row_key BINARY(32) NOT NULL,
  bidder_key BINARY(32) NULL,
  bidder_name VARCHAR(255) NULL,
  submitted_at DATETIME NULL,
  bid_amount DECIMAL(20,2) UNSIGNED NULL,
  bid_rate_pct DECIMAL(12,6) NULL,
  opening_rank INT UNSIGNED NULL,
  source_status VARCHAR(100) NULL,
  source_remark VARCHAR(1000) NULL,
  winner_award_id BIGINT UNSIGNED NULL,
  PRIMARY KEY (opening_round_id, row_key),
  UNIQUE KEY uq_bid_submission_winner_award (winner_award_id),
  KEY ix_bid_submission_bidder (bidder_key),
  FOREIGN KEY (opening_round_id) REFERENCES bid_opening_round (id),
  FOREIGN KEY (winner_award_id) REFERENCES bid_award (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
