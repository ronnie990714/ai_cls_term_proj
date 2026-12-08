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
MariaDB 기동 확인 후 마이그레이션 001~004를 적용하고 앱을 시작합니다. MariaDB는 외부 포트를 열지 않으며, Compose 프로젝트의 `bid_data` 볼륨에 저장됩니다. 기존 로컬 `sqldb`의 데이터는 새 볼륨에 자동 복제되지 않습니다. 기본 비밀번호는 로컬 개발 전용이며, 새 볼륨을 처음 시작하기 전에 `BID_COMPOSE_ROOT_PASSWORD`, `BID_COMPOSE_APP_PASSWORD`, `BID_COMPOSE_COLLECTOR_PASSWORD`를 설정할 수 있습니다.

## 데이터 수집과 문서 근거 저장

`.env` 또는 셸 환경의 `DATA_API_KEY`로 공고와 낙찰 데이터를 수집합니다. 다음은 예시 기간입니다.

```sh
docker compose --profile tools run --rm collector python -m scripts.import_bid_range 2025-11-01 2025-11-07 --award-end 2025-11-28
docker compose --profile tools run --rm collector python -m scripts.import_eat_submission_summary 2025-11-01 2025-11-07
docker compose --profile tools run --rm collector python -m scripts.extract_notice_evidence --limit 25
```

나라장터는 공식 첨부파일을 등록 작업에서 읽습니다. 개별 재시도는 `--notice-id`로 대상 내부 ID를 지정할 수 있습니다. 학교급식은 선택 공고번호가 원문에 있는 PDF, HWP5, HWPX, DOCX 또는 TXT를 상세 화면에서 등록합니다. 스캔 전용 PDF는 텍스트가 있는 사본이 필요합니다.

수집 단계에서 원문 구역, 참가자격, 필수 제출서류 후보를 MariaDB에 저장합니다. 검토 화면과 보고서는 해당 공고의 최신 API 원본과 연결된 근거를 읽습니다. 같은 원본과 파서 버전, 문서 내용에 대한 재수집은 동일한 저장 건을 반환합니다. Gemini 키는 이 흐름에 필요하지 않습니다. 추출 근거에는 파일명, 쪽 또는 본문 구역, 인용문이 포함됩니다. 복합 조건과 채택할 최종 서류는 담당자가 확인합니다.

## 기존 로컬 MariaDB로 실행

기존 `sqldb`에 마이그레이션 001~004를 적용합니다. 프로젝트 루트의 `.env.mvp` 또는 환경 변수에서 `BID_DB_HOST`, `BID_DB_PORT`, `BID_DB_NAME`, `BID_DB_USER`, `BID_DB_PASSWORD`를 설정합니다. 앱 계정에는 `bid` 조회와 `bid_document_extract`, `bid_document_block`, `bid_document_requirement`의 INSERT·UPDATE 권한이 필요합니다.

```powershell
py -3.11 -m venv myvenv
.\myvenv\Scripts\python.exe -m pip install -r requirements.txt
.\myvenv\Scripts\python.exe -B -m uvicorn mvp.app:app --host 127.0.0.1 --port 8000
```

## 가격 및 경쟁도

- 마감된 공고는 당시 마감 시각을, 진행 중인 공고는 조회 시각을 기준으로 합니다. 현재 공고 자체의 낙찰 결과는 비교에서 제외합니다.
- 나라장터의 총액은 공고에 명시된 경우에 사용합니다. 단가는 명시 문구 또는 품목 수량과 금액의 대조로 판별하고, 투찰 단위가 같은 공고끼리 비교합니다. 낙찰가격이 기준액의 50~135% 밖인 나라장터 결과는 비교에서 제외합니다.
- 학교급식은 기초가격과 투찰 상태가 낙찰인 1순위 금액을 비교합니다. 결과 기준 시점은 나라장터 결과 등록 시각과 학교급식 최종 낙찰일 다음날입니다.
- 대상 기준액의 0.5~2배인 과거 공고 3건 이상에서 가격 기준선을 계산합니다. 표본이 부족하면 범위를 보류합니다. 경쟁도는 참가·투찰 수 중앙값으로 표시합니다.
