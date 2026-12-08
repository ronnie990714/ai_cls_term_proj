CREATE DATABASE IF NOT EXISTS bid
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE bid;

CREATE TABLE IF NOT EXISTS bid_ingest_run (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source ENUM('g2b', 'eat') NOT NULL,
  operation VARCHAR(100) NOT NULL,
  window_start DATETIME NOT NULL,
  window_end DATETIME NOT NULL,
  status ENUM('running', 'succeeded', 'failed') NOT NULL DEFAULT 'running',
  last_committed_page INT UNSIGNED NOT NULL DEFAULT 0,
  rows_read BIGINT UNSIGNED NOT NULL DEFAULT 0,
  rows_written BIGINT UNSIGNED NOT NULL DEFAULT 0,
  error_summary VARCHAR(1000) NULL,
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  PRIMARY KEY (id),
  KEY ix_bid_ingest_run_lookup (source, operation, window_start, window_end),
  CONSTRAINT ck_bid_ingest_run_window CHECK (window_start <= window_end)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bid_notice (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source ENUM('g2b', 'eat') NOT NULL,
  source_notice_no VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
  source_notice_order VARCHAR(16) COLLATE utf8mb4_bin NOT NULL DEFAULT '',
  title VARCHAR(500) NOT NULL,
  announcing_org_code VARCHAR(50) NULL,
  announcing_org_name VARCHAR(255) NULL,
  demand_org_name VARCHAR(255) NULL,
  source_status VARCHAR(100) NULL,
  published_at DATETIME NULL,
  bid_starts_at DATETIME NULL,
  bid_closes_at DATETIME NULL,
  opens_at DATETIME NULL,
  budget_amount DECIMAL(20,2) UNSIGNED NULL,
  base_price DECIMAL(20,2) UNSIGNED NULL,
  estimated_price DECIMAL(20,2) UNSIGNED NULL,
  notice_url TEXT NULL,
  first_seen_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  last_seen_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_bid_notice_source (source, source_notice_no, source_notice_order),
  KEY ix_bid_notice_published (source, published_at),
  KEY ix_bid_notice_closes (bid_closes_at),
  CONSTRAINT ck_bid_notice_number CHECK (source_notice_no <> ''),
  CONSTRAINT ck_bid_notice_g2b_order CHECK (source <> 'g2b' OR source_notice_order <> '')
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bid_notice_raw (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  notice_id BIGINT UNSIGNED NOT NULL,
  ingest_run_id BIGINT UNSIGNED NOT NULL,
  payload_format ENUM('json', 'xml') NOT NULL,
  payload_sha256 BINARY(32) NOT NULL,
  payload LONGTEXT NOT NULL,
  fetched_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_bid_notice_raw_payload (notice_id, payload_sha256),
  KEY ix_bid_notice_raw_run (ingest_run_id),
  CONSTRAINT fk_bid_notice_raw_notice FOREIGN KEY (notice_id) REFERENCES bid_notice (id),
  CONSTRAINT fk_bid_notice_raw_run FOREIGN KEY (ingest_run_id) REFERENCES bid_ingest_run (id)
) ENGINE=InnoDB;
