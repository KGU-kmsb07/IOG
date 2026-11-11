# IOG 3.2

`IOG.py`에서 수요예측 → 재고 확인·자재발주 → 생산계획 → 할인 → Endgame → 최종 IOG 입력값을 실행한다. 


```mermaid
flowchart TD
    %% 노드 스타일
    classDef inputStyle fill:#e0f2fe,stroke:#0284c7,stroke-width:2px,color:#0369a1;
    classDef controlStyle fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e;
    classDef stageStyle fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534;
    classDef feedbackStyle fill:#fff1f2,stroke:#e11d48,stroke-width:2px,color:#9f1239;
    classDef outputStyle fill:#f3e8ff,stroke:#9333ea,stroke-width:2px,color:#6b21a8;

    %% 1. 입력
    INPUT["📥 입력 데이터<br/>• 게임 장부 (status_raw.txt)<br/>• 외부 금융 지표 (FX, 나스닥, 반도체, BTC, VIX)<br/>• 20대 기계 작업 처리시간표"]:::inputStyle

    %% 2. 선행 설정
    CONTROL["⚙️ 선행 운영 정책 확정<br/>• 안전재고: NewsVendor CR 적용 여부<br/>• 긴급발주: M2 2일 조달 허용 여부<br/>• Endgame: 종료 8일 전 청산 모드"]:::controlStyle

    %% 3. 파이프라인 6단계
    S1["[Stage 1] AI 수요예측<br/>• TimesFM 2.5 / Chronos-Bolt / LightGBM<br/>• 외부 금융변수 모멘텀 tanh 동적 보정"]:::stageStyle
    
    S2["[Stage 2] MRP 전개 및 안전재고<br/>• BOM 전개 (M1, M2, M3) 5대표 도출<br/>• NewsVendor 안전재고 버퍼 (Z=1.24)<br/>• M2 공용자재 Risk Pooling 분산 절감<br/>• 4대 로트사이징 (L4L, EOQ, POQ, WW)"]:::stageStyle
    
    S3["[Stage 3] 자재 발주 최적화<br/>• MILP (Scipy HiGHS 혼합정수계획법)<br/>• 납기/비용 최소화 일반·긴급 발주"]:::stageStyle
    
    S4["[Stage 4] 생산 스케줄링<br/>• 20대 설비 Flowshop Makespan 최소화<br/>• 4대 휴리스틱 (NEH, ILS, SA, SPT)<br/>• 70시간 기준 정규/초과 노무비 최적화"]:::stageStyle

    COORD["🔄 수급 동기화 & 피드백 (inventory.coordinated)<br/>• 생산 확정 후 안전재고 버퍼 유지 상태로 자재 재계산<br/>• 자재 결품 시 lot_sizing.repair_plan() 자동 시프트"]:::feedbackStyle

    S5["[Stage 5] 수요 반응형 할인 최적화<br/>• 가격 탄력성 기반 프로모션 일정 탐색<br/>• 할인 시 추가 이익 vs 노무/자재비 비교"]:::stageStyle
    
    S6["[Stage 6] Endgame 2-Way 청산 최적화<br/>• 잔존가치 v=0원 폐기 손실 방어<br/>• Option A (기대이익 극대화) vs Option B (재고 0 소진)"]:::stageStyle

    %% 4. 최종 출력
    OUTPUT["📊 최종 검증 및 실행 지시서<br/>• manual_instructions.csv (게임 입력용 지시서)<br/>• manual_instructions.html (화이트박스 감사 리포트)<br/>• result.json (전체 비교 분석 데이터)"]:::outputStyle

    %% 연결선
    INPUT --> CONTROL
    CONTROL --> S1
    S1 --> S2
    S2 --> S3
    S3 --> S4
    S4 --> COORD
    COORD --> S5
    S5 --> S6
    S6 --> OUTPUT
```