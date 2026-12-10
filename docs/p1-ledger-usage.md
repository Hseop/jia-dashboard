# 로컬 거래 원장

- `python3 ledger.py accounts`에서 원장에 사용할 로컬 프로필 ID를 확인한다.
- `python3 ledger.py sync PROFILE --from YYYY-MM-DD --to YYYY-MM-DD`로 선택 기간을 수집한다. 날짜를 생략한 최초 실행은 최근 7일을 요청한다. 이후 실행은 최근 구간을 겹쳐 조회하고 실패 구간 또는 발견된 기간 공백부터 다시 진행한다. 수집 범위는 API 보존 기간의 보증이 아니다.
- `python3 ledger.py status PROFILE`에서 시도별 범위, 저장한 페이지 수, 성공 시각, 같은 기간의 이전 성공 배치와 비교한 추가·누락 후보를 확인한다.
- `python3 ledger.py serve`로 로컬 브라우저 화면을 열거나 `python3 ledger.py list --help`에서 터미널 필터를 확인한다. `--history`로 이전 성공 배치의 관측값도 조회할 수 있다.
- `python3 ledger.py manual PROFILE DAY KIND CURRENCY SYMBOL QUANTITY AMOUNT`으로 단건을 등록한다. 종목 없는 거래는 종목·수량에 빈 문자열을 입력한다. 민감한 값이 셸 명령 기록에 남지 않도록 실사용에서는 로컬 CSV 가져오기를 권장한다.
- `python3 ledger.py import PROFILE PATH`는 UTF-8 CSV의 `day,kind,currency,symbol,quantity,amount` 열을 읽는다. 금액은 명세서의 부호를 보존한다. 같은 파일은 계좌별로 한 번만 반영하고, 파일 안에서 동일하게 보이는 두 행은 보존한다.
- `python3 ledger.py opening PROFILE DAY CURRENCY AMOUNT`으로 기초 현금잔고의 기준일을 기록한다. 이는 최초 조회일과 독립적이다.

원장 파일은 기존 앱 데이터 폴더의 별도 `ledger.sqlite3`에 저장된다. 브라우저 화면은 해당 Mac의 루프백 주소에서 읽을 수 있다. 토스는 결제일, 한투는 주문일을 기준으로 조회한다. 한투 국내 행은 주문별 누적 관측값이며 개별 체결로 집계하지 않는다. 토스 동일 기간 비교는 행의 개수까지 비교하고, 이전 관측값과 재조회 결과를 모두 보존한다. 결제 전후의 일대다 변환이나 취소의 원거래 연결은 검산 대상으로 남긴다. 부분 조회 배치는 정상 조회 화면에 게시하지 않는다.

현재 검산 단계는 대기 상태다. 확정 테이블은 후속 잔고 대조용이며 현재 수집·입력은 확정 원장을 채우지 않는다. 실현손익과 수익률은 산출하지 않는다.

한투 실조회에서 해외 최근·약 5개월 전 구간 및 국내 약 1년 전 구간은 정상 종료했으나 빈 응답이었다. 보존 한도나 해외 체결 필드는 여전히 미확인이다. [해외 기간거래 공식 예제](https://github.com/koreainvestment/open-trading-api/blob/main/examples_user/overseas_stock/overseas_stock_examples.py)는 해외 거래 조사 후보이며, 계좌의 입출금·환전·배당을 포괄하는 API로 확인되지는 않았다. 현금성 거래는 로컬 CSV 또는 수동 입력으로 받을 수 있다.

## 기초잔고와 검산

`opening PROFILE AT CURRENCY AMOUNT`의 기준 시각은 시간대가 포함된 ISO 8601 형식으로 입력할 수 있다. `opening-position PROFILE AT CURRENCY SYMBOL QUANTITY COST`에 같은 기준 시각과 종목별 수량 및 총 취득원가를 입력한다. `reconcile PROFILE AT`는 해당 기준점부터 계산한 잠정 잔고를 포트폴리오에서 마지막으로 수신한 증권사 API 잔고와 비교한다. 차이는 예상값에서 관측값을 뺀 값이다.

양 끝 날짜에 속한 거래는 거래 시각과 잔고 기준 시각을 정확히 대조하기 전까지 제외한다. 한투 주문 누적 금액은 결제 현금으로 쓰지 않는다. 동일 날짜·유형·통화·종목에 CSV 또는 수동 거래가 겹치면 중복 후보로 검산에서 제외한다. 현금 API 관측값이 없는 통화는 차이를 미확인으로 표시한다.

토스 미결제는 종료일을 지정하지 않은 별도 조회에서 수집한다. 완료된 미결제 스냅샷과 결제일 기준 거래 조회 이력을 보존하며, 안정적인 거래 ID 없이 두 행을 동일 거래로 단정하지 않는다. 계좌 삭제 시 원장 행과 기초잔고를 삭제하고 삭제된 계좌에 대해 실행 중이던 조회의 뒤늦은 저장을 차단한다. 로컬 백업에는 백업 당시 데이터가 남을 수 있다.
