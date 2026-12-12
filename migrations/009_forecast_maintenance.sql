USE bid;

CREATE TABLE IF NOT EXISTS bid_forecast_retraining (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  source ENUM('g2b','eat') NOT NULL,
  target ENUM('participants','award_amount') NOT NULL,
  status ENUM('running','not_needed','insufficient','kept','promoted','failed') NOT NULL,
  result_json JSON NULL,
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  KEY ix_bid_forecast_retraining_source (source,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS bid_notice_market_region (
  notice_id BIGINT UNSIGNED PRIMARY KEY,
  areas_json JSON NOT NULL,
  registered_at DATETIME NULL,
  FOREIGN KEY (notice_id) REFERENCES bid_notice(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
