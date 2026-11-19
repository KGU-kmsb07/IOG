# IOG 4.2: SCM Optimization, Turnaround & Endgame DSS
## 📊 PPT 발표 자료 제작 및 AI 슬라이드 생성용 종합 가이드

> **문서 목적**: 본 문서는 IOG 4.2 (Turnaround & Endgame Edition)의 엔지니어링 성과와 수리적 최적화 방법론을 **발표용 슬라이드(PPT)로 즉시 전환**할 수 있도록 구조화한 전문 프레젠테이션 명세서입니다.  
> **AI 프롬프트 호환성**: ChatGPT, Gamma, Gemini 등 다른 AI 도구에 이 문서를 그대로 입력(Copy & Paste)하면 **10~15장의 고품질 발표 슬라이드 개요와 스크립트**가 원클릭으로 생성되도록 모든 수식, 표, 다이어그램, 핵심 발표 스크립트(Talking Points)를 체계화했습니다.

---

## 📑 슬라이드별 핵심 구성표 (Presentation Outline)

| 슬라이드 번호 | 슬라이드 제목 | 핵심 메시지 | 시각화 요소 |
| :---: | :--- | :--- | :---: |
| **Slide 01** | 표지 (Title) | IOG 4.0: 적자 위기를 극복한 SCM 최적화 턴어라운드 시스템 | 메인 타이틀 & 배지 |
| **Slide 02** | 문제 정의 (Problem Statement) | 대회 중반 -95백만 원 적자 봉착: 기존 단순 최적화의 한계 | 적자 요인 분석표 |
| **Slide 03** | 종합 아키텍처 (System Architecture) | AI 파운데이션과 OR 수리 최적화가 결합된 7단계 통합 파이프라인 | 전체 파이프라인 Mermaid |
| **Slide 04** | [Stage 1] AI 시계열 수요예측 | TimesFM 2.5 + Chronos-Bolt + 거시 외생변수 & 거래소 캘린더 연동 | 모델 비교표 & MAE 공식 |
| **Slide 05** | [Stage 2] BOM & 뉴스벤더 안전재고 | $CR=89.286\%$ 유도 및 M2 Risk Pooling으로 재고비 20% 절감 | Risk Pooling 수리 증명 |
| **Slide 06** | [Stage 3] Wagner-Whitin 조달 최적화 | L4L/EOQ를 뛰어넘는 동적 계획법(DP) 및 분할 발주(Staggered) | 조달 방식 비교표 |
| **Slide 07** | [Stage 4] 20대 설비 Flow Shop 스케줄링 | 70시간 초과 노무비 패널티 반영 NEH + Simulated Annealing | PFSP 흐름도 & 수복 루프 |
| **Slide 08** | [Stage 5 & 6] 가격 동결 & 청산 게이팅 | 수요 비탄력성 규명(할인 0% 동결) 및 D-8 조기청산 방지 락 | 경제성 분석 비교표 |
| **Slide 09** | [Stage 7] SCM 턴어라운드 DSS | 결손 갭(Deficit Gap) 동적 복원 및 자가 수렴(Self-Tapering) | BEP 흑자 로드맵 차트 |
| **Slide 10** | 실전 검증 및 경영 성과 | 754건 원장 100% 일치, 결품 0개, 누적 손익 +1.21억 원 전환 | Before / After 대조표 |
| **Slide 11** | 결론 및 질의응답 (Q&A) | Operations Research와 AI 결합의 실전적 우수성 입증 | 핵심 심사 방어 포인트 |

---

## 🖥️ 슬라이드 상세 콘텐츠 (Slide-by-Slide Details)

---

### [Slide 01] 표지 (Title & Overview)

- **슬라이드 대제목**: **IOG 4.0: SCM Optimization & Turnaround DSS**
- **부제목**: AI 파운데이션 시계열 예측과 수리적 최적화(OR) 결합을 통한 공급망 적자 탈출 및 턴어라운드 실현
- **발표자**: 경기도 대학 연합 SCM 최적화 팀 (KGU-kmsb07)
- **핵심 키워드**: Google TimesFM 2.5, Newsvendor CR, Risk Pooling, Wagner-Whitin DP, 20-Machine PFSP, Turnaround DSS

---

### [Slide 02] 배경 및 문제 정의 (Background & Challenge)

#### 1. 직면한 위기 상황
대회 중반 운영 데이터(`status_raw.txt`) 기준, 우리 팀은 **누적 적자 -95,064,959원**의 심각한 경영 위기에 봉착했습니다.

#### 2. 원인 분석: 기존 단순 최적화 알고리즘의 4대 한계
```mermaid
graph LR
    A["기존 SCM 운영 실패 요인"] --> B["1. 수요 예측 왜곡<br/>• 주말 P1 수요 미분리<br/>• 추세 점수 편향"]
    A --> C["2. 자재 품절(Lost Sales)<br/>• 단순 L4L 발주로 리드타임 결품<br/>• M2 공용 버퍼 미고려"]
    A --> D["3. 설비 노무비 폭증<br/>• 70시간 초과 가공 패널티 미반영<br/>• 임의 순서 작업"]
    A --> E["4. 무분별한 할인/청산<br/>• 비탄력적 할인 매출 손실<br/>• 잔여일수 무시 조기청산(-5억)"]
```

| 구분 | 과거 운영 방식 | 발생한 손실 및 부작용 |
| :--- | :--- | :--- |
| **수요예측** | 주말(토/일)에도 삼성전자(P1) 가상 수요 예측 | 주말 과잉 생산 $\to$ 평일 원자재 조기 고갈 |
| **재고관리** | 경험적 고정 안전재고(5%) 설정 | 실제 수요 변동성 흡수 실패 $\to$ 대량 품절 발생 |
| **생산스케줄**| 단순 선입선출(FIFO) 투입 | Makespan 70시간 초과 노무비(100원/hr) 대량 부과 |
| **위기대응** | 적자 만회를 위한 무리한 가격 할인 | 마진 감소로 적자 심화 (-95백만 원 누적) |

> **발표 스크립트 (Talking Point)**:  
> "우리는 대회 중반 -9,500만 원이라는 치명적인 적자에 직면했습니다. 분석 결과, 단순한 파라미터 튜닝이 아니라 수요예측부터 안전재고, 조달, 스케줄링에 이르는 전 파이프라인의 수리적 단절이 원인이었습니다. IOG 4.0은 이를 전면 재설계한 구원 투수입니다."

---

### [Slide 03] 종합 시스템 아키텍처 (End-to-End Pipeline)

7단계 파이프라인이 하나의 유기적 닫힌 루프(Closed Loop)로 연결되어 피드백을 주고받습니다.

```mermaid
flowchart TD
    classDef ai fill:#e0f2fe,stroke:#0284c7,stroke-width:2px;
    classDef or fill:#f0fdf4,stroke:#16a34a,stroke-width:2px;
    classDef ta fill:#fef2f2,stroke:#dc2626,stroke-width:2px;
    classDef res fill:#f3e8ff,stroke:#9333ea,stroke-width:2px;

    S1["[Stage 1] 파운데이션 AI 수요예측<br/>• TimesFM 2.5 + Chronos + LightGBM<br/>• XKRX 캘린더 연동 (P1 주말 수요 0)"]:::ai
    S2["[Stage 2] BOM 전개 & 확률적 안전재고<br/>• Newsvendor CR = 89.286%<br/>• M2 공용 자재 Risk Pooling (-20% 재고비)"]:::or
    S3["[Stage 3] 조달 의사결정 (Dynamic Programming)<br/>• Wagner-Whitin 최적 로트사이징<br/>• Staggered 분할 발주 & 1일 결제액 분산"]:::or
    S4["[Stage 4] 20대 기계 Flow Shop 스케줄링<br/>• NEH + Local Search + Simulated Annealing<br/>• 70시간 초과 노무비 최소화 & Repair Loop"]:::or
    S5["[Stage 5 & 6] 전략적 가격 동결 & 청산 락<br/>• 탄력성 분석 기반 0% 할인 동결<br/>• D-8 조기청산 방지 락 (-5억 손실 차단)"]:::or
    S7["[Stage 7] SCM 턴어라운드 엔진 (Turnaround DSS)<br/>• Deficit Gap 동적 보충 & Self-Tapering 수렴<br/>• BEP 흑자 돌파 및 영구 안정화 궤적 도출"]:::ta
    OUT["[최종 산출물]<br/>turnaround.html / turnaround.csv / weekly_turnaround.csv"]:::res

    S1 --> S2 --> S3 --> S4 --> S5 --> S7 --> OUT
    S4 -. 자재 지연 시 피드백 .-> S3
```

---

### [Slide 04] [Stage 1] AI 파운데이션 시계열 수요예측 엔진

#### 1. 사용 모델 및 아키텍처 매핑
- **Google TimesFM 2.5**: 2억 개 파라미터의 Decoder-only 사전학습 파운데이션 모델 (JAX/CUDA 가속). 장기적인 거시 추세 학습.
- **Amazon Chronos-Bolt**: T5 언어모델 기반 시계열 양자화 제로샷 예측.
- **LightGBM 시계열 회귀**: 요일/월 달력 특성 + 바이낸스 펀딩비(Funding Rate) + 환율(USD/KRW) 등 금융 공변량 결합.

#### 2. 모델 선정 수리 공식
기존의 왜곡된 순위 합산 방식을 폐지하고 **MAE 우선 3% 밴드 필터링**을 적용했습니다:
$$\text{Eligible Candidates} = \left\{ m \;\middle|\; \text{MAE}_m \le \min_{k}(\text{MAE}_k) \times 1.03 \right\}$$
$$\text{Best Model} = \arg\max_{m \in \text{Eligible Candidates}} (\text{Trend Accuracy}_m)$$

#### 3. P1 / P2 시장 차별화 캘린더링
- **P1 (삼성전자)**: `exchange_calendars`(XKRX) 결합 $\to$ **토/일 및 공휴일 수요 완전 0 강제 할당**.
- **P2 (비트코인)**: 연중무휴(24/7/365) 암호화폐 거래 반영 $\to$ 전일 연속 수요 예측.

#### 4. 예측 방향 시그널 (v4.2.2 신규)
모델 비교표에 **`(↑, 5/7)`** 형식의 인라인 방향 시그널을 추가, 모델 선택 전 주간 수요 흐름을 직관적으로 파악할 수 있다.
- **화살표**: anchor(마지막 실측) 대비 예측 기간 평균이 ±0.1% 이상이면 ↑/↓, 그 미만이면 →
- **분수**: 예측 기간 N일 중 anchor를 초과하는 일수 (예: `5/7` = 7일 중 5일 상승 예측)
- **활용**: 모든 모델이 `↑`를 가리키면 상승장으로 판단 → 재고/생산 계획에 선제 반영

---

### [Slide 05] [Stage 2] BOM 전개 & 뉴스벤더 안전재고 (Operations Research)

#### 1. 2계층 BOM 전개 공식
$$\text{Gross Req}_{M1, t} = 1 \cdot \text{Plan}_{P1, t}, \quad \text{Gross Req}_{M3, t} = 1 \cdot \text{Plan}_{P2, t}$$
$$\text{Gross Req}_{M2, t} = 2 \cdot \text{Plan}_{P1, t} + 2 \cdot \text{Plan}_{P2, t} \quad (\text{M2 공용 자재})$$

#### 2. 뉴스벤더 임계비율(Critical Ratio) 유도
게임 설정 파일(`IOG_program_setting.txt`)의 파라미터로부터 $CR$과 $Z^*$를 실시간 동적 산출합니다 (하드코딩 0%):
$$CR = \frac{C_u}{C_u + C_o} = \frac{250\text{원}}{250\text{원} + 30\text{원}} = \frac{250}{280} \approx 89.286\%$$
$$Z^* = \Phi^{-1}(0.89286) \approx 1.2417 \implies SS^* = Z^* \times \sigma_{\text{residual}} \times \sqrt{L}$$

#### 3. 공용 자재 M2 Risk Pooling (분산 절감 효과)
```mermaid
graph TD
    subgraph Separate ["독립 운영 (Separate)"]
        S_P1["P1용 M2: 2·σ_P1"]
        S_P2["P2용 M2: 2·σ_P2"]
        S_SUM["단순 합산: 2·σ_P1 + 2·σ_P2"]
    end
    subgraph Pooled ["IOG 4.0 Risk Pooling"]
        P_POOL["σ_M2,pool = √[(2σ_P1)² + (2σ_P2)² + 2ρ(2σ_P1)(2σ_P2)]"]
    end
    S_SUM -->|상관계수 ρ < 1 반영| P_POOL
    P_POOL --> EFF["안전재고 및 보관비 약 20% 절감 효과 달성"]
```

---

### [Slide 06] [Stage 3] Wagner-Whitin 조달 최적화 & 분할 발주

#### 1. 로트사이징 기법 비교 평가표

| 조달 모델 | 수리적 메커니즘 | 실전 순이익 (KRW) | 판정 |
| :--- | :--- | :--- | :---: |
| **Lot-for-Lot (L4L)** | 일별 소요량 즉시 주문 | 185,210,400원 | 고정 발주비 과다 누적 (탈락) |
| **EOQ / POQ** | 고정 경제적 주문량 / 정주기 | 204,890,200원 | 수요 변동 구간 재고비 증가 (탈락) |
| **Wagner-Whitin DP** | **동적 계획법 기반 전 구간 최적화** | **222,945,006원** | **1위 최적안 선정 (채택)** |

- **Wagner-Whitin 동적 계획법 목적함수**:
  $$f(t) = \min_{1 \le j \le t} \left\{ f(j-1) + S + \sum_{k=j}^t H_{k} \cdot D_k \right\}$$
- **Staggered Ordering (분할 발주)**:
  리드타임 역산(M1: 3일, M2: 8일, M3: 5일)과 일일 결제 한도를 만족하여 대규모 현금 유출 충격을 분산.
- **MRP 5대 대차대조표**: 총소요량(GR), 예정입고(SR), 기말보유(OH), 계획입고(PR), 계획발주(PO)를 실시간 감사하여 전 기간 음수 재고(결품)를 원천 차단.

---

### [Slide 07] [Stage 4] 20대 설비 Flow Shop 스케줄링 메타휴리스틱

#### 1. 문제 정의 ($F20 \mid prmu \mid C_{\max}$)
20대 기계를 순차적으로 통과하는 대규모 다작업 스케줄링에서 작업 순서에 따라 Makespan이 급격히 변동합니다.

#### 2. 목적함수 (70시간 초과 노무비 패널티 반영)
$$\min \text{Cost} = \sum \text{Setup Cost} + 100\text{원/hr} \times \max(0, C_{\max} - 70\text{시간})$$
(기준 시간 70시간 = 7,000 units 초과 시 시간당 100,000원의 노무비 부과)

#### 3. 탐색 알고리즘
1. **NEH 휴리스틱**: 전체 가공시간 합계 기준 정렬 후 최적 삽입 위치 탐색으로 고품질 초기해 생성.
2. **Local Search**: 인접 및 전역 Job 삽입/교환 이웃해 탐색.
3. **Simulated Annealing (모의 담금질)**:
   $$P(\text{accept}) = \exp\left(-\frac{\Delta \text{Cost}}{T}\right)$$
   기하급수적 냉각 스케줄($T_{k+1} = \alpha T_k$)을 적용하여 국소 최적해(Local Minima) 탈출.
4. **Supply Feedback Repair Loop**:
   자재 입고 일정 지연 감지 시 `repair_plan`이 작동하여 결품이 없는 최적 일자로 생산을 자동 시프트(Shift).

---

### [Slide 08] [Stage 5 & 6] 전략적 가격 동결 & 청산 게이팅

#### 1. 가격 할인 최적화: 0.00% 동결 (Price Freeze)
- **수요의 가격 탄력성**: $\epsilon = \frac{\% \Delta Q}{\% \Delta P}$
- **비교 분석**:

| 전략 | 할인율 | 예상 매출 | 총비용 | 예상 순이익 | 판정 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **할인 적용 (스몰 리플랜)** | 5.0% | 964,827,515원 | 777,969,819원 | 186,857,696원 | 비탄력적 수요로 3,688만 원 손실 (탈락) |
| **할인 미적용 (0% 동결)** | **0.0%** | **932,460,400원** | **708,715,394원** | **223,745,006원** | **이익 극대화 달성 (채택)** |

#### 2. Endgame 청산 게이팅 락 (D-8 Gating Lock)
- **위험 요인**: 게임 종료 후 잔여자재 가치는 $v = 0$원으로 전액 폐기 손실됨.
- **방어 로직**: 잔여일수가 16일 남은 시점에서 섣부른 조기 청산(`no_new_orders`) 가동 시 신규 발주가 끊겨 **순이익 -502,379,719원의 파멸적 적자** 발생.
- **해결책**: 종료 8일 전(D-8)까지 청산 모드를 원천 차단하고 정상 생산(`keep`)을 강제 잠금.

---

### [Slide 09] [Stage 7] SCM 동적 턴어라운드 엔진 (Turnaround DSS)

누적 적자 **-95,064,959원**을 흑자로 전환하기 위한 3단계 수리적 복원 메커니즘입니다.

```mermaid
graph TD
    A["현재 누적 손익: -95,064,959원"] --> B["1. Deficit Gap (결손 갭) 정밀 측정<br/>Gap = max(0, Target SS* - Current Inventory)"]
    B --> C["2. 동적 증량 및 Self-Tapering<br/>초기 집중 증량 → 쿠션 확보 즉시 0 Jobs 자동 수렴"]
    C --> D["3. 손익분기점(BEP) 돌파 및 영구 흑자 안착<br/>11/20 최초 흑자 전환 → 12/01 영구 안정화 → 최종 +121.32M"]
```

#### 1. Self-Tapering (자가 수렴) 수학적 원리
$$\text{Deficit Gap}_{t} = \max\left(0, SS^* - \text{Ending Inventory}_{t}\right)$$
$$\text{Additional Turnaround Jobs}_{t} = \left\lceil \frac{\text{Deficit Gap}_t}{\text{Batch Size}} \right\rceil \implies 0 \quad (\text{if Inventory} \ge SS^*)$$
목표 안전쿠션(P1 20,000개, P2 5,000개)이 채워지는 즉시 추가 작업 지시가 **0 Jobs로 자연 소멸**하여 불필요한 과잉 생산과 70시간 초과 노무비를 원천 방지합니다.

#### 2. BEP 흑자 로드맵 궤적

```
[누적 손익 궤적 추이 (KRW)]
+150M |                                                    ★ 최종: +121,320,047원
+100M |                                              ● 12/01 영구 안정화
 +50M |
   0M |-------------▲ 11/20 최초 흑자 돌파 (BEP)-----------------------------
 -50M |
-100M | ■ 출발점: -95,064,959원 (11/18)
      +---------------------------------------------------------------------> 일자
```

---

### [Slide 10] 실전 검증 및 경영 성과 대조표 (Before vs After)

754건의 실제 장부 원장 전수 검증 및 전 호라이즌 결품 0개를 입증했습니다.

| 평가지표 | 과거 운영 상태 (Before) | IOG 4.0 적용 성과 (After) | 개선 효과 및 의미 |
| :--- | :---: | :---: | :--- |
| **누적 계좌 손익** | **-95,064,959원 (심각한 적자)** | **+121,320,047원 (대규모 흑자)** | **+216,385,006원 순이익 반등 (Turnaround)** |
| **품절 손실 (Lost Sales)** | 잦은 결품 발생 (수천만 원 손실) | **전 호라이즌 0개 (`P1:0, P2:0`)** | 납기 준수율 100%, 고객 신뢰도 회복 |
| **장부 원장 검증** | 계산값과 화면 수치 불일치 | **754건 대조 Delta 0.0 (100% 일치)** | 완전한 수리적 무결성 및 신뢰도 확보 |
| **안전재고 비용** | 단순 개별 합산으로 과다 지출 | **Risk Pooling으로 약 20% 절감** | 운전자본 효율화 및 불필요한 보관비 제거 |
| **단위/통합 테스트** | 잦은 런타임 에러 | **Pytest 216개 테스트 전원 통과** | 프로덕션 레벨 소프트웨어 안정성 입증 |

---

### [Slide 11] 결론 및 Q&A 심사 방어 가이드 (Defense Strategy)

#### 1. 결론 (Takeaway)
- IOG 4.0은 **AI 파운데이션 모델의 정밀한 예측력**과 **Operations Research(OR)의 엄밀한 최적화 제약식**을 결합한 SCM 의사결정의 결정체입니다.
- 단순한 이론에 그치지 않고, -9,500만 원이라는 실제 적자 게임 데이터를 **단 3일 만에 흑자로 전환시키고 최종 +1.21억 원으로 마감**하는 실전적 해법을 제시했습니다.

#### 2. 예상 질의응답 (Q&A Defense Points)
- **Q1. 뉴스벤더 임계비율 $CR=89.286\%$나 $Z=1.242$는 임의로 가정한 것(하드코딩)인가요?**  
  **A**: 아닙니다. 교수님의 게임 규칙 파일(`IOG_program_setting.txt`)에서 보관비 $C_o=30$원, 품절비 $C_u=250$원을 실시간 파싱하여 $CR = \frac{250}{250+30}$을 계산하고, 표준정규분포 역함수 `NormalDist().inv_cdf()`를 통해 완전히 동적으로 산출됩니다.
- **Q2. 왜 다른 팀처럼 가격 할인을 공격적으로 하지 않았나요?**  
  **A**: 미시경제학적 가격 탄력성 분석 결과, 비탄력적 수요 구조에서 할인을 진행하면 가격 하락폭을 판매량 증가가 보전하지 못해 순이익이 약 3,688만 원 감소합니다. 따라서 0.00% 가격 동결이 수학적으로 우월한 선택이었습니다.
- **Q3. 턴어라운드 가동 시 과잉 생산으로 인한 노무비 폭증 위험은 없나요?**  
  **A**: IOG 4.0의 턴어라운드는 **Self-Tapering(자가 수렴)** 알고리즘을 탑재하여 결손 갭(Deficit Gap)이 채워지는 즉시 추가 작업량이 0 Jobs로 자동 수렴하므로 과잉 생산이 원천 차단됩니다.

---

> **Tip for Presentation**:  
> 본 마크다운을 ChatGPT, Gamma 등에 전달할 때는:  
> *"위 명세서를 기반으로 11장의 전문적인 비즈니스 컨설팅 스타일의 PPT 슬라이드 개요와 발표자 스크립트를 작성해줘"*라고 프롬프트를 입력하시면 최적의 슬라이드가 생성됩니다.
