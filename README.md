# JIA API Connection Lab

Mac에서 실행하는 조회 전용 연결 확인 앱입니다. **실제 주문 API는 호출하지 않습니다.** 공개 저장소에는 실키, 계좌번호, 토큰, 조회 응답을 넣지 마세요.

현재 단계는 **Portfolio MVP v0.1 Release Candidate**입니다. 실제 전체 계좌와 증권사 앱 금액 대조가 끝나기 전에는 정식 v0.1로 확정하지 않습니다.

## 실행

```bash
cd "/Users/jameshwang/Documents/ChatGPT/JIA Dashboard/jia-dashboard"
python3 app.py
```

브라우저에서 `http://127.0.0.1:8765`를 엽니다. Python 3.9 이상과 macOS가 필요하며 Python 패키지 설치는 필요하지 않습니다. 프로필과 정리된 최근 잔고 결과는 `~/Library/Application Support/JIA Connection Lab/profiles.sqlite3`에 저장됩니다. API Key, Secret, 계좌번호/accountSeq와 재사용 토큰은 Mac Keychain에 저장됩니다. API 원본 응답은 디스크에 저장하지 않습니다. 앱과 브라우저가 같은 Mac에 있을 때 입력 폼 통신은 루프백에만 머뭅니다.

프로필을 만들 때 키 없이 저장할 수 있습니다. 이 상태의 조회는 `실제 호출 대기`이며, 실제 키로 확인한 경우만 `실제 API 응답 확인`으로 표시됩니다. 개발용 모의 조회 버튼은 실사용 화면에서 제거했습니다. **계좌 정보 수정·삭제**에서 표시 이름, 명의자, 계좌 식별값 및 키를 갱신하거나 로컬 프로필과 Keychain 항목을 삭제할 수 있습니다. 비워 둔 키 입력란은 기존 값을 유지합니다.

기존 터미널 검사 도구 `api_probe.py`도 유지합니다. `python3 api_probe.py --self-test`로 모의 검사를 실행하고, `python3 api_probe.py`로 실제 응답의 필드·자료형만 확인할 수 있습니다. `--show`는 금융 값을 터미널에 표시하므로 이 Mac에서만 사용하세요. 이 도구는 입력 정보를 저장하지 않으며 웹 앱의 Keychain 프로필과는 별개입니다. 토스 토큰은 같은 Client ID에 대해 동시 사용 제약이 있을 수 있으므로 두 도구를 동시에 실행하지 마세요.

### 증권사 입력

- 토스증권: 본인 계좌의 Open API Client ID와 Client Secret을 입력합니다. 저장 후 화면 아래 **토스 계좌 목록 보기**를 누르면 API가 반환한 계좌의 마스킹된 계좌번호·`accountType`·`accountSeq`를 확인하고 선택할 수 있습니다. 계좌가 하나면 비워 둬도 자동 선택합니다. 현재 공식 API는 종합매매(`BROKERAGE`) 계좌만 목록에 반환하며, 자녀계좌는 사용할 수 없습니다. 앱에 두 번째 계좌가 보이지 않으면 그 계좌의 유형과 API 지원 여부를 토스증권에서 확인해야 합니다.
- 한국투자증권: KIS Developers 실전 또는 모의 App Key/Secret과 계좌번호 `12345678-01` 형식을 입력합니다. 이 증권사는 계좌 목록 자동 발견 대신 입력 계좌의 잔고 조회 성공으로 연결을 확인합니다.
- 가족 명의: 해당 명의자가 직접 발급하고 이 Mac의 앱에 입력해야 합니다. 해당 증권사 약관상 키 공유·위임 또는 이 이용 방식이 허용되는지 확인 전에는 실제 조회하지 마세요. 가족 프로필은 확인 체크 없이 실제 조회가 차단됩니다. 이 체크는 사용자의 확인 기록일 뿐, 증권사의 허가를 대신하지 않습니다.
- 삼성증권: 현재 확인 가능한 공식 개인용 조회 API 명세가 없어 **수동 등록**으로만 지원합니다. 명의자가 계좌번호를 직접 입력하면 Keychain에 저장되고 계좌 목록에는 끝 4자리와 `수동 등록 · 미검증` 상태가 표시됩니다. API 키 입력란은 나오지 않으며 자동 잔고 조회도 하지 않습니다.
- 토스증권 RIA: 공식 API 계좌 목록이 종합매매 계좌만 반환하므로 필요할 때 **토스증권 RIA 수동 등록**을 선택해 추가할 수 있습니다. 현재 사용자의 RIA 계좌는 등록하지 않았습니다.

화면의 **등록된 계좌 목록**은 토스·한국투자 API 프로필과 수동 계좌를 함께 보여줍니다. 계좌번호는 Keychain에서 읽어 끝 4자리만 표시하며 SQLite에는 저장하지 않습니다. `수동 등록`은 계좌 소유나 잔고가 검증됐다는 의미가 아닙니다.

## 자동·수동 통합 포트폴리오

수동 계좌를 등록한 뒤 **수동 매매내역 입력**에서 매수·매도를 기록합니다. 매매일, 종목코드, 통화, 수량, 주당 가격, 수수료를 이 Mac의 SQLite DB에 저장합니다. 기존 보유분은 최초 매수 내역을 입력해야 보유 수량이 맞습니다. 같은 날짜의 거래는 입력 순서로 처리하며, 당시 보유 수량보다 많은 매도는 저장하지 않습니다. 잘못 입력한 거래는 삭제할 수 있으나, 뒤의 매매를 무효하게 만드는 삭제는 거부됩니다.

삼성증권·RIA 등 수동 계좌는 **수동 보유종목 직접 입력**에서 현재 수량과 평균단가를 입력할 수도 있습니다. 같은 계좌에 직접 잔고와 매매내역을 섞을 수 없습니다. 같은 종목을 다시 저장하면 해당 계좌의 잔고만 갱신합니다. 수동 계좌의 두 통화 예수금을 확인한 뒤 **이 계좌 입력 완료**를 누르면 비어 있는 통화의 보유종목은 0으로 처리합니다. 이후 보유종목·매매내역·현금을 바꾸면 완료 상태가 해제됩니다.

수동 계좌와 토스 API 계좌의 원화·달러 예수금은 **계좌별 수동 예수금**에서 증권사 앱으로 실제 확인한 금액과 시각을 입력합니다. 토스 API의 매수가능금액은 예수금으로 쓰지 않습니다. 미입력 통화는 0이 아니라 미확인입니다. 토스 계좌는 거래내역을 예수금 입력 기준 시각까지 커서로 조회합니다. 매매·환전·입출금 등 입력 이후 현금 변동, `settled=false` 미결제, 결제 상태·일자 누락, 커서 누락·반복 또는 페이지 한도가 발생하면 해당 예수금을 합계에서 제외합니다. API를 쓸 수 없는 수동 계좌는 사용자가 잔고 완전성과 변동을 확인해야 하며 입력값은 24시간 뒤 합계에서 제외합니다. 제외된 기존 금액은 화면에 참고값으로 남깁니다. **증권사 앱 금액 대조**에는 종목 평가액 또는 계좌 총평가액과 그 기준 시각을 입력합니다. API/수동 계산에 같은 항목이 있고 기준 시각 차이가 1분 이내일 때만 일치·불일치로 판정합니다. 토스 계좌 총액은 API 총액이 아닌 종목 평가액과 수동 예수금의 산출액으로 비교합니다.

**통합 포트폴리오**는 화면을 열 때 조회하고, 화면이 보이는 동안 10분마다 자동 갱신합니다. 수동 새로고침도 가능합니다. API 계좌의 잔고를 증권사에서 그때 조회하고, 수동 계좌는 직접 잔고 또는 매매내역으로 수량과 평균 취득원가를 계산합니다. 연결된 토스증권 API 키가 있으면 수동 종목의 현재가를 조회하며, 미조회 종목은 한투 시세 API도 시도합니다. API 원본 응답과 토큰은 DB에 저장하지 않습니다. 정리된 최신 계좌 잔고는 로컬 DB에 보관하며, 재조회에 실패하면 지난 결과로 표시하고 현재 합계에서 제외합니다. 토큰 만료 시 재발급하며, 조회 도중 401이 발생하면 한 번만 토큰을 갱신해 재시도합니다. 429는 제한적으로 재시도하고 실패 시 지난 결과를 표시합니다. 계좌별 종목 평가액과 증권사 요약값을 같은 응답에서 검산합니다. 한투 국내 계좌 총액은 정산 기준 금액과 종목 평가액의 합으로 별도 검산합니다. 계좌·명의자·증권사별 집계를 각각 표시합니다. 전체 순자산, 종목 평가액, 현금, 통화별 종목 비중, 평가손익과 수동 입력·API 조회·계산값의 출처를 표시합니다. 전체 순자산 산출액은 증권사 앱 대조 전까지 검증값이 아닙니다. KRW와 USD는 따로 계산하며, 미확인 항목이 있으면 전체 순자산을 표시하지 않습니다. 토스 `cashBuyingPower`와 한투 주문가능금액·미결제금액은 예수금에 더하지 않습니다. 수동 계좌의 배당·입출금·주식분할·세금과 확정 손익은 아직 반영하지 않습니다.

## 검사 범위와 제한

| 항목 | 토스증권 | 한국투자증권 |
| --- | --- | --- |
| 인증 | OAuth2 Client Credentials | OAuth2 tokenP |
| 계좌 식별 | 계좌 목록 | 입력 계좌 국내 잔고 조회 |
| 보유종목 | 국내·미국 통합 holdings | 국내 잔고 + 미국 잔고 |
| 예수금 | KRW·USD 매수가능금액만 제공 확인. 예수금/계좌 총액은 미확인 | 국내 `dnca_tot_amt`, 미국 `foreign-margin.frcr_dncl_amt1` 확인. 미결제/주문가능금액은 별도 필드 |
| 국내/미국 현재가 | prices | 국내 inquire-price / 미국 price |
| 환율 | USD/KRW 참고 환율 | `intgr-margin.usd_frst_bltn_exrt` 양수 확인. `foreign-margin.bass_exrt`는 현재 실조회에서 0이라 환산에 미사용 |
| 주문/체결 | 종료 주문 목록 | 국내 일별 주문체결, 최근 7일 |
| 거래 내역 | 거래 내역 | 해외 주문체결, 최근 7일. 입출금·배당 전체 내역은 미구현 |

각 검사는 실제 응답의 필드명·자료형·값을 가린 예시를 보여줍니다. 단위는 필드 이름을 기준으로 추정하거나 `미확인`이라고 표시합니다. 증권사별 필드 설명을 확인하기 전 단위 추정을 재무 계산에 쓰지 마세요. 목록은 최대 3페이지까지만 따라갑니다. 토스증권의 `nextCursor`와 한국투자증권의 `tr_cont` 및 `CTX_AREA_*`를 사용합니다. 오류 화면에는 HTTP 상태 또는 증권사 오류 코드만 표시하고 응답 본문은 표시하지 않습니다. 실시간 스트림과 주문 생성·수정·취소는 범위 밖입니다.

## 외부에서 열기

이 앱은 `127.0.0.1`에만 바인딩합니다. 개인 기기에서 외부 접속하려면 Mac과 그 기기에 Tailscale을 설치하고 같은 tailnet에 로그인한 뒤, Mac에서 다음을 실행합니다.

```bash
tailscale serve 8765
```

명령이 출력하는 `https://...ts.net` 주소를 사용하세요. Tailscale Serve는 tailnet 안의 기기에만 HTTPS로 연결합니다. **Funnel은 사용하지 마세요.** tailnet의 접근 제어에서 본인 기기만 이 Mac의 Serve에 접근하도록 제한하는 것이 적절합니다. Mac과 앱 프로세스가 켜져 있어야 접속할 수 있습니다. 현재 환경에는 Tailscale CLI가 없어 원격 접속은 아직 실제로 확인하지 못했습니다.

## 공식 자료 (2026-12-08 확인)

- [토스증권 OpenAPI JSON 명세](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json), [인증 가이드](https://developers.tossinvest.com/docs/auth), [서비스 안내](https://home.tossinvest.com/ko/open-api): 계좌 보유 투자자 본인 발급, OAuth2 Client Credentials, 계좌·보유주식·거래·주문조회·시세·환율 범위.
- [한국투자증권 공식 Open Trading API 예제](https://github.com/koreainvestment/open-trading-api), [KIS Developers](https://apiportal.koreainvestment.com/apiservice): tokenP 인증, 실전/모의 호스트, 거래 ID와 조회 파라미터.
- [한국투자증권 오픈 API 약관 개정 안내](https://securities.koreainvestment.com/main/customer/notice/Notice.jsp?cmd=TF04ga000002&num=44503), [한국투자증권 약관 전문](https://file.koreainvestment.com/updata/namo/09101613%EC%98%A4%ED%94%88API%EC%84%9C%EB%B9%84%EC%8A%A4%EC%9D%B4%EC%9A%A9%EC%95%BD%EA%B4%80_%EC%A0%84%EB%AC%B8.pdf): 제휴 이용기관 사용자용 약관은 본인 명의 계좌를 전제로 합니다. 가족 키를 공유해도 되는지 일반 허용으로 읽지 않았습니다.
- [Tailscale Serve 문서](https://tailscale.com/docs/features/tailscale-serve): tailnet 전용 HTTPS 접근.
- [토스증권 Account 명세](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json): 현재 종합매매 계좌만 목록 반환. RIA 유형은 스키마에 정의돼 있으나 현재 목록에서는 노출되지 않습니다.
- [한국투자증권 해외증거금 필드 매핑](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/foreign_margin/chk_foreign_margin.py), [통합증거금 환율 필드 매핑](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/intgr_margin/chk_intgr_margin.py): USD 예수금·미결제 매수/매도·기준환율·주문가능금액을 별도로 해석합니다.

## 테스트

```bash
PYTHONPYCACHEPREFIX=/tmp/jia-pycache python3 -m unittest discover -v
```

테스트는 가짜 자격증명과 모의 HTTP 응답만 사용합니다. 실제 증권사 호출은 사용자가 이 Mac에서 본인 키를 입력한 뒤에만 가능합니다. 현재 단계별 검증 결과와 남은 작업은 [Issue #1 진행 상태](docs/issue-1-status.md)에 기록합니다.
