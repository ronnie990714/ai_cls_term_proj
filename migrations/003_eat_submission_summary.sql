USE bid;
CREATE TABLE IF NOT EXISTS bid_eat_submission_summary (
  notice_id BIGINT UNSIGNED PRIMARY KEY,
  ingest_run_id BIGINT UNSIGNED NOT NULL,
  submission_count INT UNSIGNED NOT NULL,
  first_rank_count INT UNSIGNED NOT NULL,
  first_rank_amount DECIMAL(20,2) UNSIGNED NULL,
  first_rank_rate_pct DECIMAL(10,5) NULL,
  first_rank_status VARCHAR(100) NULL,
  first_rank_remark VARCHAR(500) NULL,
  FOREIGN KEY (notice_id) REFERENCES bid_food_notice(notice_id),
  FOREIGN KEY (ingest_run_id) REFERENCES bid_ingest_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
