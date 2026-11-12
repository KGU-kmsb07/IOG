# IOG 3.3 (Turnaround Edition)

`IOG.py`는 산업 최적화 대회(IOG) 및 SCM 의사결정을 위한 통합 엔지니어링 시스템입니다.  
**수요예측 → 자재 MRP → MILP 발주 → 20대 기계 Flow Shop 스케줄링 → 가격할인 → Endgame 청산 → 턴어라운드(Turnaround DSS)**의 전 과정을 완전 자동화하여 최적 실행 지시서와 인터랙티브 감사 리포트를 발행합니다.

---

## 🗺️ IOG 3.3 전체 프로그램 실행 전개도 (Program Execution Flowchart)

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
        D_RAW["📥 게임 장부 원장 (status_raw.txt)<br/>• 일자별 시작 재고 및 기확정 주문/생산 실적<br/>• 계정 누적 손익 및 거래 원장"]:::inputStyle
        D_RULE["📜 게임 운영 규칙 (IOG_program_setting.txt)<br/>• 품절비 Cu=250원, 보관비 Co=30원<br/>• 리드타임: M1(3일), M2(8일/2일), M3(5일)"]:::inputStyle
        D_TIME["⚙️ 설비 가공시간표 (ProcessingTimeTable.zip)<br/>• 20대 기계 작업 처리시간 행렬"]:::inputStyle
        D_MACRO["📈 외부 거시 금융 지표<br/>• FX(원/달러), SOX(반도체), IXIC, BTC, VIX"]:::inputStyle
    end

    %% 2. 선행 운영 설정
    subgraph S_POLICY ["2. 선행 운영 파라미터 확정 (Upfront Policy Setup)"]
        P_LOOK["Lookback 분석 기간 (3~24개월 선택)"]:::controlStyle
        P_SS["Newsvendor 안전재고 정책 (CR=89.3%, Z=1.24)"]:::controlStyle
        P_URG["M2 긴급 조달 허용 여부 (납기 리스크 방어)"]:::controlStyle
        P_END["Endgame 잔존재고 청산 전략 사전 설정"]:::controlStyle
    end

    %% 3. Stage 1: AI 수요예측
    subgraph S_STAGE1 ["3. [Stage 1] 파운데이션 AI 시계열 수요예측"]
        F_MODEL["파운데이션 시계열 모델 앙상블<br/>• Google TimesFM 2.5<br/>• Amazon Chronos-Bolt<br/>• LightGBM 예측 엔진"]:::stageStyle
        F_MOMENTUM["거시 금융 모멘텀 tanh 동적 보정<br/>• 환율·주가·변동성 추세 반영"]:::stageStyle
        F_DEMAND["P1(삼성전자) & P2(비트코인)<br/>일자별 확정 수요 예측치 도출"]:::stageStyle
    end

    %% 4. Stage 2: MRP 및 안전재고
    subgraph S_STAGE2 ["4. [Stage 2] BOM 전개 및 자재 재고관리"]
        M_BOM["1차 BOM 소요량 전개<br/>• M1 = 1·P1<br/>• M2 = 2·P1 + 2·P2 (공용자재)<br/>• M3 = 1·P2"]:::stageStyle
        M_POOL["M2 Risk Pooling 분산 절감 효과 적용"]:::stageStyle
        M_LOT["4대 로트사이징 모델 경쟁 평가<br/>• L4L / EOQ / POQ / Wagner-Whitin"]:::stageStyle
        M_BALANCE["MRP 5대 대차대조표 (GR·SR·OH·PR·PO) 1차 시뮬레이션"]:::stageStyle
    end

    %% 5. Stage 3: MILP 발주 최적화
    subgraph S_STAGE3 ["5. [Stage 3] 혼합정수계획법(MILP) 조달 최적화"]
        O_MILP["Scipy HiGHS 혼합정수선형계획법(MILP)<br/>• 리드타임 역산(Offsetting) 및 최소비용 목적함수"]:::stageStyle
        O_PLAN["최적 발주 스케줄 확정<br/>• 정규(Normal) vs 긴급(Urgent) 조달 믹스"]:::stageStyle
    end

    %% 6. Stage 4: 20대 기계 Flow Shop 스케줄링
    subgraph S_STAGE4 ["6. [Stage 4] 20대 기계 Flow Shop 생산 스케줄링"]
        SCH_META["4대 메타휴리스틱 순서 탐색<br/>• NEH / ILS / SA / SPT"]:::stageStyle
        SCH_MAKE["Makespan 단축 및 70시간 초과 노무비 최소화"]:::stageStyle
        SCH_COORD["🔄 수급 동기화 & 피드백 (inventory.coordinated)<br/>• 생산 확정 후 안전재고 유지 상태로 자재 재계산<br/>• 결품 발생 시 lot_sizing.repair_plan() 자동 시프트"]:::feedbackStyle
    end

    %% 7. Stage 5 & 6: 할인 및 Endgame
    subgraph S_STAGE56 ["7. [Stage 5 & 6] 프로모션 할인 및 Endgame 청산"]
        D_DISC["가격 탄력성 기반 할인 일정 최적화"]:::stageStyle
        D_END["Endgame D-8 잔존재고 청산<br/>• 잔존가치 v=0원 폐기 손실 방어<br/>• Option A(이익극대) vs Option B(재고 0)"]:::stageStyle
        BASE_PLAN["🏁 [일반 최적화 기본 플랜(Base Plan)] 완성"]:::stageStyle
    end

    %% 8. Stage 7: 턴어라운드 의사결정지원 엔진
    subgraph S_TURNAROUND ["8. [Stage 7] SCM 동적 턴어라운드 엔진 (Turnaround DSS)"]
        TA_DIAG["📊 SCM 수리 진단<br/>• CR = 89.3% → Z* = 1.242<br/>• 목표 안전쿠션 SS* 계산 (SS* = Z* × σ × √L)<br/>• 창고 재고 대조 → 결손 갭(Deficit Gap) 측정"]:::turnaroundStyle
        TA_MENU{"❓ 사용자 턴어라운드 가동 선택<br/>1. P1 신속복원 (추천)<br/>2. P2 신속복원<br/>3. P1 & P2 동시 복원<br/>4. 턴어라운드 미적용"}:::decisionStyle
        
        TA_RUN["⚙️ 턴어라운드 재연산 파이프라인 가동<br/>• 일별 결손 갭(Deficit Gap) 기반 일일 증량(+@ Jobs)<br/>• 목표 쿠션 확보 시 0 Jobs 자가 수렴 (Self-Tapering)<br/>• 20대 기계 Flow Shop 재스케줄링 (Makespan 재계산)<br/>• BOM 연동 MRP 5대 대차대조표 (GR·SR·OH·PR·PO) 자재 건전성 동시 검증<br/>• 0.00% 가격할인 동결 & BEP(손익분기점) 돌파 궤적 도출"]:::turnaroundStyle
        TA_SKIP["일반 최적화 플랜 단독 채택"]:::stageStyle
    end

    %% 9. 최종 출력 및 리포팅
    subgraph S_OUTPUT ["9. 최종 출력 및 듀얼 리포팅 (Publishing & Reports)"]
        OUT_DUAL["📊 [턴어라운드 가동 시 듀얼 보고서]<br/>• manual_instructions_(일반).html / .csv<br/>• manual_instructions_(턴어라운드).html / .csv<br/>• weekly_instructions_(턴어라운드).csv (토요일 입력용)<br/>• 터미널: MRP 5대 대차대조표(OH) 및 오차대조표 출력"]:::outputStyle
        OUT_SINGLE["📄 [일반 모드 단독 보고서]<br/>• manual_instructions.html / .csv"]:::outputStyle
        OUT_BROWSER["🌐 웹 브라우저 자동 팝업 (manual_instructions.html)"]:::outputStyle
    end

    %% 파이프라인 흐름 연결
    D_RAW --> P_LOOK
    D_RULE --> P_SS
    D_TIME --> P_URG
    D_MACRO --> P_END

    P_LOOK --> F_MODEL
    P_SS --> F_MODEL
    P_URG --> F_MODEL
    P_END --> F_MODEL

    F_MODEL --> F_MOMENTUM
    F_MOMENTUM --> F_DEMAND

    F_DEMAND --> M_BOM
    M_BOM --> M_POOL
    M_POOL --> M_LOT
    M_LOT --> M_BALANCE

    M_BALANCE --> O_MILP
    O_MILP --> O_PLAN

    O_PLAN --> SCH_META
    SCH_META --> SCH_MAKE
    SCH_MAKE --> SCH_COORD

    SCH_COORD --> D_DISC
    D_DISC --> D_END
    D_END --> BASE_PLAN

    BASE_PLAN --> TA_DIAG
    TA_DIAG --> TA_MENU

    TA_MENU -- "선택 1~3 (복원 가동)" --> TA_RUN
    TA_MENU -- "선택 4 (미적용)" --> TA_SKIP

    TA_RUN --> OUT_DUAL
    TA_SKIP --> OUT_SINGLE

    OUT_DUAL --> OUT_BROWSER
    OUT_SINGLE --> OUT_BROWSER
```

---

## 🚀 빠른 시작

```bash
# 1. 의존 패키지 설치
pip install -r requirements.txt

# 2. IOG 3.3 실행 (대화형 모드)
python3 -B IOG.py

# 3. 단위 테스트 검증 (14개 항목)
python3 -m unittest tests/test_turnaround.py tests/test_manual_report.py
```

