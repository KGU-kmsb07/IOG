# Lib_installer.py — Astra 1차 구현 기록 (2026-11-04)

대응 코드: [Lib_installer.py](Lib_installer.py)

## 역할·실제 상태

선택적 CPU/대형 모델 환경 점검·설치. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

공식 없음. importlib.metadata로 실제 설치 버전을 확인. 현재 기본 실행은 전체 누락 의존성을 자동 설치하며 --install은 지정한 그룹으로 범위를 제한한다. 아래 이전 기록보다 마지막 자동 설치 검증 항목을 우선한다.

## 입력·출력 및 호출

Python 환경, 기본 전체 설치/--install core|market|chronos|timesfm/--check → import 검사·버전 JSON·실패 종료코드. IOG.py가 호출하는 inspect()는 설치하지 않는다.

현재 공개/보조 진입점: `inspect`, `main`.

## 변수·API·가용 시점·채택 이유

외생변수/API 없음. core CPU 패키지는 테스트한 버전으로 고정. chronos 그룹은 패키지/가중치 미설치 상태를 별도 기록하며 자동 다운로드하지 않는다. 초기 TimesFM 패키지 지정은2.0.2였으며, 최종 통합에서 실제 실행한3.0.2로 정정했다. 가중치 모델 버전은2.5다. 설치한 사실과 추론 검증은 별개다.

## 실제 검증과 한계

Python 3.14.7 격리 환경에서 core 설치·LightGBM·XKRX·HiGHS 경로 실행. torch/Chronos/TimesFM은 미설치.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<tests/test_input_validation.py>)를 유지한다.

## 근거·의존성·재시도

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.

## 2026-11-05 최종 통합 점검 보완

`inspect()`는 설치 버전 및 실행 Python 외에 `torch.cuda.is_available()`로 CPU/NVIDIA CUDA를 탐지하고 가능하면 GPU 이름을 반환한다. 탐지 실패도 기록하며 새 패키지를 자동 설치하지 않는다. 현재 실제 환경은 Python3.14.7, torch2.15.0, Chronos2.3.2, TimesFM3.0.2(가중치2.5)이며 **CPU**다. 위 초기 미설치 기록은 당시의 과거 상태다. 현재 GPU 실추론은 검증하지 않았다. IOG.py가 시작 시 환경을 출력하며 최종 JSON에도 보존한다. 검사와 실제 모델 가중치 실행 결과는 구분한다.

기존 --install timesfm 그룹의2.0.2 핀을 실제 공식 가중치 추론에 사용한3.0.2로 정정했다. 현재 설치 metadata에 torch extra가 존재하는 것도 확인했다. 새 의존성을 추가하거나 설치를 수행하지 않았고, 새로운 환경의 전체 설치 재현은 미검증이다.

## v1.0 준비 환경 복구 (2026-11-05)

후속 사용자 요청에서 TimesFM xreg 누락 의존성의 최소 설치를 명시적으로 허용했다. 현재 실행 Python `python`에 이전 베타 실험 버전인 CPU JAX/jaxlib0.12.0.1 및 scikit-learn1.9.1을 설치했다. 하위 의존성 joblib1.6.0, cloudpickle3.1.2, ml_dtypes0.6.0, opt_einsum3.4.0, threadpoolctl3.7.0도 필요에 따라 추가됐다. 기존 패키지 교체/제거는0건이다. NumPy2.5.4/SciPy1.18.1/Torch2.15.0/TimesFM3.0.2/Chronos2.3.2를 제약 파일로 고정하여 전체 업그레이드를 방지했다.

기존 timesfm 설치 그룹에도 동일 CPU xreg 의존성을 포함하고 환경 출력에 jax/jaxlib/scikit-learn 버전을 추가했다. 공식 패키지의 xreg extra는 jax[cuda]를 요구하지만 기존 IOG 어댑터는 force_on_cpu=True를 사용하므로 CPU JAX만 추가했다. 실제 공식 xreg 모듈 import와 추론으로 이 경로를 확인했으며 CUDA 패키지를 추가하지 않았다. torch.cuda.is_available=False, JAX 장치 CpuDevice, 기본 Torch 스레드8이다.

실제 무인자 `python IOG.py`에서 TimesFM+FX가 available로 실행됐다. pip check는 No broken requirements found이며 전체162개 테스트가63.254초에 통과했다. 설치 계획/실제 패키지 차이/환경/직접 실행 증거는 `outputs/v1_readiness/`에 기록했다. 이전 작업의 설치 거부 기록은 당시 이력이며 이번 명시적 허용 후 정상 설치로 해결됐다. CUSTOM 데이터 누락과 모델 환경 문제를 혼동하지 않는다.


## 자동 설치 및 dev 실행환경 검증 (2026-11-05)

기본 python Lib_installer.py가 모든 그룹을 확인하고 누락/버전 불일치 항목만 현재 sys.executable -m pip로 설치한다. 이미 호환되는 버전은 KEEP으로 남기고 pip를 호출하지 않는다. core의 과거 Python3.14 전용 exact 핀은 호환 범위로 바꿔 dev의 NumPy2.4.6/Pandas3.0.6/SciPy1.17.1을 보존했다. Chronos2.3.2/TimesFM3.0.2(공식 모델2.5)는 고정했다. JAX0.12는 Python>=3.12이므로 JAX>=0.4.30,<=0.12.0.1 범위에서 현재 Python에 맞게 해석한다. dev Python3.11에는 CPU JAX/jaxlib0.10.2가 선택돼 실제 TimesFM FX 추론을 검증했다.

설치 제약 파일은 기존 패키지의 유효 버전을 고정해 CUDA Torch/런타임의 자동 교체를 막는다. dev에 남은 idna dist-info 두 개로 처음에 모순된 제약이 생긴 오류를 수정했다. 동일 이름은 현재 importlib.metadata.version이 인식한 버전 하나만 기록하며 원래 메타데이터를 삭제하지 않는다. 의존성 충돌 시 오류를 그대로 보여주고 임의 전체 업그레이드하지 않는다.

17개 의존성을 subprocess import로 검증하고 Chronos2Pipeline, TimesFM2.5 클래스/xreg API, SciPy MILP, JAX CPU도 확인한다. 실패 항목·실제 stderr 및 설치 실패의 재시도 명령을 출력하며 실패 종료코드를 반환한다. --check는 설치 없이 검사하고 기존 --install 그룹 옵션도 유지한다. 모델 가중치는 설치기에서 다운받지 않으며 기존 IOG 어댑터의 공식 Hub/로컬 캐시 로딩을 유지한다.

configure_runtime은 Linux에서 MKL 미지정/INTEL을 GNU로 바꾸며 명시적 SEQUENTIAL 등은 유지한다. 현재 Conda prefix의 libgcc_s/libstdc++만 NumPy/Torch 이전에 한 번 로딩해 GPU Chronos에서 실제 발견한 CXXABI_1.3.15 충돌도 해결한다. CUDA_VISIBLE_DEVICES나 GPU 라이브러리 버전을 바꾸지 않는다. IOG 시작 및 benchmark 모델 worker/in-process 경로에 동일 설정을 적용한다.

실제 dev 추가 패키지는 timesfm3.0.2, jax0.10.2, jaxlib0.10.2 세 개이고 기존 패키지 변경/제거0개다. 재실행은 전부 KEEP 및 전체 import 성공이다. GTX1650Ti에서 기존 공식 캐시로 Chronos-2+FX/TimesFM2.5+FX 추론을 spawn 경로로 실행했다. MKL INTEL을 명시한 검증 프로세스에서 자동 GNU 적용과 두 모델 성공을 확인했다. TimesFM 신경망은 CUDA, xreg는 기존 설계대로 CPU JAX다. 합성 숫자 입력의 환경 호환성 검사이며 게임 수요 정확도/성능 실험이 아니다. 상세 로그·최종 회귀 테스트는 outputs/installer_validation을 참조한다.

최종 환경 회귀 6개 포함 전체169개 테스트가 dev에서69.578초에 통과했다. 17개 import, CPU/GPU 공식 가중치 추론, 재실행 무설치 및 기존 패키지 변경0개 근거는 [검증 요약](outputs/installer_validation/summary.md)에 기록했다.
