# P1 거래 원장: 증권사 Capability Matrix

검증일: 2026-12-10 (KST). 기준: `v0.1.0-rc.1`의 P0 코드는 동결. 실계좌 응답 본문, 계좌번호, 종목, 금액, 시각, 커서는 이 문서와 GitHub에 기록하지 않았다. `p1_probe.py`는 로컬 Keychain의 기존 프로필을 이용해 GET만 호출하고 필드명·자료형·건수·페이지 상태만 표시한다.

표기: **실조회** = 등록된 본인 실전 계좌에서 행 또는 성공 응답 관측, **명세** = 공식 문서에만 있음, **미확인** = 성공 응답이 비었거나 아직 조회하지 않음. 성공한 빈 응답은 과거 조회 가능 기간 또는 개별 필드의 존재 증거가 아니다.

| 항목 | 토스증권 | 한국투자증권 국내 | 한국투자증권 해외 |
|---|---|---|---|
| 과거 거래 | 약 5개월 전 7일 구간 거래 행 실조회. 최대 보존 기간 미확인 | 3개월 이전용 `CTSC9115R` 성공·빈 응답. 최대 보존 기간 미확인 | `TTTS3035R` 과거 구간 성공·빈 응답. 최대 보존 기간 미확인 |
| 페이지네이션 | 최근 거래와 주문에서 복수 페이지를 `hasNext=false`까지 실조회 | 최근 구간 종료 응답 실조회. `tr_cont` 연속 페이지는 명세만 확인 | 빈 응답 종료. `CTX_AREA_FK200/NK200` 연속 페이지는 명세만 확인 |
| 주문·체결·거래 ID | 주문 목록 `orderId` 실조회. 거래 목록에는 주문/체결/거래 ID가 명세상 없음. 주문 `execution`은 누적 체결 요약이며 개별 체결 ID 없음 | `odno`, `ord_gno_brno`, `orgn_odno` 실조회. 개별 체결 ID 미확인 | 주문·체결 식별자 응답 행 미관측 |
| 매수·매도, 수량·가격·통화 | 거래 행 `transactionType`, `quantity`, `filledPrice`, `currency` 실조회; 일부 유형은 수량·가격 null | `sll_buy_dvsn_cd`, `tot_ccld_qty`, `tot_ccld_amt` 실조회. 가격/통화는 이 응답만으로 확정하지 않음 | 응답 행 미관측 |
| 수수료·세금 | 거래 행 `commission`, `tax`, `netAmount` 실조회 | 최근 주문·체결 행에 해당 필드 미관측. 별도 내역 필요 | 응답 행 미관측 |
| 배당·이자 | `DIVIDEND`, `INTEREST` 거래 유형 명세. 이번 실조회에서 유형별 발생 여부는 개인정보 보호상 수집/게시하지 않음 | 현재 확인한 주문·체결 API의 범위 밖. 별도 계좌 거래 API/파일 검토 필요 | 미확인 |
| 입출금·환전·이체 | `DEPOSIT`, `WITHDRAWAL`, `EXCHANGE_IN/OUT`, 증권 입출고 명세. 환전은 통화별 두 행. 계좌 간 이체를 묶는 ID 미제공 | 주문·체결 API 범위 밖. 별도 API/파일 검토 필요 | 미확인 |
| 결제일·미결제금액·상태 | `settlementDate`, `settled` 실조회. 독립된 미결제금액 필드는 없음; `amount`/`netAmount`를 상태와 함께 해석해야 함 | 최근 주문·체결 행에 결제일·결제상태 필드 미관측 | 미확인 |
| 취소·정정·분할 체결 | 거래 `isCancellation` 실조회. 주문 `status`, `canceledAt`, `execution` 실조회. 개별 분할 체결·정정 원거래 연결 ID 없음 | `cncl_yn`, `cncl_cfrm_qty`, `orgn_odno`, `tot_ccld_qty` 실조회. 행 단위 개별 체결 여부 미확인 | 미확인 |
| 중복·누락 방지 | 커서 종료와 기간 중복 조회 가능. 거래 ID 부재와 결제 전후 행 재구성으로 완전 자동 중복 판별 불가 | 주문번호+지점+주문일 기반 후보 키 가능하나 체결 단위 유일성 미확인. 기간 분할·겹침·잔고 대조 필요 | ID/행 미관측. 자동 확정 불가 |

## 실조회 범위와 해석

- 토스 `GET /api/v1/transactions`: 최근 7일 복수 페이지의 종료 상태를 확인했고, 약 5개월 전 7일 구간에도 거래 행이 있었다. 이는 **그 구간의 조회 가능성**만 입증한다. `from/to`는 주문일이 아닌 결제일 기준이며 미래 예상 결제일의 미결제 행을 포함하려면 `to`를 생략해야 한다.
- 토스 `GET /api/v1/orders?status=CLOSED`: 최근 7일 날짜 필터로 복수 페이지의 종료 상태를 확인했다. 날짜 필터 없는 조회는 프로브의 페이지 상한에 도달했으므로 무제한 전체 주문 조회 완료로 간주하지 않는다. 주문 목록은 Open API가 지원하는 호가 유형만 포함한다.
- 한투 `GET /uapi/domestic-stock/v1/trading/inquire-daily-ccld`: 최근 7일 `TTTC0081R`에서 거래 행과 종료 상태 확인. 약 5개월 전 구간 `CTSC9115R`은 성공했으나 빈 응답. 국내 응답의 수치형 필드도 JSON에서는 문자열이었다. `odno`는 주문번호이며 개별 체결번호로 해석하지 않는다.
- 한투 `GET /uapi/overseas-stock/v1/trading/inquire-ccnl`: 최근/과거 구간 모두 성공했으나 빈 응답. 응답 배열은 `output`이다. 거래 필드나 해외 과거 보존 기간은 이 계좌에서 실증되지 않았다.
- 정확한 페이지 수와 행 수는 로컬 프로브에만 표시한다. 빈 구간/계좌는 스스로 거래가 없다는 증명으로 쓰지 않는다.

## 원장 구현 전 남은 검증

1. 한투 국내·해외에서 실제 `tr_cont=F/M`인 구간을 확보해 FK/NK 커서 연속 조회·중복 여부 확인.
2. 한투 해외 거래 행이 있는 계좌로 `output`의 주문/체결, 가격, 통화, 수수료, 세금 필드 확인.
3. 한투 현금 거래·배당·이자·환전·입출금의 공식 조회 API 및 실제 응답 확인. 지원되지 않으면 로컬 수동 입력 또는 증권사 파일 Import로 보완.
4. 토스 취소/정정/부분 체결 및 결제 전후 변형 사례를 실제 응답으로 확인. 거래 ID가 없는 데이터는 잔고 대조 전 확정 원장에 자동 반영하지 않음.
5. 과거 조회 최대 기간은 각 증권사 공식 안내와 실제 거래가 있는 오래된 구간을 함께 확인. 빈 응답만으로 기간을 추정하지 않음.

## 공식 자료

- [토스증권 OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json): 거래/주문 목록, 필터, 응답 스키마, 결제 전후 행 구성.
- [한투 국내 주식 일별 주문·체결 공식 예제](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_daily_ccld/inquire_daily_ccld.py): 3개월 이전 `CTSC9115R`, 실전 최대 100행/호출, 연속 조회.
- [한투 해외 주문·체결 공식 예제](https://github.com/koreainvestment/open-trading-api/blob/main/examples_user/overseas_stock/overseas_stock_functions.py): `TTTS3035R`, 날짜·FK/NK·`tr_cont`.

## 데이터 보안

실제 응답은 프로세스 메모리에서만 사용한다. 원시 거래 JSON, 프로브 출력, 계좌 식별값, 토큰은 저장소·CI·GitHub Issue에 올리지 않는다. CLI 출력은 필드명과 자료형까지이며 공유 전에도 재검토한다.
