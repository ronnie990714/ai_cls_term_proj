# 공공입찰 검토 MVP

나라장터 식품 공고와 공공급식통합플랫폼(eaT) 공고를 검토하는 FastAPI·MariaDB 앱입니다.

## Docker Compose로 실행

Docker Engine 또는 Docker Desktop이 실행 중이고, Linux 컨테이너와 Docker Compose를 사용할 수 있어야 합니다. 프로젝트 루트에서 다음 명령을 실행합니다.

```sh
docker compose version
docker compose up -d --build --wait
docker compose ps --all
```

브라우저에서 [공공입찰 검토](http://127.0.0.1:8010/)를 엽니다. [상태 확인](http://127.0.0.1:8010/health)에서 `{"status":"ok"}`가 표시되면 앱과 DB가 준비된 상태입니다. 새 DB는 공고가 비어 있으므로 아래 수집 명령으로 데이터를 넣습니다. 앱 실행과 기본 테스트에는 API 키가 필요하지 않습니다.

### 테스트와 종료

```sh
docker compose --profile test run --rm test
docker compose logs --tail 100 db migrate app
docker compose down
```

테스트는 회귀 테스트와 실제 컨테이너의 화면·API 응답을 확인합니다. `docker compose down` 이후에도 MariaDB 볼륨의 데이터는 유지됩니다.

`BID_WEB_PORT`로 호스트 포트를 바꿀 수 있습니다.
MariaDB 기동 확인 후 마이그레이션 001~009을 적용하고 앱을 시작합니다. MariaDB는 외부 포트를 열지 않으며, Compose 프로젝트의 `bid_data` 볼륨에 저장됩니다. 기존 로컬 `sqldb`의 데이터는 새 볼륨에 자동 복제되지 않습니다. 기본 비밀번호는 로컬 개발 전용이며, 새 볼륨을 처음 시작하기 전에 `BID_COMPOSE_ROOT_PASSWORD`, `BID_COMPOSE_APP_PASSWORD`, `BID_COMPOSE_COLLECTOR_PASSWORD`를 설정할 수 있습니다.

## 데이터 수집과 문서 근거 저장

`.env` 또는 셸 환경의 `DATA_API_KEY`로 공고와 낙찰 데이터를 수집합니다. 다음은 예시 기간입니다.

```sh
docker compose --profile tools run --rm collector python -m scripts.import_bid_range 2025-11-01 2025-11-07 --award-end 2025-11-28
docker compose --profile tools run --rm collector python -m scripts.import_eat_submission_summary 2025-11-01 2025-11-07
docker compose --profile tools run --rm collector python -m scripts.extract_notice_evidence --limit 25
```

나라장터는 공식 입찰공고 API 응답의 첨부 URL(예: `ntceSpecDocUrl1`, `stdNtceDocUrl`)에서 파일을 읽습니다. 개별 재시도는 `--notice-id`로 대상 내부 ID를 지정할 수 있습니다. 학교급식은 선택 공고번호가 원문에 있는 PDF, HWP5, HWPX, DOCX 또는 TXT를 상세 화면에서 등록합니다. 스캔 전용 PDF는 텍스트가 있는 사본이 필요합니다.

수집 단계에서 원문 구역, 참가자격, 필수 제출서류 후보를 MariaDB에 저장합니다. 검토 화면과 보고서는 해당 공고의 최신 API 원본과 연결된 근거를 읽습니다. 같은 원본과 파서 버전, 문서 내용에 대한 재수집은 동일한 저장 건을 반환합니다. Gemini 키는 이 흐름에 필요하지 않습니다. 추출 근거에는 파일명, 쪽 또는 본문 구역, 인용문이 포함됩니다. 링크가 확인된 원문 파일은 문서별로 중복을 제거해 `bid_document_extract.files_json`에 파일명과 URL을 함께 저장합니다. 기존 문서의 링크는 마이그레이션 006에서 채웁니다. 복합 조건과 채택할 최종 서류는 담당자가 확인합니다.

업체 정보에 현재 투찰할 사업장의 소재지와 본점·지점 여부, 등록 업종명·코드, HACCP 적용 품목·인증 주체·유효기간, 창고와 배송차량 보유·임차 상태를 입력합니다. 이 정보는 브라우저에 저장됩니다. 상세 화면에는 참가자격 결과와 미충족·확인 필요 항목의 원문 근거가 먼저 표시됩니다. 준비할 제출서류와 제출 시점은 별도로 확인할 수 있습니다. 구조화된 HACCP 조건은 입찰 마감일을 기준으로 인증 유효기간을 대조합니다.

기존에 추출한 문서도 구조화된 항목으로 조회하려면 마이그레이션 이후 한 번 백필합니다.

```sh
docker compose exec app python -m scripts.structure_notice_evidence --refresh
```

## 기존 로컬 MariaDB로 실행

기존 `sqldb`에 마이그레이션 001~009을 적용합니다. 프로젝트 루트의 `.env.mvp` 또는 환경 변수에서 `BID_DB_HOST`, `BID_DB_PORT`, `BID_DB_NAME`, `BID_DB_USER`, `BID_DB_PASSWORD`를 설정합니다. 앱 계정에는 `bid` 조회와 `bid_document_extract`, `bid_document_block`, `bid_document_requirement`의 INSERT·UPDATE 권한이 필요합니다.

```powershell
py -3.11 -m venv myvenv
.\myvenv\Scripts\python.exe -m pip install -r requirements.txt
.\myvenv\Scripts\python.exe -B -m uvicorn mvp.app:app --host 127.0.0.1 --port 8000
```

## 업체별 투찰 이력 적재

마이그레이션 007을 적용한 후, 이미 수집된 식품 공고의 낙찰 결과를 기준으로 양쪽 API에서 업체별 개찰 상세를 채웁니다.

```sh
docker compose --profile tools run --rm collector python -m scripts.import_bid_submissions --resume
```

`--source g2b` 또는 `--source eat`로 출처를 선택하고, `--start`·`--end`로 공고일, `--notice-id`로 내부 공고 ID를 제한할 수 있습니다. `--resume`은 최종 낙찰 결과가 연결된 회차를 건너뜁니다. 플래그를 빼면 해당 회차의 전체 응답을 다시 검증하고 같은 회차의 스냅샷을 교체합니다. 응답이 비거나 수집이 실패하면 이미 저장한 상세를 유지합니다. API 재조회 없이 저장된 투찰 행과 최신 낙찰 결과만 다시 대조하려면 `--relink`를 사용합니다.

- `bid_opening_round`는 공고 ID와 입찰분류·재입찰 번호로 회차를 구분합니다. 공고번호와 공고차수는 연결된 `bid_notice`에서 조회합니다. eaT는 전체 공고번호를 보존하고 상세 응답에 별도 회차가 없으면 분류·재입찰 값을 비워 둡니다.
- `bid_submission`에는 업체명과 사업자번호의 SHA-256 대조 키, 투찰가·투찰률·시각·순위·상태를 저장합니다. `winner_award_id`는 최종 낙찰로 확인된 투찰 행에서 `bid_award`를 참조합니다. 나라장터는 회차와 업체 식별자·양수 금액을 대조합니다. eaT는 공식 투찰 응답의 유일한 `낙찰` 행과 공고의 단일 낙찰 결과를 연결해 금액을 조회합니다.
- `bid_opening_round.award_link_status`로 결과 연결(`linked`), 상세 응답 없음(`no_data`), 낙찰 원본 없음(`no_award`), 대조 보류(`unresolved`)를 구분합니다. 1순위와 최종 낙찰 상태는 각각 기록합니다.

공고 번호·차수·분류·재입찰 번호를 포함해 투찰 상세와 연결된 최종 낙찰가를 조회할 수 있습니다.

```sql
SELECT n.source, n.source_notice_no, n.source_notice_order,
       r.lot_no, r.rebid_no, s.bidder_name, s.bid_amount, s.opening_rank,
       s.winner_award_id,
       CASE WHEN a.id IS NOT NULL THEN COALESCE(a.award_amount, s.bid_amount) END AS final_award_amount
FROM bid_notice n
JOIN bid_opening_round r ON r.notice_id = n.id
JOIN bid_submission s ON s.opening_round_id = r.id
LEFT JOIN bid_award a ON a.id = s.winner_award_id
WHERE n.source = 'g2b' AND n.source_notice_no = 'R25BK01115717'
ORDER BY n.source_notice_order, r.lot_no, r.rebid_no, s.opening_rank;
```

## 가격 및 경쟁도

- 마감된 공고는 당시 마감 시각을, 진행 중인 공고는 조회 시각을 기준으로 합니다. 현재 공고 자체의 낙찰 결과는 비교에서 제외합니다.
- 나라장터의 총액은 공고에 명시된 경우에 사용합니다. 단가는 명시 문구 또는 품목 수량과 금액의 대조로 판별하고, 투찰 단위가 같은 공고끼리 비교합니다. 낙찰가격이 기준액의 50~135% 밖인 나라장터 결과는 비교에서 제외합니다.
- 학교급식은 기초가격과 투찰 상태가 낙찰인 1순위 금액을 비교합니다. 결과 기준 시점은 나라장터 결과 등록 시각과 학교급식 최종 낙찰일 다음날입니다.
- 대상 기준액의 0.5~2배인 과거 공고 3건 이상에서 가격 기준선을 계산합니다. 표본이 부족하면 범위를 보류합니다. 경쟁도는 참가·투찰 수 중앙값으로 표시합니다.

## ML 예측과 시간순 검증

```sh
docker compose --profile tools run --rm collector python -m scripts.train_bid_forecasts --save
```

적재된 업체별 투찰 이력으로 예상 참여업체 수와 낙찰가의 규제 회귀 모델을 학습합니다. 학습에는 API 키가 필요하지 않습니다. 날짜순으로 분리한 실제 공고에서 현재 통계 방식과 같은 공고의 오차를 비교합니다. 결과와 적용 범위는 [시간순 검증 결과](docs/forecast-validation.md)에서 확인할 수 있습니다.

## 모델 재학습과 지역 경쟁강도

공고 상세의 **모델 성능 및 재학습**에서 참여업체 수 또는 낙찰가의 검증·재학습을 요청합니다. API는 `POST /api/forecast/retraining/{source}/{target}`이며 최근 결과는 `GET /api/forecast/retraining/{source}`에서 확인합니다. 같은 시험 공고 중앙값 기준선과 ML의 MAE를 비교합니다. 같은 비교군에서 20건 이상이고 차이가 기준선 MAE의 20% 이상이며 참여업체 수는 5곳, 낙찰가는 1원 이상 차이 날 때 재학습합니다. 금액 MAE는 총액과 단가 단위별로 비교합니다. 후보 모델은 같은 시험 표본에서 악화된 비교군이 없고 재학습을 유발한 비교군의 MAE가 하나 이상 개선된 경우 적용합니다.

지역 경쟁강도는 **예상 참여업체 수 ÷ 최근 365일 내 같은 플랫폼·같은 허용 지역 공고에 투찰한 고유 업체 수**입니다. 동일 업체는 여러 공고에 투찰했어도 분모에 한 번만 포함합니다. 예측 시점 전에 결과가 공개된 과거 공고 3건 이상을 사용합니다. MAE가 개선된 검증 표본 20건 이상의 참여업체 수 ML 모델을 사용할 수 있으면 그 값을 쓰고, 그 외에는 같은 지역의 과거 참여업체 수 중앙값을 적용합니다. 비교 등급은 10% 미만 낮음, 10% 이상 25% 미만 보통, 25% 이상 높음입니다. 과거 공고에서 관측한 업체 풀을 기준으로 한 비교 지표이며 전체 적격 업체 수는 포함하지 않습니다.

eaT는 입찰공고 원본의 지역 조건을 사용합니다. 나라장터는 공식 참가가능지역 상세를 별도로 수집합니다.

```sh
docker compose --profile tools run --rm collector python -m scripts.import_g2b_market_regions
```
