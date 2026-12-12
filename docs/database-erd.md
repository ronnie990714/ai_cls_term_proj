# 공공입찰 DB ERD

실행 중인 MariaDB의 `bid` 스키마를 기준으로 정리했습니다. 그림의 테이블에는 업무에 필요한 주요 컬럼을 표시했습니다.

```mermaid
erDiagram
    bid_ingest_run ||..o{ bid_notice_raw : "수집 실행"
    bid_ingest_run ||..o{ bid_award : "수집 실행"
    bid_ingest_run ||..o{ bid_eat_submission_summary : "수집 실행"
    bid_notice ||..o{ bid_notice_raw : "API 원본 이력"
    bid_notice ||--o| bid_food_notice : "식품 공고 분류"
    bid_food_notice ||..o{ bid_award : "낙찰 결과"
    bid_food_notice ||..o{ bid_opening_round : "공고별 개찰 회차"
    bid_ingest_run ||..o{ bid_opening_round : "개찰 상세 수집"
    bid_opening_round ||--o{ bid_submission : "업체별 투찰"
    bid_award |o..o| bid_submission : "확정된 낙찰 투찰 행"
    bid_food_notice ||--o| bid_eat_submission_summary : "eaT 투찰 요약"
    bid_notice ||..o{ bid_document_extract : "공고문 추출 이력"
    bid_notice_raw ||..o{ bid_document_extract : "참조한 API 원본"
    bid_document_extract ||--o{ bid_document_block : "파일·쪽·구역"
    bid_document_block ||--o{ bid_document_requirement : "인용 근거"

    bid_ingest_run {
        bigint id PK
        enum source "g2b 또는 eat"
        varchar operation
        datetime window_start
        datetime window_end
        enum status
        bigint rows_written
    }
    bid_notice {
        bigint id PK
        enum source "g2b 또는 eat"
        varchar source_notice_no
        varchar source_notice_order
        varchar title
        datetime bid_closes_at
        decimal base_price
        decimal estimated_price
        text notice_url "공고 페이지"
    }
    bid_notice_raw {
        bigint id PK
        bigint notice_id FK
        bigint ingest_run_id FK
        enum payload_format "JSON 또는 XML"
        binary payload_sha256
        longtext payload
        datetime fetched_at
    }
    bid_food_notice {
        bigint notice_id PK, FK
        enum classification
    }
    bid_award {
        bigint id PK
        bigint notice_id FK
        bigint ingest_run_id FK
        binary result_key
        decimal award_amount
        int participant_count
        varchar result_status
    }
    bid_eat_submission_summary {
        bigint notice_id PK, FK
        bigint ingest_run_id FK
        int submission_count
        int first_rank_count
        decimal first_rank_amount
        varchar first_rank_status
    }
    bid_document_extract {
        bigint id PK
        bigint notice_id FK
        bigint notice_raw_id FK
        smallint parser_version
        json files_json "파일명과 URL 목록"
        datetime extracted_at
    }
    bid_document_block {
        bigint extract_id PK, FK
        int block_no PK
        varchar filename
        varchar location
        text source_url "파일 URL"
        longtext source_text
    }
    bid_document_requirement {
        bigint extract_id PK, FK
        int sequence_no PK
        int block_no FK
        enum kind "참가자격 또는 제출서류"
        varchar clause_label
        text quotation
        json structured_json
    }
    bid_opening_round {
        bigint id PK
        bigint notice_id FK
        bigint ingest_run_id FK
        varchar lot_no
        varchar rebid_no
        datetime fetched_at
        int reported_count
        enum award_link_status
    }
    bid_submission {
        bigint opening_round_id PK, FK
        binary row_key PK
        binary bidder_key
        varchar bidder_name
        decimal bid_amount
        decimal bid_rate_pct
        int opening_rank
        varchar source_status
        bigint winner_award_id FK, UK
    }
```

- 공고 식별자는 `(source, source_notice_no, source_notice_order)`입니다. 같은 공고의 API 원본은 `(notice_id, payload_sha256)`로 중복을 방지합니다.
- 낙찰 결과의 고유 키는 `(notice_id, result_key)`입니다. 문서 추출 이력의 고유 키는 `(notice_id, notice_raw_id, parser_version, content_hash)`입니다.
- 조항의 복합 외래 키 `(extract_id, block_no)`는 원문 구역을 가리킵니다. 공고 페이지 URL은 `bid_notice.notice_url`, 첨부파일 목록은 `bid_document_extract.files_json`, 개별 인용의 파일 URL은 `bid_document_block.source_url`에 저장합니다.
- 업체 프로필은 브라우저에 저장합니다. 자격 판정과 투찰가 참고 범위는 조회 시 계산합니다.

- 개찰 회차의 고유 키는 `(notice_id, lot_no, rebid_no)`입니다. 투찰 행의 `winner_award_id`는 최종 낙찰로 확인된 경우에만 연결합니다.
