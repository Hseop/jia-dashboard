# P1 통합 거래 원장 스키마 초안

이 문서는 [Capability Matrix](p1-capability-matrix.md)의 실조회와 공식 명세를 바탕으로 한 **설계안**이다. DB 마이그레이션과 UI는 아직 만들지 않는다. P0 `v0.1.0-rc.1`의 포트폴리오 계산 경로는 변경하지 않는다.

## 엔터티

| 엔터티 | 핵심 필드 | 규칙 |
|---|---|---|
| `ledger_source` | `id`, `profile_id`, `broker`, `source_kind` (`api`/`manual`/`file`), `scope`, `observed_at` | 기존 프로필 ID 참조. 계좌번호·키 저장 금지 |
| `import_batch` | `id`, `source_id`, `window_from/to`, `window_basis`, `cursor_complete`, `row_count`, `status`, `checked_at` | 페이지가 중간에 끊기면 `status=incomplete`; 해당 배치로 확정 잔고 변경 금지 |
| `source_record` | `id`, `batch_id`, `source_key`, `identity_grade`, `source_revision`, `payload_digest`, `observed_at` | 원시 응답 기본 저장 금지. 필요할 때 로컬 암호화 저장을 별도 결정. 토스 거래에는 안정적 ID가 없으므로 `source_key`를 확정 ID로 간주하지 않음 |
| `ledger_event` | `id`, `profile_id`, `source_record_id`, `kind`, `status`, `trade_at`, `settlement_on`, `currency`, `symbol`, `isin`, `quantity`, `unit_price`, `gross_amount`, `commission`, `tax`, `net_amount`, `order_ref`, `fill_ref`, `original_event_id`, `confidence` | 숫자는 Decimal 문자열. 통화·단위 명시. `trade_at`과 결제시각 구분. 없는 필드는 NULL, 임의 0 금지 |
| `ledger_leg` | `event_id`, `leg_no`, `asset_kind` (`cash`/`security`), `asset_code`, `delta`, `currency`, `status` | 매매/배당/수수료/환전을 이중 기록. 미결제와 결제 현금 이동은 동일 금액 두 번 합산하지 않음 |
| `reconciliation` | `profile_id`, `as_of`, `currency`, `cash_expected`, `cash_observed`, `holdings_expected`, `holdings_observed`, `status` | 실제 계좌 스냅샷과 차이를 검산. 미확인/불완전 배치는 자동 확정 금지 |

## 정규화 및 동일성 규칙

1. 수집은 증권사·계좌·상품·기간별로 짧은 창을 사용하고 창을 겹쳐 재조회한다. `hasNext=false` 또는 한투 `tr_cont` 종료를 확인해야 해당 창을 완료로 표시한다. 반복/누락 커서, 호출 오류, 페이지 상한 도달은 실패로 남긴다.
2. 토스 거래에는 ID가 없고 국내 미결제 행이 결제 후 여러 행으로 바뀔 수 있다. 금액/시각/종목 해시만으로 자동 영구 ID를 만들지 않는다. 동일 창의 재조회는 후보 매칭으로 표시하고 결제 상태 전환, 취소는 별도 검토 및 잔고 대조 후 확정한다. 토스 주문 `orderId`와 거래 행을 추정 연결하지 않는다.
3. 한투 국내 주문 후보키는 계좌 범위 안의 `ord_dt` + `ord_gno_brno` + `odno`다. `orgn_odno`는 취소/정정 관계 후보로 보존한다. 실제 개별 체결번호가 확인될 때까지 체결 행의 유일 키로 쓰지 않는다.
4. 토스 환전의 `EXCHANGE_OUT`/`EXCHANGE_IN`은 서로 다른 통화의 두 행이다. 공유 환전 ID가 없으므로 시각/환율만으로 자동 합치지 않는다. 수동 매칭 여부를 보존한다.
5. 현금 입출금과 계좌 간 이체는 양쪽 계좌에 각각 기록될 수 있다. 전 계좌 합산에서 이체 상계는 명시적으로 매칭한 경우에만 적용한다. 배당·이자·수수료·세금은 순액과 중복 합산하지 않는다.
6. `settled=false`는 예상 결제 상태다. 미결제 금액을 확정 현금에 더하지 않는다. 결제일 도래 후 재조회와 잔고 대조로 상태를 확정한다. 거래 취소는 `isCancellation`을 별도 부호 규칙으로 처리하며 원거래가 목록에서 사라질 수 있음을 반영한다.
7. 수동 입력/파일 Import는 `source_kind`와 원본 파일의 로컬 해시·행 번호로 출처를 추적한다. 중복 후보와 API 중첩 건은 검토 대기. 파일 자체와 개인정보는 로컬에서만 다루고 CI에는 합성 fixture만 사용한다.

## 구현 게이트

- 이번 단계: 조회 전용 프로브, Capability Matrix, 스키마 설계, 합성 테스트.
- 다음 단계: 한투 현금성 거래와 해외 실제 행, 긴 페이지 및 토스 취소 사례 검증 후 스키마 확정.
- DB/UI 연결 단계: P0와 분리된 원장 저장/조회 경로, 기존 포트폴리오 회귀 테스트, 실제 잔고 대조가 통과할 때만 집계에 연결.
