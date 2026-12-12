USE bid;

CREATE TABLE IF NOT EXISTS bid_forecast_model (
  source ENUM('g2b','eat') NOT NULL,
  target ENUM('participants','award_amount') NOT NULL,
  feature_version INT UNSIGNED NOT NULL,
  validation_end DATETIME NOT NULL,
  model_json JSON NOT NULL,
  holdout_json JSON NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (source,target)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
