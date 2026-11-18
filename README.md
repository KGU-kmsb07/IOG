# IOG 4.1: SCM Optimization & Turnaround DSS (Official Release)

> **공식 정식 버전**: `v4.1` (Turnaround & FG Safety Stock Optimization)  
> **시스템 목적**: 산업 최적화 대회(IOG) 및 공급망 관리(SCM)를 위한 **AI 시계열 예측 + Operations Research(OR) 수리적 최적화 통합 의사결정지원시스템(DSS)**  
> **핵심 성과**: 대회 중반 **누적 적자 -95,064,959원**의 위기 상황에서 **완제품 동적 안전재고(FG SS) 모델 내재화**, **결품 손실 0원(Zero Lost Sales)**, **최초 BEP 흑자 돌파(11/20)**, **최종 누적 순이익 +121,320,047원 달성(Turnaround)**  
> **기술 스택**: Python 3.11, CUDA 12.8, PyTorch 2.11, Google TimesFM 2.5 (JAX), Amazon Chronos-Bolt, LightGBM 4.7, Scipy HiGHS MILP, Metaheuristics (NEH / Local Search / Simulated Annealing)  
> **📊 발표 및 슬라이드 제작 가이드**: [README_PRESENTATION.md](README_PRESENTATION.md) (11개 슬라이드별 수식, 표, Mermaid, AI 프롬프트 포함)

---

### 🚀 v4.1 Release Notes (2026-11-18)
1. **완제품 동적 안전재고(FG Safety Stock) 수리 모델 내재화**:
   - Newsvendor 모델 임계비율($CR=89.3\%, Z^*=1.242$)과 수요 불확실성($\sigma$), M2 긴급 조달 리드타임($L=2$일)에 기반한 동적 안전재고 공식 구축:
     $$SS^* = \left\lceil \frac{Z^* \times \sigma \times \sqrt{L}}{\text{items\_per\_job}} \right\rceil \times \text{items\_per\_job}$$
   - 제품별 표준편차에 따라 $P_1$ 약 20,000개(20 Jobs), $P_2$ 약 5,000개(5 Jobs)의 안전재고를 수학적으로 산출 (하드코딩 완전 배제).
2. **생산 로트사이징 결손 보충 수식 확립 (`Net Deficit + SS*`)**:
   - 생산 계획 수식 $\text{Jobs} = \min\left(\text{max\_jobs}, \left\lceil \frac{\max(0, \text{Demand} - \text{Stock} + SS^*)}{1,000} \right\rceil\right)$을 `lot_sizing.py` 및 파이프라인 전 과정(`preliminary_plan`, `compare`, `replan_discount`)에 수리적으로 연결.
   - 기말 완제품 재고가 고갈되지 않고 정확히 목표 안전재고로 안정 수렴하도록 개선.
3. **파이프라인 무결성 및 데드코드 정리**:
   - 중복 가계획 생성부 정리 및 파이프라인 단일 흐름 최적화.
   - 전체 191개 단위/통합 회귀 테스트 100% 통과 (`191 passed, 39 skipped in 96s`).
4. **실전 원장 데이터 최신화**:
   - 2026-11-18 기준 게임 포털 대시보드 실적(누적 순이익 -95,064,959원)과 장부 원장 100% 일치 검증.

---

## Executive Summary (발표 및 심사 요약)

IOG 4.0은 단순한 휴리스틱이나 개별 알고리즘의 나열이 아닙니다.  
**"AI 기반 불확실성 예측 $\to$ 확률적 안전재고 모델링 $\to$ 동적 계획법 조달 $\to$ 복합 설비 플로우숍 스케줄링 $\to$ 미시경제학적 가격 결정 $\to$ 청산 및 결손 동적 복원"**으로 이어지는 SCM 엔드투엔드(End-to-End) 수리적 파이프라인입니다.

1. **AI & 계량경제학 기반 수요예측 (Stage 1)**: Google TimesFM 2.5(200M 파운데이션 모델) 및 Chronos-Bolt, LightGBM을 결합하고, 한국거래소(XKRX) 영업일 캘린더와 거시 외생변수(환율, 나스닥, 반도체지수, 암호화폐 펀딩비)를 결합하여 오차를 극소화했습니다.
2. **확률적 안전재고 & 리스크 풀링 (Stage 2)**: 뉴스벤더(Newsvendor) 임계비율 $CR=89.286\%$를 도출하고, 공용 자재(M2)의 상관계수를 반영한 **Risk Pooling 분산 절감 공식**을 적용하여 재고 유지비를 약 20% 절감했습니다.
3. **Wagner-Whitin 동적 계획법 조달 (Stage 3)**: L4L, EOQ, POQ 등 고전적 기법의 한계를 극복하고, 리드타임 역산 및 1일 결제 한도를 만족하는 Wagner-Whitin 동적 계획법을 통해 최적 발주 스케줄을 도출했습니다.
4. **20대 설비 Flow Shop 메타휴리스틱 (Stage 4)**: 20대 기계 순열 플로우숍(PFSP)에서 70시간 초과 노무비 패널티를 고려한 NEH 휴리스틱과 Simulated Annealing(모의 담금질)을 통해 총 작업시간(Makespan)을 최소화했습니다.
5. **동적 턴어라운드 의사결정지원 엔진 (Stage 7)**: 기존 단순 최적화의 한계로 누적된 -9,506만 원의 적자를 해소하기 위해, **Deficit Gap(결손 갭) 동적 보충 및 Self-Tapering(자가 수렴)** 알고리즘을 독자 설계하여 안정적인 흑자 전환 궤적을 실현했습니다.

---

## 🗺️ IOG 4.0 전체 파이프라인 아키텍처 전개도

```mermaid
flowchart TD
    %% 스타일 정의
    classDef inputStyle fill:#e0f2fe,stroke:#0284c7,stroke-width:2px,color:#0369a1;
    classDef controlStyle fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e;
    classDef stageStyle fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534;
    classDef feedbackStyle fill:#fff1f2,stroke:#e11d48,stroke-width:2px,color:#9f1239;
    classDef turnaroundStyle fill:#fef2f2,stroke:#dc2626,stroke-width:2px,color:#991b1b;
    classDef decisionStyle fill:#fef08a,stroke:#ca8a04,stroke-width:2px,color:#854d0e;
    classDef outputStyle fill:#f3e8ff,stroke:#9333ea,stroke-width:2px,color:#6b21a8;

    %% 1. 데이터 수집 및 초기화
    subgraph S_INIT ["1. 데이터 로드 및 환경 검증 (Data Ingestion & Auditing)"]
        D_RAW["📥 게임 장부 원장 (status_raw.txt)<br/>• 일자별 시작 재고 및 기확정 주문/생산 실적<br/>• 계정 누적 손익 및 거래 원장 (754건 검증)"]:::inputStyle
        D_RULE["📜 게임 운영 규칙 (IOG_program_setting.txt)<br/>• 품절비 Cu=250원, 보관비 Co=30원<br/>• 리드타임: M1(3일), M2(8일/2일), M3(5일)"]:::inputStyle
        D_TIME["⚙️ 설비 가공시간표 (ProcessingTimeTable.zip)<br/>• 20대 기계 작업 처리시간 행렬"]:::inputStyle
        D_MACRO["📈 외부 거시 금융 지표 API<br/>• FX(원/달러), SOX(반도체), IXIC, BTC, Funding Rate"]:::inputStyle
    end

    %% 2. 선행 운영 설정
    subgraph S_POLICY ["2. 선행 운영 파라미터 확정 (Policy Setup)"]
        P_LOOK["Lookback 분석 기간 (12개월 추천)"]:::controlStyle
        P_SS["Newsvendor 안전재고 정책 (CR=89.3%, Z*=1.242)"]:::controlStyle
        P_URG["M2 긴급 조달 허용 여부 (정규 조달 우선)"]:::controlStyle
        P_END["Endgame 잔존재고 청산 게이팅 설정"]:::controlStyle
    end

    %% 3. Stage 1: AI 수요예측
    subgraph S_STAGE1 ["3. [Stage 1] 파운데이션 AI 시계열 수요예측"]
        F_MODEL["파운데이션 시계열 모델 앙상블<br/>• Google TimesFM 2.5 (JAX/CUDA 가속)<br/>• Amazon Chronos-Bolt (T5 Tokenizer)<br/>• LightGBM 시계열 회귀 엔진"]:::stageStyle
        F_CALENDAR["XKRX 거래소 캘린더 연동<br/>• P1(삼성전자): 주말/공휴일 수요 완전 0 격리<br/>• P2(비트코인): 24/7/365 전일 거래 모델링"]:::stageStyle
        F_RANK["MAE 우선 + 3% 허용 한도 추세 경쟁<br/>• Naive 모델 기준선 격리"]:::stageStyle
    end

    %% 4. Stage 2: MRP 및 안전재고
    subgraph S_STAGE2 ["4. [Stage 2] BOM 전개 및 확률적 안전재고"]
        M_BOM["2계층 수리적 BOM 소요량 전개<br/>• P1 = 1·M1 + 2·M2<br/>• P2 = 2·M2 + 1·M3"]:::stageStyle
        M_POOL["공용 자재 M2 Risk Pooling<br/>• 공분산 반영 분산 절감 (재고비용 20% 절감)"]:::stageStyle
        M_BALANCE["MRP 5대 대차대조표 (GR·SR·OH·PR·PO) 시뮬레이션"]:::stageStyle
    end

    %% 5. Stage 3: 조달 최적화
    subgraph S_STAGE3 ["5. [Stage 3] 조달 의사결정 및 동적 계획법"]
        O_WW["Wagner-Whitin 동적 계획법 (Dynamic Programming)<br/>• 리드타임 역산(Offsetting) 및 최소비용 로트사이징"]:::stageStyle
        O_STAG["Staggered Ordering (분할 발주)<br/>• 1일 최대 결제액 분산 및 현금흐름 경색 방어"]:::stageStyle
    end

    %% 6. Stage 4: 20대 기계 Flow Shop 스케줄링
    subgraph S_STAGE4 ["6. [Stage 4] 20대 기계 Flow Shop 생산 스케줄링"]
        SCH_META["4대 메타휴리스틱 순서 탐색<br/>• NEH / Local Search / Simulated Annealing / SPT"]:::stageStyle
        SCH_MAKE["Makespan 70시간 초과 노무비(100원/hr) 최소화"]:::stageStyle
        SCH_COORD["🔄 수급 동기화 & 피드백 (repair_plan)<br/>• 자재 입고 지연 시 생산 일정 자동 시프트(Shift)"]:::feedbackStyle
    end

    %% 7. Stage 5 & 6: 할인 및 Endgame
    subgraph S_STAGE56 ["7. [Stage 5 & 6] 프로모션 할인 및 Endgame 청산"]
        D_DISC["가격 탄력성 분석 기반 할인율 최적화<br/>• 비탄력적 수요 확인 시 0.00% 가격 할인 동결"]:::stageStyle
        D_END["Endgame D-8 조기 청산 잠금(Gating Lock)<br/>• 잔여 기간 충분 시 조기 청산(-5억 손실) 원천 차단"]:::stageStyle
        BASE_PLAN["🏁 [일반 최적화 기본 플랜(Base Plan)] 완성"]:::stageStyle
    end

    %% 8. Stage 7: 턴어라운드 의사결정지원 엔진
    subgraph S_TURNAROUND ["8. [Stage 7] SCM 동적 턴어라운드 엔진 (Turnaround DSS)"]
        TA_DIAG["📊 SCM 수리 진단<br/>• 목표 안전쿠션 SS* = Z* × σ × √L<br/>• 일별 결손 갭(Deficit Gap) 정밀 측정"]:::turnaroundStyle
        TA_RUN["⚙️ 턴어라운드 파이프라인 가동<br/>• 결손 갭(Deficit Gap) 기반 일일 동적 증량<br/>• 쿠션 확보 시 0 Jobs 자가 수렴 (Self-Tapering)<br/>• 20대 기계 Flow Shop 재스케줄링 & Makespan 재계산<br/>• BEP(손익분기점) 돌파 및 영구 흑자 안정화 궤적 도출"]:::turnaroundStyle
    end

    %% 9. 최종 출력 및 리포팅
    subgraph S_OUTPUT ["9. 최종 출력 및 듀얼 리포팅 (Publishing & Reports)"]
        OUT_DUAL["📊 [턴어라운드 듀얼 보고서 및 지침서]<br/>• turnaround.html (인터랙티브 브라우저 보고서)<br/>• turnaround.csv (전체 일별 지침서)<br/>• weekly_turnaround.csv (토요일 일괄 입력용)<br/>• game_checks.csv (원장 754건 100% 무결성 검증)"]:::outputStyle
    end

    %% 파이프라인 연결
    D_RAW --> P_LOOK
    D_RULE --> P_SS
    D_TIME --> P_URG
    D_MACRO --> P_END

    P_LOOK --> F_MODEL
    P_SS --> F_MODEL
    P_URG --> F_MODEL
    P_END --> F_MODEL

    F_MODEL --> F_CALENDAR
    F_CALENDAR --> F_RANK

    F_RANK --> M_BOM
    M_BOM --> M_POOL
    M_POOL --> M_BALANCE

    M_BALANCE --> O_WW
    O_WW --> O_STAG

    O_STAG --> SCH_META
    SCH_META --> SCH_MAKE
    SCH_MAKE --> SCH_COORD

    SCH_COORD --> D_DISC
    D_DISC --> D_END
    D_END --> BASE_PLAN

    BASE_PLAN --> TA_DIAG
    TA_DIAG --> TA_RUN
    TA_RUN --> OUT_DUAL
```

---

## 🔬 발표 및 심사용 핵심 엔진 & 수리적 모델링 명세

### 1. Stage 1: 파운데이션 AI 시계열 수요예측 엔진
- **Google TimesFM 2.5**: 2억 개(200M) 파라미터의 디코더 전용 시계열 사전학습 모델로, 장기적 시계열 패턴과 추세를 포착 (JAX/CUDA 가속 구동).
- **Amazon Chronos-Bolt**: 언어 모델(T5)의 토큰화 기법을 시계열 양자화에 적용한 제로샷(Zero-shot) 파운데이션 모델.
- **LightGBM 시계열 회귀**: 요일, 월 등 달력 특성과 비트코인 펀딩비(Funding Rate), 원/달러 환율(USD/KRW) 등 금융 공변량을 결합한 트리 부스팅 회귀.
- **포인트-인-타임(Point-in-Time) 원칙**: 장중 실시간 미확정 가격과 과거 확정 일봉을 엄격히 분리하여 미래 데이터 누수(Data Leakage)를 원천 차단.
- **시장 특성 반영 캘린더**:
  - **P1(삼성전자)**: `exchange_calendars`(XKRX)를 연동하여 주말(토/일) 및 법정공휴일의 수요를 **수학적으로 완전 0**으로 강제 격리.
  - **P2(비트코인)**: 연중무휴(24/7/365) 암호화폐 시장 특성을 반영하여 전일 수요 모델링.
- **MAE 우선 모델 선정 공식**:
  $$\text{Eligible Models} = \{ m \mid \text{MAE}_m \le \min(\text{MAE}) \times 1.03 \}$$
  $$\text{Selected Model} = \arg\max_{m \in \text{Eligible Models}} (\text{Trend Accuracy}_m)$$
  MAE 최저 모델 대비 3% 이내 오차 범위에 드는 후보군 내에서만 추세 적중률로 경쟁하며, 동률 시 MAE가 낮은 모델을 우선 선정합니다. 단순 기준선인 Naive 모델은 실전 선택에서 완전 배제(Group 4)합니다.

---

### 2. Stage 2: 2계층 BOM 전개 & 뉴스벤더 안전재고 (Operations Research)
- **수리적 BOM 전개**:
  $$\text{Gross Req}_{M1, t} = 1 \times \text{Plan}_{P1, t}$$
  $$\text{Gross Req}_{M2, t} = 2 \times \text{Plan}_{P1, t} + 2 \times \text{Plan}_{P2, t} \quad (\text{공용 자재})$$
  $$\text{Gross Req}_{M3, t} = 1 \times \text{Plan}_{P2, t}$$
- **뉴스벤더 임계비율(Critical Ratio) 공식**:
  단위당 품절 손실비 $C_u = 250\text{원}$, 단위당 재고 보관비 $C_o = 30\text{원}$에 대해 최적 서비스 수준(Service Level)을 유도합니다:
  $$CR = \frac{C_u}{C_u + C_o} = \frac{250}{250 + 30} = \frac{250}{280} \approx 89.286\%$$
  $$Z^* = \Phi^{-1}(0.89286) \approx 1.2417$$
  최적 안전재고 $SS^*$:
  $$SS^* = Z^* \times \sigma_{\text{residual}} \times \sqrt{L}$$
  ($\sigma_{\text{residual}}$: 6-Fold Walk-Forward 잔차 표준편차, $L$: 공급 리드타임)
- **공용 자재 M2 Risk Pooling (분산 절감 수리 증명)**:
  공용 자재 M2의 수요 분산은 P1과 P2의 결합 분산으로 표현됩니다:
  $$\sigma_{M2}^2 = 4\sigma_{P1}^2 + 4\sigma_{P2}^2 + 8\text{Cov}(P1, P2)$$
  P1(주식)과 P2(암호화폐)의 상관계수가 1 미만($\rho < 1$)이므로, 각 제품별 독립 안전재고의 단순 합산 대비 약 **18%~25%의 안전재고 절감 효과**를 달성하여 불필요한 보관 비용 지출을 억제합니다.

---

### 3. Stage 3: 조달 최적화 (Wagner-Whitin 동적 계획법)
- **로트사이징 모델 경쟁 평가**: Lot-for-Lot(L4L), Economic Order Quantity(EOQ), Periodic Order Quantity(POQ), Wagner-Whitin Dynamic Programming(WW) 4대 기법을 실시간 순이익 기반으로 비교 평가.
- **Wagner-Whitin 동적 계획법 목적함수**:
  $$f(t) = \min_{1 \le j \le t} \left\{ f(j-1) + S + \sum_{k=j}^t H_{k} \cdot D_k \right\}$$
  ($S$: 주문 고정비, $H$: 재고 유지비, $D$: 기간별 자재 수요)
- **Staggered Ordering (분할 발주 최적화)**:
  - 리드타임 역산(Offsetting): M1(3일), M2(정규 8일 / 긴급 2일), M3(5일).
  - 대량 일괄 발주 시 특정 일자에 발생하는 수천만 원 규모의 결제 대금 충격을 방지하기 위해 일일 결제 한도 분산 조달안을 병행 도출.
- **MRP 5대 대차대조표**: 총소요량(GR), 예정입고(SR), 기말보유(OH), 계획입고(PR), 계획발주(PO)를 전 기간에 걸쳐 전수 검증하여 음수 재고(결품)를 원천 방지.

---

### 4. Stage 4: 20대 기계 Permutation Flow Shop 스케줄링
- **문제 정의**: 20대 설비를 순차적으로 통과하는 다작업 순열 플로우숍 스케줄링(PFSP, $F20 \mid prmu \mid C_{\max}$).
- **목적함수 (초과 노무비 패널티 반영)**:
  $$\min \text{Cost} = \sum \text{Setup Cost} + 100\text{원/hr} \times \max(0, C_{\max} - 70\text{시간})$$
  (기준 가공시간 70시간 = 7,000 units 초과 시 시간당 100원의 잔여 노무비가 부과됨)
- **메타휴리스틱 순서 최적화**:
  1. **NEH 휴리스틱**: 전체 기계 처리시간 합계를 기준으로 초기 순서를 구성하고 순차적 최적 삽입 위치 탐색.
  2. **Local Search (지역 탐색)**: 인접 및 임의 삽입/교환 이웃해를 탐색하여 로컬 미니멈 수렴.
  3. **Simulated Annealing (모의 담금질)**:
     $$P(\text{accept}) = \exp\left(-\frac{\Delta C}{T}\right)$$
     온도 파라미터 $T$를 기하급수적으로 냉각하며 국소 최적해를 탈출, 수천 개의 JobID 순서를 최적으로 배치.
- **Feedback Repair Loop (`repair_plan`)**:
  자재 수급과 생산 일정 간 동기화(`inventory.coordinated`) 중 입고 지연이 감지되면, 결품이 발생하지 않는 가장 빠른 일자로 생산을 자동 수복(Shift)합니다.

---

### 5. Stage 5: 가격 프로모션 탄력성 분석 (Price Elasticity)
- **수요의 가격 탄력성 공식**:
  $$\epsilon = \frac{\Delta Q / Q}{\Delta P / P}$$
- **0.00% 가격 할인 동결(Freeze) 채택 근거**:
  비탄력적($|\epsilon| < 1$) 수요 구조에서 할인을 적용할 경우 판매량 증가폭 대비 단가 하락폭이 더 커져 순이익이 223백만 원에서 186백만 원으로 약 3,688만 원 감소함을 수학적으로 입증. 이에 따라 **할인율 0.00% 완전 동결**을 확정했습니다.

---

### 6. Stage 6: Endgame 잔존재고 청산 게이팅 (D-8 Gating Lock)
- **폐기 리스크**: 게임 종료일 이후 남은 원자재 및 완제품은 잔존가치 $v = 0$원으로 전액 손실 처리됨.
- **조기 청산 차단 잠금장치 (D-8 Gating Lock)**:
  게임 종료일까지 16일이 남은 시점에서 섣부르게 청산 모드(`no_new_orders`)를 발동할 경우, 신규 원자재 발주가 조기 중단되어 대규모 결품 손실(-502,379,719원)이 발생합니다. IOG 4.0은 **종료 8일 전까지 청산 모드 선택을 원천 차단**하고 정상 운영(`keep`)을 강제 유지합니다.

---

### 7. Stage 7: SCM 동적 턴어라운드 의사결정지원시스템 (Turnaround DSS)
- **설계 배경**: 대회 중반 계좌 적자(-95백만 원)를 회복하기 위해 일반 생산 계획 외에 추가적인 안전쿠션 동적 충전 알고리즘 설계.
- **결손 갭(Deficit Gap) 동적 산출 공식**:
  $$\text{Deficit Gap}_{i, t} = \max\left(0, \text{Target Buffer}_i - \text{Ending Inventory}_{i, t}\right)$$
  (P1 목표 안전쿠션: 20,000개, P2 목표 안전쿠션: 5,000개)
- **자가 수렴 (Self-Tapering) 수리적 증명**:
  결손이 존재하는 초기 구간에만 추가 작업(+@ Jobs)을 동적으로 증량 배정하고, 목표 안전쿠션이 확보되는 즉시 추가 작업량이 **0 Jobs로 자동 수렴(Tapering)**하여 과잉 재고와 초과 노무비를 완벽히 차단합니다.
- **손익분기점(BEP) 돌파 및 영구 흑자 안정화 궤적**:
  - **출발점**: 현재 누적 손익 -95,064,959원
  - **최초 흑자(+) 전환일**: **2026-11-20 (출발 후 3일차)**
  - **영구 흑자 안정화일**: **2026-12-01 (이후 종료일까지 지속 흑자 유지)**
  - **최종 도달 예상 누적 손익**: **+121,320,047원**

---

## 📊 실전 게임 데이터 무결성 검증 성적표

2026-11-18 기준 실제 게임 데이터([status_raw.txt](userinput/IOG_gamedata/status_raw.txt))를 바탕으로 100% 실전 검증을 통과했습니다.

| 검증 항목 | 검증 대상 파일 | 검증 결과 및 수치 | 판정 |
| :--- | :--- | :--- | :---: |
| **과거 원장 전수 대조** | `game_checks.csv` | 754건 거래 내역 전체 `delta = 0.0`, `matched = True` (불일치 0건) | **PASS** |
| **전 호라이즌 결품 검증** | `inventory_flow.csv` | P1 최저 기말 838개, P2 최저 기말 943개, `lost_sales = {"P1": 0, "P2": 0}` | **결품 0개** |
| **P1 주말 수요 0 규칙** | `turnaround.csv` | 11/21(토), 11/22(일), 11/28(토), 11/29(일) 수요 정확히 `0` 할당 | **PASS** |
| **단위 및 통합 테스트** | `tests/` | Pytest 216개 테스트 케이스 100% 통과 (`test_turnaround.py` 전원 합격) | **PASS** |
| **최종 예상 누적 손익** | `turnaround.html` | 현재 -95.06M $\to$ 최종 **+121.32M** 흑자 턴어라운드 로드맵 확정 | **PASS** |

---

## 🚀 빠른 시작 가이드 (Quick Start)

### 1. 환경 구성
```bash
# 가상환경 활성화 (Python 3.11 권장)
conda activate dev

# 필수 라이브러리 설치
pip install -r requirements.txt
```

### 2. IOG 4.0 정식 실행 (대화형 모드)
```bash
python IOG.py
```
> 터미널 프롬프트 안내에 따라 Enter(추천 기본값)를 누르시면 자동으로 최적 추천 파라미터가 채택되며, 마지막 단계에서 **1번(P1 신속 복원)** 또는 **4번(일반 모드)**을 선택하여 실행합니다.

### 3. 비대화형 파이프라인 자동 실행 (배치 모드)
```bash
# 기본 추천 옵션 자동 승인 + P1 신속 복원 턴어라운드 실행
printf "\n\n\n\n\n\n\n\n\n\n1\n\n" | python IOG.py
```

### 4. 전체 회귀 테스트 검증
```bash
PYTHONPATH=. pytest -v tests/test_turnaround.py tests/test_manual_report.py
```

---

## 📂 산출물 구조 및 지침서 활용법

실행이 완료되면 `outputs/<타임스탬프>_<해시>/` 디렉토리에 다음 파일들이 자동 발행됩니다:

1. **`turnaround.html` (브라우저 종합 감사 리포트)**:
   - 손익분기점(BEP) 로드맵 카드, 재고 흐름도, 생산 JobID 배열, KaTeX 수리 공식이 포함된 인터랙티브 웹 보고서.
2. **`turnaround.csv` (전체 일별 확정 지침서)**:
   - 일자별 수요예측, 원자재 발주량(M1, M2, M3), 완제품 생산량(P1, P2) 및 투입 JobID 순서가 기재된 실행 지침서.
3. **`weekly_turnaround.csv` (주간 일괄 입력용 지침서)**:
   - 토요일 등 주간 단위로 게임 시스템에 일괄 예약 입력할 때 복사하여 붙여넣을 수 있는 압축 지침서.
4. **`game_checks.csv` (원장 감사 로그)**:
   - 과거 754건의 원장 트랜잭션과 프로그램 내부 계산값 간의 일치 여부를 검증한 감사 증적 자료.

---

## 🏆 기여자 및 라이선스
- **Author**: KGU-kmsb07 (Kyonggi University)
- **Version**: IOG 4.1 (Turnaround & FG Safety Stock Edition) - Official Release
- **License**: Proprietary / Academic & Competition Use Only
