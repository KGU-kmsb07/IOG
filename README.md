# IOG 2.0 v1.0 — 수동 선택형 의사결정 지원

`IOG.py`에서 수요예측 → 재고 확인·자재발주 → 생산계획 → 할인 → Endgame → 최종 IOG 입력값을 실행한다. 전략을 비교한 뒤 사용자가 선택하며, 추천과 선택은 따로 기록한다. Streamlit과 게임 AUTO 모드는 사용하지 않는다.

**현재 상태: v1.0 — 안전재고 초기 부족 대응·설정 연결 검증 완료.** 원본 STATUS로 6단계 비교·사용자 선택·최종 게임 입력값 생성을 확인했다. 실제 납기·자재 조건을 만족하지 못한 대안은 기존 생산·발주 알고리즘으로 재탐색한다. 안전재고는 운영 목표로 보존하고 미달 기간·회복일을 비교하며 초기 미달만으로 후보를 제외하지 않는다. [최신 구조 교정·실행 결과](outputs/20261106T190042686594_b10d9180/architecture_validation.md)를 우선한다. 과거 outputs 삭제로 이전 보고서 링크 일부는 소실됐으며, 새 점수는 원본 복구가 아닌 재생성 결과로 구분한다. 원본 장부·수요 모델·공식 가중치는 보존했다.
- **수요예측**: WMA3·기술적 분석·공식 LightGBM·Chronos-2·TimesFM과 기존 채택 외생변수를 유지한다. Naive는 평가 전용으로만 표시하며 선택·복원·자동 추천에서 제외한다. 공식 라이브러리 실패를 자체 모델로 대체하지 않는다.
- **생산관리**: 실제 20공정표로 SPT·NEH·LS·SA·GA·ILS·FCFS·LPT를 실행한다. 메뉴는 순서 알고리즘 9개(SPT 2종 포함)를 비교하고 로트 정책 4개를 별도로 선택한다. 동일 자재·조달 조건의 전체 모의 손익으로 평가하며 실제 JobID를 후속 단계에 전달한다.
- **재고·발주**: MRP·EOQ·ROP·WW와 안전재고를 비교한다. ROP 보충 요청도 선택한 일반/긴급 또는 MILP 발주로 전달한다. MILP는 SciPy HiGHS만 실행하고 실패 시 원인을 표시한다. 기존 DP는 독립 검증에만 남기며 자동 대체하지 않는다.
- **할인·Endgame**: 기존 반응 곡선·생산/발주 재계획·Solver와 공통 장부로 대안을 탐색한다. 할인 반응은 미식별 가정이고 `endgame_profit_max`는 자재 한도 휴리스틱 seed다. 실제 정책 탐색 및 조건부 발주 인증과 공동 전역 최적성을 구분한다. 종료 재고 환급/폐기 규칙은 미확인이다.

## 구조 교정·중단 복구 결과 (2026-11-06)

Naive 평가 전용, 공식 LightGBM/MILP의 자동 대체 금지, 순서 알고리즘 중심 생산 메뉴, 공통 제약·손익 평가, 선택 방식 유지 재계획, ROP 실제 발주 연결, 확정 지연 입고 처리를 검증했다. 전체 **221개 테스트 통과** 및 무인자 실제 6단계 선택·최종 CSV 생성을 확인했다.

같은 실제 예측을 재사용한 선택 변경 검증에서 SPT/ROP 조합 -93,122,958원 → ILS·SA/WW 조합 82,679,780원으로 모의 결과가 갱신됐다. 여러 선택 변경을 합친 예상값이며 실현 성과나 단일 알고리즘의 개선 보장이 아니다. 원본 장부 확정 이익36,841,070원과 구분한다. Endgame은 시간 내 최선 발견해이며 전역 최적성을 주장하지 않는다. 현재 보수적 무반응 조건에서는 양수 할인을 추천할 수 없음을 표시한다.

[변경 내역·실행·한계](outputs/20261106T190042686594_b10d9180/architecture_validation.md) · [최종 입력 CSV](outputs/20261106T190042686594_b10d9180_reselection/manual_instructions.csv) · [오늘/미래 터미널 입력값](outputs/20261106T190042686594_b10d9180_reselection/terminal_final_inputs.txt) · [전체 테스트](outputs/20261106T190042686594_b10d9180/architecture_all_tests.log).

## 사용자 의사결정 순서

수요예측 → 재고 확인·자재발주 → 생산계획 → 할인 → Endgame → 최종 IOG 입력값. 자재 소요용 가생산 계산은 내부 검토이며 최종 생산 선택이 아니다. 생산을 선택한 뒤 앞서 고른 재고·발주 정책을 유지해 수량과 손익을 다시 계산한다. 터미널·기존 HTML·최종 CSV에 같은 순서를 적용한다. 전체222개 테스트 및 실제 무인자 선택·최종183행 입력표 생성을 확인했다. [실행·대조 기록](outputs/20261106T192348138090_b81b093a/workflow_validation.md).

## GitHub 릴리스 구성

기본 실행은 프로젝트 폴더에서 현재 Python 환경을 활성화한 뒤 `python Lib_installer.py` → `python IOG.py` 순서다. 별도 패키징 도구는 사용하지 않는다. 공식 Chronos-2/TimesFM 가중치는 첫 모델 실행 때 다운로드하고 개인 Hugging Face 캐시를 재사용한다. 가중치와 가상환경을 저장소에 올리지 않는다.

공개 대상은 Python·대응 MD·테스트 코드·설정, 교수님 설정 TXT와 ProcessingTimeTable ZIP, 외부 참고 시세 CSV 및 아래 공개 데이터 기반 실행/평가 파일이다. `.gitignore`는 outputs 전체를 막지 않고 이 네 파일을 명시적으로 포함한다.

- `outputs/beta_features/exogenous.json`: 공식 공개 API 외생변수 캐시. 시작 시 갱신하며 실패 시 가용 시각에 맞는 기존 자료를 유지한다.
- `outputs/beta_features/recovered/result.json`: 기존 모델별 평가 점수·잔차. `settings/demand_profile.json`의 경로와 SHA-256을 유지한다.
- `outputs/beta_holdout_audit/frozen_plan.json`, `outputs/beta_holdout_audit/evaluation.json`: 기존 선정/재현 검증 입력. 새 평가 성과로 해석하지 않는다.

**개별 준비할 비공개 입력:** `userinput/IOG_gamedata/status_raw.txt`에 자신의 최신 게임 크롤링 전체 섹션을 넣는다. 원본 계정·재고·장부와 `tests/fixtures/`, 개인 실행 결과·검증 자료·교수님 PDF·IDE 설정은 로컬에 보존하지만 GitHub에서 제외한다. 종료일은 `userinput/IOG_gamedata/endgame_date`, 안전재고와 게임 규칙은 기존 설정 파일에서 확인한다. 실제 게임 상태가 없으면 실전 입력표를 만들었다고 표시하지 않는다.

**테스트:** 기존 전체 테스트는 `python -m unittest discover -s tests -q`로 실행한다. 일부 과거 실측/통합 검증은 비공개 `tests/fixtures`와 `outputs/production_validation`, `outputs/inventory_validation`, `outputs/ordering_validation`의 동결 자료를 필요로 한다. 새 복제본에서는 소유자가 해당 검증 자료를 별도로 제공해야 전체 검사를 재현할 수 있다. 미제공 데이터를 가짜 값으로 대체하거나 해당 검사를 통과 처리하지 않는다. 검증 manifest의 result 경로는 프로젝트 기준 상대경로로 읽는다. 정리 후 원본 환경223개·별도 경로 복사본(비공개 검증 자료 복원)223개·공개 파일만의 보고서 검사9개가 통과했고, 실제 무인자 실행과 최종 CSV/HTML을 대조했다.

아래의 과거 실험·실행 결과 링크는 **로컬 보관 기록**이며 GitHub 공개 파일 목록과 다르다. 오래된 실행본은 프로젝트 밖에 해시 검증한 백업으로 보관했다. 실제 Git 저장소가 없는 환경에서는 임시 인덱스로 업로드 후보만 검사했으며 commit/push는 하지 않았다.

## 실행

```bash
python IOG.py
```

인자 없는 실행은 최신 STATUS/로컬 참고 시세/API를 읽고 대화형 비교·선택을 시작한다. 실패한 API나 부족한 입력을 데모로 대체하지 않는다. 설치 환경/CPU·CUDA를 출력한다. 기존 동결 선정 점수를 재사용하고 현재 종료일까지 추론한다. 비교표는 실행 가능한 후보를 수요 MAE는 낮은 순, 생산 이후 예상 순이익은 높은 순으로 보여준다. 위험·평가 부족·선택 불가 후보는 후순위로 구분한다. 표시된 순위 번호 또는 가용 ID를 입력하거나 Enter로 추천을 선택한다. 마지막에 `change STAGE=ID`로 이전 선택을 바꾸면 후속 계산을 갱신한다.

모든 단계 선택과 최종 제약 검증이 통과하면 결과 폴더의 `manual_instructions.csv`를 확인한다. `today_decision`은 오늘의 생산·발주, `today_for_next_day`는 오늘 입력할 다음날 할인, `future_plan`은 미래 계획이다. 기존 확정 행은 `existing_record_do_not_resubmit`으로 표시한다. 실제 게임 입력은 사용자가 수행한다. `game_inputs_ready`는 선택한 실행 가능 계획의 출력 여부이고, 기존 `live_ready`는 미확인 출처·규칙까지 모두 인증했는지를 나타낸다. 후자의 False가 기능 접근을 차단하지 않는다.

선택 완료 후 같은 폴더에 **`manual_instructions.html`**도 자동 생성하고 일반 대화형 실행에서는 브라우저로 연다. 수요예측 → 재고·발주 → 생산 → 할인 → Endgame·최종 결과 순으로 확인한다. 수요예측 표는 날짜별 P1/P2를 바로 표시하고 선택 모델·합계·미제공/비거래일을 구분한다. 생산 JobID에만 복사 버튼을 제공하며 다른 기존 상세 영역은 접고 펼칠 수 있다. 터미널에도 오늘 입력값과 HTML 경로를 표시한다. HTML은 서버 없이 열리며 브라우저 실행 실패가 프로그램 종료를 막지 않는다.

**선택은 기존 터미널에서 진행한다.** HTML 추가 전의 진입점·번호 선택 로직을 복원했다. `python IOG.py`는 P1부터 비교표 → 번호/ID 선택 → 다음 단계로 진행하고 모든 선택 후 HTML을 생성한다. 옵션을 지정해 실행할 때는 기존처럼 `--interactive`를 붙인다. 이전 선택을 변경하면 영향받는 후속 단계를 다시 계산한다.

게임 화면의 `sys_today`와 마지막 확정 장부 날짜를 구분한다. 예를 들어 시스템 날짜가11/6이고 장부가11/5까지이면11/6 기초 재고로 계획하며,11/6 입고도 당일 반영한다. 시장 조회·예측 기준시각은 실제 실행 시각을 유지한다. 오래된 게임 재고 때문에 시세를 과거 날짜로 되돌리지 않으며, 오늘 상태가 없는 경우 필요한 재고 갱신을 안내한다.

시세는 **P1: 휴장일에는 직전 거래일 자료 유지 / P2: 주말에도 조회**한다. API 최근 거래가격과 확정 일봉을 날짜·시각·출처와 함께 구분해 표시한다. BTC-USD UTC 일봉은 다음 날09:00 KST 확정 후 예측에 사용하며, 진행 중 가격은 별도로 표시한다. 유효 확정 API 가격을 참고 CSV보다 우선한다. 과거 상태 검토 중 현재 시세를 표시하더라도 그 값을 과거 예측에 넣지 않는다.

할인은 **오늘부터 다음 주 일요일까지** 별도 펼친 표로 제공한다(게임 종료일까지만). 예: 11/5 실행 → 11/15까지. 오늘 적용분은 소급 변경하지 않고, 내일부터 날짜별 할인 탐색 및 합친 일정의 생산·발주/손익 검증을 실행한다. 게임 입력창은 다음 날 적용분만 받으므로 표의 **입력일(적용일 전날)**에 P1/P2의 0~1 값을 직접 옮긴다. 미래 할인은 잠정 계획이며 매일 갱신한다. 개선·보수 손익을 통과하지 못하면 0%를 추천하며 공동 전역 최적성을 주장하지 않는다.

현재 사용 중인 환경을 활성화한 뒤 아래 두 명령으로 준비·실행한다. 설치기는 항상 현재 `sys.executable`의 pip를 사용하며 호환되는 기존 패키지는 유지한다. dev 검증 환경은 Python 3.11.16, Torch 2.11.0+cu128, GTX 1650 Ti다. 이전 Python 3.14.7 CPU 검증도 유지한다.

```bash
conda activate dev  # dev 환경을 사용하는 경우
python Lib_installer.py
python IOG.py
```

설치기는 필수·선택 의존성을 확인해 누락/버전 불일치 항목만 설치하고 실제 import 결과를 출력한다. Chronos 패키지 2.3.2와 TimesFM 패키지 3.0.2(모델 2.5)를 유지하며, 기존 CUDA Torch를 보존한다. Python 버전에 맞는 CPU JAX를 선택한다. Linux MKL INTEL/libgomp 충돌 및 Conda C++ 런타임 충돌은 IOG 모델 실행 경로에서 자동 처리한다. `--check`는 설치 없이 검사, 기존 `--install core|market|chronos|timesfm`은 해당 그룹만 처리한다. 실패 시 실제 오류·재시도 명령과 실패 종료코드를 출력한다. [dev 검증 기록](outputs/installer_validation/summary.md).

### 다른 PC에서 실행·공유

Conda를 사용하지 않으면 `python -m venv .venv`로 환경을 만든 후 Linux/macOS는 `source .venv/bin/activate`, Windows PowerShell은 `.venv\Scripts\Activate.ps1`로 활성화한다. 프로젝트 폴더에서 같은 환경으로 실행한다.

```bash
python Lib_installer.py
python IOG.py
```

Chronos-2(`amazon/chronos-2`)와 TimesFM 2.5(`google/timesfm-2.5-200m-pytorch`) 공식 가중치는 첫 실행에서 내려받아 사용자 Hugging Face 캐시에 저장한다. 첫 실행은 인터넷과 다운로드 공간이 필요하다. 이후 캐시를 재사용한다. GPU가 없으면 CPU를 사용한다.

본인의 `userinput/IOG_gamedata/status_raw.txt`, 종료일 `endgame_date`, 교수님 설정·ProcessingTimeTable ZIP, P1/P2 참고 CSV를 준비한다. 시장 API 갱신 실패 시 로컬 참고 시세의 최신 날짜와 실패 사유를 확인한다. 게임 장부와 외부 참고 시세는 별개다. 채택 모델·변수 설정은 이제 `settings/demand_profile.json`에 보관하므로 outputs를 정리해도 유지된다. 기존 Context 설정 1024는 보존한다. 모델 가중치는 기존 사용자 캐시를 재사용한다.

일상 실행은 설정을 수정한 뒤 **`python IOG.py`만 실행**하면 된다. 원본 게임 상태는 기존 입력 파일을 새로 읽으며 실제 게임의 관측값을 임의 생성하지 않는다. 시장 API를 조회하고, 실행을 시작할 때마다 기존 공식 API 수집 함수를 자동 호출해 외생변수를 갱신한다. 최근 캐시가 있어도 갱신 요청을 생략하지 않는다. 틱 스트리밍이 아니라 각 API의 일별/펀딩 관측과 기존 가용 시각 규칙을 따른다. 실패한 소스는 기존 유효 캐시와 오류를 보존하며 변수 사용이 불가능한 모델만 제외한다.

성적 파일이 없거나 해시가 맞지 않으면 기존 고정 모델 구성으로 12주 Walk-forward 점수·잔차를 자동 재생성한다. 첫 복구 실행은 평소보다 오래 걸린다. 새 변수 선정이나 Context 재탐색은 하지 않는다. 재생성 점수는 `outputs/beta_features/recovered/result.json`이며 예전 실험 원문과 구분한다. 재생성 점수의 생성 시각보다 앞선 as-of에서는 그 점수를 읽지 않는다. 점수·외생변수가 부족해도 사용 가능한 기본 모델과 실제 계획 비교는 계속한다.

공유 전 **복사본**에서 계정·토큰·쿠키, 본인의 원본 게임 상태, 실행 결과에 포함된 재고·장부를 제외한다. 필요한 동결 선정 보고서에도 데이터·개인 경로가 포함될 수 있으므로 공유 권한을 확인한다. CSV·외생변수 캐시·교수님 문서·가중치는 재배포 권한을 확인하고 수신자가 직접 준비하는 것을 권장한다. 전체 outputs나 사용자 캐시를 무조건 압축하지 않는다. 원래 프로젝트의 데이터는 삭제하지 않는다. 다른 PC의 새 설치 자체는 현재 PC 실행 검증과 별개다.

```bash
# 기존 입력 감사: 원본 변경 없음, 모델 실행 없음
python -B IOG.py --as-of 2026-11-04T18:00:00+09:00

# 합성 데이터 전체 실행: 사용자가 명시한 데모 기준 전략 세트
python -B IOG.py --mode run --demo --demo-select \
  --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12

# 비교만 실행: 추천은 보이지만 선택으로 저장하지 않음
python -B IOG.py --mode run --demo --as-of 2026-11-04T18:00:00+09:00

# 실제 입력을 준비한 후 대화형 선택
python -B IOG.py --mode run --market-file /path/to/market.json \
  --status-file /path/to/status.json --interactive

# Investing CSV는 명시적으로 참고 실험에만 사용
.venv/bin/python -B IOG.py --mode backtest --reference-research \
  --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12

# 공개 BTC-USD 참고 시세; 게임 P2 원천으로 승격되지 않음
python -B IOG.py --mode fetch-btc --fetch-start 2026-11-01 --fetch-end 2026-11-03
```

인수 전체는 `python IOG.py --help`. 종료일 기본 파일은 `userinput/IOG_gamedata/endgame_date`, 비용 기본 파일은 `userinput/professor's files/IOG_program_setting.txt`이다. 원본 CSV/PDF/TXT/ZIP은 변경하지 않았다.

## 최소 입력과 시간 기준

- **STATUS JSON:** `date`(그 날짜 시작 재고), `inventory`의 P1/P2/M1/M2/M3 정수, `orders`와 `production` 목록이 필수다. 없는 주문/생산은 `[]`로 명시한다. 빈 파일·누락 재고는 0이 아니다. 선택 항목은 `balance`, `snapshot_at`, `inventory_basis="opening_of_state_date"`. 오래된 상태나 as-of 이후 관측 시각은 사용하지 않는다.
- **주문:** `id`, `date`, `arrival`, `material`, `mode`, `quantity`; 기존 구매비를 이미 지출했으면 `paid: true`, 주문비만 지출했다면 `ordering_paid: true`. 리드타임은 달력일이며 실제 입고 예정일과 일치해야 한다.
- **확정 생산:** `date`, `product`, `jobs`, `sequence`가 필요하다. 순서는 반드시 Job 1..N의 순열이며 실제 제품·요일 표로 Makespan을 검산한다. 현재 확정 생산은 전략이 임의로 옮기지 않는다.
- **시장 JSON:** `metadata.P1/P2`와 `observations` 목록. 관측은 `product,date,value,available_at,close_confirmed,source`; P2는 `bar_end`와 메타데이터의 `game_date_mapping`도 필요하다. 메타데이터의 `role`, `currency`, `availability_verified`, P1 `price_kind="unadjusted_regular_close"`를 실전 확정 판정에 사용한다. 출처를 쓰는 것과 검증 완료는 다르다.
- **달력:** XKRX 패키지를 우선 사용한다. 과거 공지 시각/공식 대조는 자동 인증하지 않는다. `--calendar-file`은 `start,end,sessions,known_at,source,verified`를 갖는 완전한 날짜→종가시각 JSON이다. 현재 CLI는 2018-05-05부터 종료일/as-of 중 늦은 날짜+7일까지의 범위를 요구한다. 단순 `--p1-holidays` 목록은 완전한 공식 달력을 뜻하지 않는다.
- **규칙:** `--rules-file`로 비용·이벤트·종료 옵션을 지정한다. 확인한 충돌만 `resolution_evidence`에 근거를 기록한다. 문자열이 있다는 이유로 외부 사실이 자동 인증되는 것은 아니다.

[상태 형식 예제](outputs/v2_evidence/status_example.json)와 [시세 형식 예제](outputs/v2_evidence/market_example.json)는 **합성 수치이며 실제 게임에 사용할 데이터가 아니다**. 무인자 실행은 로컬 Investing CSV를 참고 시세로 감사하고 API 갱신을 시도한다. 이 자료를 게임 실측 수요로 표시하지 않는다. 어제 및 당일의 실제 확정·공개된 관측은 canonical JSON 경로에서 as-of 조건에 맞게 사용한다. 참고 CSV는 시각 정보가 없으므로 기존 보수적 감사 정책을 유지한다.

## 전략 비교와 선택

| 단계 | 후보·출력 | 현재 범위 | 상세 기록 |
|---|---|---|---|
| 수요 | Naive, SMA3, WMA3 fixed/recursive | P1 거래일/P2 일별, bridge 포함 | [WMA3](model/demand/wma3.md) |
| 수요 | 추세/RSI/MACD/볼린저, LightGBM | 파생 특징(래그/변동성/괴리율); 자체 GBDT 엔진 내장 완전 작동 | [기술지표](model/demand/technical.md), [LightGBM](model/demand/lightgbm.md) |
| 수요 | Chronos-2, TimesFM 2.5 | 공식 추론 파이프라인 정비 완료; 가중치 체크포인트 경로 연결 시 즉시 실행 | [Chronos](model/demand/chronos2.md), [TimesFM](model/demand/timesfm.md) |
| 생산 | daily/cycle3/weekly/dynamic × FCFS/SPT1/SPT총/LPT/NEH/LocalSearch/SA/GA/ILS | 36개 조합/제품. Dynamic lot 및 GA/ILS 메타휴리스틱 완전 작동 | [생산일·로트](model/production/lot_sizing.md) |
| 재고 | LFL/EOQ/WW × none/ratio/normal 안전재고 | normal은 선택 모델의 공통 validation 잔차20건 필요. 동일 mixed 발주로 비용 비교 | [MRP](model/inventory/mrp.md), [안전재고](model/inventory/safety_stock.md) |
| 발주 | normal_only/mixed/MILP/supply_replan | 자재 가용성·기존 입고 반영; SciPy 부재 시에도 다중모드 Exact DP 솔버로 최적 정수 발주 보장 | [정수 발주](model/ordering/ordering_optimization.md) |
| 할인 | 무할인 + 선형/등탄력성/지수형 가설 | 한계분석(MR=MC) 및 생산/발주 재계획 필요성(replan_assessment) 비교 | [할인](model/discount/discount_optimization.md) |
| Endgame | keep/no_new_orders/sell_inventory/endgame_profit_max/terminal_replan | 종료 재고·미입고·이익 비교 및 누적 순이익 극대화 최적화 알고리즘 탑재 | [Endgame](model/endgame/endgame_optimization.md) |
| prove | 보존식·원장·실제 장부 대조·10개 스트레스 | 합성 실행 검증, 실제 장부 미제공 | [시뮬레이터](result/simulation.md), [검증](prove/prove_simulator.md) |

배치에서는 모든 단계를 명시해야 선택 완료다. 선택하지 않은 단계는 **비교용 미리보기**로 후속 후보를 계산하고 `comparison_only`로 저장한다.

```bash
python -B IOG.py --mode run --market-file /path/to/market.json \
  --status-file /path/to/status.json \
  --select demand.P1=wma3.recursive --select demand.P2=naive \
  --select production.P1=weekly:neh --select production.P2=cycle3:local_search \
  --select inventory=ww.none --select ordering=mixed \
  --select discount=none --select endgame=keep

# 이전 실행을 불러와 P1 수요 선택 변경
python -B IOG.py --mode run --market-file /path/to/market.json \
  --status-file /path/to/status.json --resume outputs/RUN_ID/result.json \
  --select demand.P1=naive
```

대화형은 각 비교 후 ID를 입력한다. 마지막에 `change demand.P1=naive`처럼 수정할 수 있다. 관련 하위 선택은 해제되어 재선택이 필요하며 변경 이력에 보존한다. 동일 입력의 비교 결과는 캐시로 재사용한다. `--resume`에서 데이터/규칙/as-of 해시가 달라지면 모든 이전 선택을 무효화한다. 추천을 임의로 실제 선택으로 기록하지 않는다.

## 확인한 실험 결과

[실험 목록과 파일 경로](outputs/v2_evidence/manifest.json), [최신 테스트 로그](outputs/v2_review/tests_optional.log), [생산 원시 실험](outputs/v2_evidence/production_benchmark.json).

- 이전 2026-11-04 재개 검증: CPU 선택 의존성 환경 **75개 통과**. 표준 라이브러리 환경 **74개 통과, XKRX 전용 1개 건너뜀**. 기존 입력 감사28개 포함.
- 실제 제공 월요일 표, 동일 P1 100 Job: FCFS Cmax **8067 → NEH 6522**, 측정 시간 약0.0002초 →0.0444초. P2 100 Job은12908→12841로 개선 폭이 다르다. P1 500 Job NEH27097→삽입탐색27060; SA는 같은 조건에서 개선하지 못했다. 실제 손익 개선을 의미하지 않는다.
- 참고 CSV, as-of **2026-11-04 18:00 KST**, 토요일 origin12개(08-08~10-24), 다음 주 예측. 앞6주 validation에서 선택, 뒤6주 test는 보고만 한다. P1 휴장0은 주 지표에서 제외한다.

| 참고 test MAE | Naive | WMA3 recursive | 기술 RSI | LightGBM |
|---|---:|---:|---:|---:|
| P1, 거래일26건 | 15000.00 | 15042.20 | 13069.47 | 17065.14 |
| P2, 42일 | 1569.60 | 1900.79 | 2288.79 | 1538.57 |

validation 추천은 P1 기술 RSI / P2 Naive였다. P2 LightGBM의 test 값이 작다는 이유로 선택을 변경하지 않았다. WMA3/LightGBM이 항상 우세하지 않다. MAE·RMSE·WAPE·Bias·방향 적중률·지평별/주간총량·시간은 각 모델 MD와 result.json에 모두 기록한다. 이 실험에는 CSV 공개시각과 과거 캘린더 vintage 가정이 있으므로 실전 백테스트 인증이 아니다.

전체 데모는 합성 시세·재고와 실제 처리시간표로 2026-11-05~12-04를 계산했다. 증분 손익은 가상의 선택 결과이며 실제 이익이 아니다. 원장 항등식 검증을 통과했지만 규칙 가정을 해소하지 않으므로 `live_ready=false`이다.

## 재개 후 최종 대조 (2026-11-04)

기존 코드와 중단 직전 변경 해시가 모두 일치했다. 재구현 없이 재현한 검증 오류만 수정했다: 규칙 근거의 잘못된 타입, 미등록 제품 생산, 종료 후 신규 주문, 큰 금액의 상대 오차 허용, 원장 항목별 합계 검사 누락. 대응 회귀 테스트5개를 추가했다.

[재개 검증 manifest](outputs/v2_review/manifest.json)에 audit·전체 데모·정규 JSON 예제·참고 백테스트·입력 누락 CLI 실행 결과를 기록했다. 정상 데모 손익·사용자 선택 및 참고 백테스트의 전체 지표·추천은 이전 결과와 정확히 같았다. 이번 변경은 검증 오류를 고친 것이며 예측·수익 성능 개선을 주장하지 않는다. 원본 입력 해시와 Python30개↔MD30개 대응을 확인했다. 이전 실험 로그는 보존했다.

## 출력·미확정 사항

실행별 고유 `outputs/RUN_ID/`에 저장하고 이전 결과를 덮어쓰지 않는다.

- `result.json`: 입력 해시·출처/환경/달력, 모든 후보·가정·손익·실패 사유, 선택/해제 이력, 재계산 기록, prove/강건성.
- `comparisons.csv`, `backtest.csv`, 필요 시 `market_exclusions.csv`: 비교·원시 예측/실측·제외 사유.
- `scenario_daily.csv`, `inventory_flow.csv`: 일별 원장과 자재/제품 재고 흐름.
- `scenario_instructions.csv`: **미확정/합성/가정 계획**. 조건을 모두 통과한 경우에만 `manual_instructions.csv`. `weekly_instructions.csv`도 동일 상태 라벨을 갖는다.

P2 준비비(200/400만원), 잔업 해석, 품절비(250/사례125), M2 긴급 고정비, 할인 함수·허용 범위, 비용 인식/이벤트 순서, 종료일 포함·회수 가치가 미확정이다. 안전재고 ratio/normal도 의미·분포를 검증해야 한다. [충돌 목록](<result/profit.md>)을 참고한다.

Coinbase 공개 BTC-USD API는 2026-11-01~03 **3/3일 조회 성공**했다. 이 3일의 결측률은0%이며 전체 역사·공개 지연·재배포권·호출 쿼터 검증은 아니다. 가정한 공개시각(UTC 봉끝+5분)과 게임 P2 원천 차이 때문에 항상 proxy로 저장한다. KRX 인증 시세 API 및 금융 외생 데이터는 미연동이다. Chronos-2/TimesFM2.5는 이번 베타 패스에서 실제 가중치 기본/공변량 추론을 검증했다. 현재 설치 버전과 실험 범위는 아래 기록을 따른다.

```bash
python -B -m unittest discover -s tests -v
```

현재32개 Python 파일의 공식·API·실험·제약은 [1:1 문서 대응표](<IOG.md>)에 연결되어 있다. 베타 독립 검토를 위한 [공통 평가 기록](<prove/benchmark.md>)를 남겼다.


## 베타 변수 선정 결과 — 독립 최종평가 아님 (2026-11-05)

고정 as-of2026-11-04 18:00KST, 공통12주 origin, 앞6주 후보 비교/뒤6주 채택 gate(둘 다 선정 자료). P1은XKRX 거래일, P2는매일이다. 제품마다24후보를 같은1024개 이하 원시 관측으로 비교했다. 아래 값은 참고CSV의 선정·채택 확인 구간에서 해당 기본 모델 대비 변화이며 실제 게임의 장기 수요/수익 성과를 뜻하지 않는다.

| 제품 | 모델 | 검증선정 변수 | test MAE 기준→후보 | MAE변화 | 베타 결정 |
|---|---|---|---:|---:|---|
| P1 | lightgbm | nasdaq | 16287.49 → 16382.99 | +0.59% | 기존 모델 유지 |
| P1 | chronos2 | fx | 17342.30 → 17252.51 | -0.52% | 채택 후보 등록 |
| P1 | timesfm | fx | 15042.68 → 13460.63 | -10.52% | 채택 후보 등록 |
| P2 | lightgbm | calendar,funding | 1491.34 → 1474.25 | -1.15% | 채택 후보 등록 |
| P2 | chronos2 | calendar | 1768.48 → 1717.11 | -2.90% | 채택 후보 등록 |
| P2 | timesfm | calendar,funding | 1578.72 → 2014.12 | +27.58% | 기존 모델 유지 |

채택된 변수는 P1 Chronos-2/TimesFM의 환율5관측 로그변화율, P2 LightGBM의 달력 주기4열+펀딩비, P2 Chronos-2의 달력 주기4열이다. WMA3은 외생변수 없이공식을 유지. 기술지표는 MACD/볼린저까지 비교했으나 P1기존RSI/P2기존trend를 유지한다. 기존 모델을 제거하거나 자동으로 사용자 선택을 바꾸지 않는다.

모든 지표가 좋아진 것은 아니다. P1TimesFM은 MAE10.52%감소/RMSE7.08%감소지만 origin방향 적중률61.54→53.85%였다. P1Chronos-2는 MAE0.52%감소지만 RMSE0.89%증가. P2LightGBM은 MAE1.15%감소지만 방향54.76→52.38%. 이 변화도 결과에 보존한다. Nasdaq 또는 펀딩이 항상 유용하다고 주장하지 않는다.

[최종 결과JSON](outputs/beta_features/final/result.json), [지평별/전체 지표CSV](outputs/beta_features/final/feature_metrics.csv), [원시 예측CSV](outputs/beta_features/final/feature_predictions.csv). 각 Python 대응 MD에 공식/API/공개지연/추론버전/채택·제외 근거를 기록했다. 과거 시세·외생변수 vintage 미인증 및 선정 구간 재사용 한계를 유지한다.

```bash
# 가중치 캐시 사용. XReg는 공식 timesfm[xreg] 의존성이 필요하다.
PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12
# 실패한 모델군만 같은 기준으로 재실행
PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --experiment-family timesfm --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12
# 실제 게임 장부의 계산 검증
python -B IOG.py --mode validate-game --as-of 2026-11-04T18:00:00+09:00
```

실제 제공 STATUS의11/1~11/4 원장은 매출275,101,500원/비용179,766,230원/이익95,335,270원 정확히 재현했다. 보고된 Makespan을 비용 입력으로 사용했으며 CUSTOM 순서 재계산/일별 실제수요는 검증한 것으로 표시하지 않는다.

베타 검증 환경: Python3.14.7, native LightGBM4.7.0, torch2.15.0, chronos-forecasting2.3.2, timesfm패키지3.0.2(모델2.5), XKRX4.13.2. TimesFM XReg의 격리 의존성은 jax/jaxlib0.12.0.1, scikit-learn1.9.1, joblib1.6.0, threadpoolctl3.7.0, ml_dtypes0.6.0, opt_einsum3.4.0, cloudpickle3.1.2이다. `/tmp/iog-beta-xreg`가 사라진 경우 별도 환경에 공식 `timesfm[xreg]` 의존성을 다시 설치한다.

2026-11-05 최종 베타 테스트: 전체 모델/XReg 환경 **89개 통과**, core 선택 의존성 환경 **89개 통과**, 실패0개. 실제 가중치 공변량 CLI와 실제 Ledger 재현도 재실행했다. [최종 검증 manifest](outputs/beta_features/manifest.json), [전체 테스트 로그](outputs/beta_features/tests_full.log), [core 테스트 로그](outputs/beta_features/tests_core.log).

## 선정 독립성 보완과 별도 구간 평가 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | chronos2+fx | 3 | 3839.1979→4197.0312 | 1.7171→1.8772 | -3294.0104→-4197.0312 | 66.6667→66.6667 | MAE,WAPE,|Bias| |
| P1 | timesfm+fx | 3 | 3300.9896→2793.3177 | 1.4764→1.2493 | 379.8542→-1145.6510 | 66.6667→66.6667 | |Bias| |
| P2 | lightgbm+calendar,funding | 4 | 658.1478→536.4419 | 0.8508→0.6934 | 204.0937→23.3481 | 50.0000→75.0000 | 없음 |
| P2 | chronos2+calendar | 4 | 709.0234→730.2695 | 0.9165→0.9440 | 379.9922→406.6094 | 50.0000→50.0000 | MAE,WAPE,|Bias| |

기존 채택 변수/모델은 유지한다. 새 구간에서 Chronos-2는 P1/P2 모두 MAE·WAPE·|Bias|가 악화됐다. P1TimesFM은 MAE가 감소해도 |Bias|가 커졌다. P2LightGBM은 이 짧은 구간에서 MAE·WAPE·편향·방향이 개선됐다. 표본3/4건의 결과를 일반적인 성능 개선이나 최종 인증으로 주장하지 않는다.

가정 시각 기준39,975회 조회 위반0회다. 실제 최초 공개시각·과거 빈티지가 없어 당시 이용 가능했던 동일 값인지 완전히 확인하지 못했다. 환율12일 지연과 펀딩비 정산+5분은 연구 가정으로 유지한다. 설정 시각 통과와 실제 정보 가용성 인증을 구분한다.

[보완 검증 manifest](outputs/beta_holdout_audit/manifest.json), [전체 비교 CSV](outputs/beta_holdout_audit/metric_comparison.csv), [동결 계획](outputs/beta_holdout_audit/frozen_plan.json), [가용 시각 추적](outputs/beta_holdout_audit/availability_audit.json). 24개 실험 전체를 재실행하지 않고14개 동결/기준 경로만 계산했다.


## 자동 입력 구간 최적화 베타 검증 (2026-11-05)

기존 모델·채택 변수를 보존하고 과거 전용 nested Walk-forward로 문맥 길이를 선택하는 기능을 추가했다. `--auto-context`는 실험용 명시 옵션이며 후보별 MAE/WAPE/RMSE/Bias/방향 점수와 선택 이유를 표시한다. 기본값은 전 모델 1024 관측을 유지했다.

| 제품 | 모델 | 평가 MAE 개선 | 확인 MAE 개선 | 실험 시간(초) | 기본 채택 |
|---|---|---:|---:|---:|---|
| P1 | wma3.recursive | +0.00% | 평가 불완전 | 0.75 | 없음(1024 유지) |
| P1 | technical.rsi | +0.00% | 평가 불완전 | 0.74 | 없음(1024 유지) |
| P1 | lightgbm | +4.00% | 평가 불완전 | 7.06 | 없음(1024 유지) |
| P1 | chronos2+fx | +0.20% | 평가 불완전 | 24.37 | 없음(1024 유지) |
| P1 | timesfm+fx | -0.80% | 평가 불완전 | 59.52 | 없음(1024 유지) |
| P2 | wma3.recursive | +0.00% | +0.00% | 1.17 | 없음(1024 유지) |
| P2 | technical.trend | +0.00% | +0.00% | 1.25 | 없음(1024 유지) |
| P2 | lightgbm+calendar,funding | -12.55% | -0.43% | 10.54 | 없음(1024 유지) |
| P2 | chronos2+calendar | +0.00% | +0.48% | 35.41 | 없음(1024 유지) |
| P2 | timesfm | +0.00% | +0.00% | 59.26 | 없음(1024 유지) |

개선률의 양수는 MAE 감소, 음수는 악화이다. P1 LightGBM 평가 MAE는 4.00% 감소했지만 주별 안정성 gate를 통과하지 못했다. P1 확인은 고정 주의 참조 데이터 결측으로 미집계했다. 평가 날짜를 바꾸지 않았으며 모든 모델의 최종 채택 gate가 실패했다. 기존 선정/11월1~4일 홀드아웃 점수는 최적화에 사용하지 않았다. 후향적 참조자료 실험이고 가격·외생변수 공개 빈티지가 미인증이므로 실전 수요 개선 성과로 표시하지 않는다. 실제 실행 200.07초/768개 고유 후보 경로, 전체 테스트 101개 통과.

```bash
PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py \
  --mode optimize-context --reference-research \
  --exogenous-file outputs/beta_features/exogenous.json \
  --as-of 2026-11-05T12:00:00+09:00 --output-root outputs/context_optimization
```

[검증 결과](outputs/context_optimization/final/summary.md) · [후보 점수](outputs/context_optimization/final/context_scores.csv) · [전체 지표](outputs/context_optimization/final/phase_metrics.csv) · [테스트 로그](outputs/context_optimization/all_tests_final.log).


## 수요예측 동결·생산관리 검증 (2026-11-05)

수요예측 베타 구현을 동결했다. 기존 한계는 유지하며 생산관리 진행 조건으로 사용하지 않는다. 수요예측 Python은 변경하지 않았다.

7개 생산 모듈의 기존 알고리즘을 실제 20공정 표와 11/01~04 게임 기록으로 검증했다. 9개 순서 전략의 72행 비교 및 4개 로트×9개 순서의 36개 양제품 장부를 실행했다. 고정 자재·발주에서 18개 로트 조합이 feasible이고 cycle3/weekly 18개는 material_shortage로 제외했다.

생산량 고정 시 NEH 계열 생산비는 143,000,000원으로 FCFS보다 15,800,000원 낮지만 실제 CUSTOM 기록보다 2,400,000원 높았다. 로트 비교의 daily:NEH/LS/SA/GA/ILS 모의 순이익은 99,084,270원으로 동률이다. 관측 판매량을 고정 작업부하로 쓴 조건부 모의 결과이므로 실제 게임 개선이나 미래 최적 정책으로 표시하지 않는다. 원래 장부 순이익 95,335,270원은 정확히 재현했다.

동적 로트가 셋업비 설정을 참조하지 않던 키 오류만 수정했다. 현재 실제 셋업비에서는 결과 변화가 없으며 기존 손익 엔진/다른 생산 알고리즘은 유지했다. 전체 테스트 108개 통과, 실제 생산 CLI 비교 21.65초.

```bash
python -B IOG.py --mode validate-production --interactive
```

비교 후 제품별 선택 및 전체 손익 재계산을 지원한다. [실제 검증 결과](outputs/production_validation/summary.md)에 순서별/로트별 성능, 원본과 매뉴얼 예시의 차이, 미검증 항목을 기록했다.


## 재고관리 4개 모듈 실제 게임 입력 검증 (2026-11-05)

수요예측·생산관리 Python은 동결을 유지했다. 실제 11/04 기말재고와 11/05~07의 고정 생산·입고 계획으로 MRP, EOQ/ROP, Safety Stock, Dynamic Lot을 실행했다. 저장된 WMA3 출력과 과거 검증잔차를 재사용했고 새 예측·학습·생산 최적화는 수행하지 않았다.

| 전략 | 실행 | 추가 입고 요청 | 원자재 유지비 | 완제품 유지비 | 최종 모의 순이익 |
|---|---|---:|---:|---:|---:|
| lfl.none | 가능 | 0 | 2,000,000 | 10,583,610 | 42,495,590 |
| lfl.ratio | 불가(안전재고 납기) | 7,167 | 순위 제외 | 순위 제외 | 순위 제외 |
| lfl.normal | 불가(안전재고 납기) | 37,958 | 순위 제외 | 순위 제외 | 순위 제외 |
| eoq.none | 가능 | 0 | 2,000,000 | 10,583,610 | 42,495,590 |
| eoq.ratio | 불가(안전재고 납기) | 69,124 | 순위 제외 | 순위 제외 | 순위 제외 |
| eoq.normal | 불가(안전재고 납기) | 159,077 | 순위 제외 | 순위 제외 | 순위 제외 |
| ww.none | 가능 | 0 | 2,000,000 | 10,583,610 | 42,495,590 |
| ww.ratio | 불가(안전재고 납기) | 7,167 | 순위 제외 | 순위 제외 | 순위 제외 |
| ww.normal | 불가(안전재고 납기) | 37,958 | 순위 제외 | 순위 제외 | 순위 제외 |

무안전재고는 추가 순소요가 없어 3개 전략이 동률이다. 5%/정규근사 안전재고 조합 6개는 M1 11/06 납기 불가로 선택에서 제외했다. 원자재 때문에 차질을 빚는 생산은 없고, 고정 생산/참조 예측에서 P1 판매 미충족 8,687개가 별도로 발생한다. 기말 잔량은 M1=0/M2=306,000/M3=148,000/P1=0/P2=125,993개다.

이익은 3일 증분 모의값이다. 실제 미래 CUSTOM 순서가 없어 공통 NEH를 가정했고 예정 입고·기존 입고일 비용 인식을 적용했다. 실제 게임 이익이나 새 비용 개선 성과로 표시하지 않는다. 4개 재고 알고리즘의 수정 필요 오류는 발견되지 않았다. 실행 불가 표시·선택 및 경계 검증을 보완했고, 근거 없는 EOQ 70% 절감/정규근사 95% 보장 문구를 정정했다. 전체 테스트 116개, 재고 전용 8개 통과. 발주 최적화 함수는 다음 단계로 남겼다.

```bash
python -B IOG.py --mode validate-inventory --interactive
```

[전략별 결과와 한계](outputs/inventory_validation/summary.md) · [실제 CLI](outputs/inventory_validation/final_cli.log) · [전체 테스트](outputs/inventory_validation/all_tests.log).


## 자재발주 검증 완료·할인 단계 인계 (2026-11-05)

수요예측·생산·재고 코드는 동결을 유지하고 기존 normal_emergency/MILP/DP를 검증했다. 현재11/05~07 재고 조건은 추가 발주가 없어 일반/혼합/MILP 모두 총비용151,555,360원·모의 이익42,495,590원으로 동률이다. 현재 확정 발주는 보존했다.

과거 M1 결정을 전체 제공 생산계획11/01~07로 재계산하면 최소815,000개가 필요하고 MILP/WW는 실제 원래 주문과 같은10/31발주→11/03입고815,000개1회를 택했다. LFL 단순4회발주보다 모의 비용1,715,000원 감소했지만 실제 원래 게임 주문보다 개선된 결과가 아니다. 11/04 잔량430,000개는11/05~06 생산에 필요하므로 불필요 재고로 오판하지 않았다.

실제 HiGHS status0/gap0 양수 사례3개 및 M2 규칙 fixture2개를 실행했고 기존 DP3개도 일치했다. Solver 미실행0소요의 허위 optimal 표시, 종료 밖 Net 무시, 종료 후 신규 입고의 실행 가능 판정을 수정했다. AUTO와 생산 변경 전략은 동일 입력 비교에서 제외했다. 전체127개/발주 전용11개 테스트 통과.

```bash
python -B IOG.py --mode validate-ordering --interactive
```

발주 선택은 할인/Endgame 기준 계산으로 전달된다. 발주 단계 검증 당시에는 저장 예측 기간 부족으로 실제12/04 전체 Endgame이 미검증이었다. 후속 전체기간 검증은 아래 최종 통합 결과를 참조한다. M2 urgent 고정비는 실제 수취 장부가 없어 현재 설정 가정으로 남겼다. [전략별 비용·발주·손익·할인 인계](outputs/ordering_validation/summary.md) · [최종 CLI](outputs/ordering_validation/final_cli.log) · [전체 테스트](outputs/ordering_validation/all_tests.log).


## 할인 최적화 검증·Endgame 인계 (2026-11-05)

수요·생산·재고·발주 모듈은 동결을 유지하고 기존 정책과 최신 연결 시세로11/05~12/04 기본 계획을 다시 계산했다. 기본 미래 증분 이익은340,456,960원이며11/06 적용 추천은 **P1/P2 모두0%**, 추천Δ는0이다.

| 전략 / 반응 가정 | 적용일 | P1 할인 | P2 할인 | 적용일 ΔProfit | 전체 기간 순이익 | 전체 ΔProfit | 추천 |
|---|---|---:|---:|---:|---:|---:|---|
| 무할인 기본 계획 | 2026-11-06 | 0% | 0% | 0 | 340,456,960 | 0 | 예 |
| 최선 발견안 / 선형 εP1=2, εP2=2 | 2026-11-06 | 0% | 10% | 2,620,350 | 341,308,230 | 851,270 | 아니오 |
| 같은 할인 / 수요 무반응 | 2026-11-06 | 0% | 10% | -2,697,135 | 337,759,825 | -2,697,135 | 아니오 |

소수 할인율을 SciPy DE의 joint/P1/P2 축으로 실제 탐색했다(67회,69쌍/139대안). 최선 발견안은 기존 P2 10% seed와 같았으며 전역 최적성은 미입증이다. 재조정은 기존 생산·재고·발주 함수와 단일 비용 시뮬레이터를 재사용했다. 할인 이력이 없어 모든 반응은 가정이고 CUSTOM 순서에도 NEH proxy가 포함되므로 실제 이익 증가를 주장하지 않는다.

다음날만 할인하고12/04까지 모든 비용/재고/판매 영향을 계산한다.0% 기본 계획 보존, 음수Δ 추천 방지, 일별 STATUS 변경 및20시 이후 미갱신 감지, 사용자 명시 선택과 Endgame keep 갱신을 확인했다. 전체143개/할인 전용16개 테스트 통과. 기본계획·할인평가45.28초(후속 전달·저장 제외, 탐색/위험9.11초). 미래 이익 보장이나 Endgame 최적화 검증 완료를 뜻하지 않는다.

```bash
python -B IOG.py --mode validate-discount --interactive
```

[결과·수정 오류·Endgame 인계](outputs/discount_validation/summary.md) · [실제 CLI](outputs/discount_validation/final_cli.log) · [전체 테스트](outputs/discount_validation/all_tests.log).

## 최종 통합 및 Endgame 검증 (2026-11-05)

전체156개 테스트 통과. 인자 없는 직접 실행에서 실제 모델9개씩(Chronos-2/TimesFM 가중치 포함), 생산36개씩, 재고9개, 발주4개를 비교했다. 원본의 예정 CUSTOM 순서4건이 없어 발주 단계에서 실행 불가로 종료했으며 **원본만의 6단계 성공/실전 완료로 판정하지 않는다**.

명시적 NEH 가정 상태에서는 전체6단계와 사용자 발주 선택 변경 후 할인·Endgame 재계산을 실행했다. 기본 모의 이익340,456,960원→발주 선택 변경412,992,960원이었다. 별도 Endgame 정책52쌍/고유 발주문제10개를 실행한 추천안은417,632,960원(기준 대비+77,176,000원)이다. 발주 고정비95,000,000원 감소−자재 유지비19,824,000원 증가+노무2,000,000원 감소에 따른 모의 개선이며 실현 성과가 아니다. 기존 고정생산/재고 입력의 조건부 DP 인증과 공동 전역 최적성 미입증을 구분했다.

관측 장부275,101,500−179,766,230=95,335,270원 재현 및 원본/동결 Python 해시 보존을 유지했다. 종료12/04까지30일(P1 거래일22+휴장0수요8, P2 매일30일)을 공유했다. 최종 미리보기는 당일 결정/다음날 할인/전체 미래 계획/기존 확정 기록을 구분하며, 가정 상태에서 실전 확정 파일을 생성하지 않는다. 당시 미연동이었던 채택 공변량 프로필의 무인자 자동 적용은 아래 후속 작업에서 연결했다. 최종 종료 자산 규칙·실제 미래 수요/할인 반응·GPU 및 새 환경 설치는 미검증이다.

[최종 판정·실제 실행·Sol 인계](outputs/final_integration/summary.md) · [156개 전체 테스트](outputs/final_integration/all_tests.log) · [실제 무인자 CLI](outputs/final_integration/noargs_cli.log) · [최종 출력/재계산 검사](outputs/final_integration/manifest.json) · [Endgame 전략별 결과](outputs/endgame_validation/summary.md).


## 실전 차단 요인 후속 결과 (2026-11-05)

기존 채택 공변량을 무인자 실행에 자동 연결했다. 기본 모델9개를 보존하고 P1 FX2개/P2 달력·펀딩2개를 추가하여 제품별11개를 비교한다. 이전 선정 보고서/공변량 캐시와12주 점수를 재사용하며 변수 재선정·백테스트 재실행·모델 재설계를 하지 않는다. 과거 선정 점수는 새 성과로 표시하지 않고 실행 실패 후보를 추천에서 제외한다. 기존156개+신규6개=162개 테스트 통과.

원본 CUSTOM4건의 실제 순서는 기존 파일에도 없었다. 제공된 요약 표에는 순서 컬럼 자체가 없고, 기존 결과의 순서는 모두 NEH 가정이었다. 발주 차단을 실제 실행 불가 확정으로 오인하지 않도록 입력 부족으로 표시하며 원본을 임의 대체하지 않는다. 당시 Python의 TimesFM+FX는 JAX/scikit-learn 누락으로 불가했고 설치도 자동 승인 검토에서 거부됐다. 후속 사용자 허용으로 아래 v1.0 준비 작업에서 이 환경 문제를 해결했다. 종료 정산은 미확인 가정으로 유지한다. **원본 기반 전체6단계/최종 게임 입력 확정은 아직 불가하여 베타를 유지한다.**

[원인·실제 실행·미해결 항목](outputs/final_blockers/summary.md) · [전체 테스트](outputs/final_blockers/all_tests.log).


## 중단 복구 및 v1.0 준비 결과 (2026-11-05)

기존 구현과 검증을 이어받아 실제 실행 Python의 TimesFM xreg 누락 의존성을 해결했다. CPU JAX/jaxlib0.12.0.1·scikit-learn1.9.1 및 필요한 하위 의존성만 추가했고 기존 패키지 교체/제거는0건이다. TimesFM3.0.2/모델2.5 및 공식 가중치와 모든 알고리즘 Python을 보존했다. 기본 환경에서 `python IOG.py`를 인자 없이 실행해 TimesFM+FX와 기존 채택 공변량 경로를 확인했다. 기존12주 점수 및 Context1024 선정 결과를 재사용했으며 새 변수 실험/백테스트를 반복하지 않았다.

전체162개 테스트 통과(63.254초), pip check 통과. 원본4건의 CUSTOM 실제 Job 순서는 여전히 없으며 NEH로 대체하지 않았다. 현재 고정 생산량의 BOM/MRP는 계산 가능하지만 실제 Makespan·잔업·생산비·최종 손익의 통합 검증과 원본 기반 최종 게임 입력 확정은 불가하다. **v1.0 승격 없이 베타를 유지한다.** 과거 빈티지·미래 예측 정확도·할인 장기 검증은 한계로 남기며 이들만을 완료 차단 사유로 삼지 않는다.

[필수 조건별 판정·필요 CUSTOM 데이터](outputs/v1_readiness/summary.md) · [직접 실행](outputs/v1_readiness/noargs_cli.log) · [전체 테스트](outputs/v1_readiness/all_tests.log) · [환경 변경 내역](outputs/v1_readiness/package_changes.json).


## 최신 AUTO 팀 실제 실행 확인 (2026-11-06)

예정/실제 생산량·품절 장부·시스템 날짜와 마지막 실적 날짜를 분리했다. 현재 자료로 확정 순이익36,841,070원과243개 항목이 일치하며, SPT M1 동률 순서 범위에서9건 Makespan 일관성을 확인했다. 선택한 생산 순서 알고리즘은 수급 조정 후에도 유지된다. 최신 전체207개 테스트 및 실제 무인자6단계 선택·최종 입력 CSV/HTML 생성을 통과했다. [현재 실행 결과와 남은 한계](outputs/20261106T080428768397_b59cd955/validation_summary.md). 같은 예측에서 WW 무안전재고 순이익92,213,950원, 사용자 비율 목표 보충안89,781,190원은 모두 모의 결과이며 실현 수익/전역 최적 보장이 아니다.


## 안전재고 초기 부족 대응 (2026-11-06)

안전재고는 생산에 쓸 수 없는 강제 바닥재고가 아니라 보충할 운영 목표다. 현재 실제 자료로9개 재고 후보 모두 선택 가능하며, 사용자0.05 비율 전략을 선택해6단계·최종 CSV/HTML 생성과 전체207개 테스트를 통과했다. 선택전략 탭에서 최종 계획의 자재별 목표·미달 일수·부족량·회복일을 확인한다. 비율 목표와 정규분포 서비스 수준은 다르며, 정규근사는 SAFETY_SERVICE_LEVEL 생략 시0.95를 가정한다. 원본 교수님 설정·게임 데이터는 변경하지 않았다. 목표를 채우는 비용과 예상 순이익을 함께 비교하므로 수익 증가를 보장하지 않는다.
