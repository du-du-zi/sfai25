# 온실 시뮬레이터 구동기 상태 변화 명세서

> CSV 데이터 기반 분석 (greenhouse2_202602021437.csv, 약 20만 행, 1분 간격 폴링)

---

## 1. 공통 정의

### 1.1 명령 코드 (CMDCODE)

| 코드 | 이름 | 설명 | 대상 구동기 |
|------|------|------|-------------|
| 0 | OFF | 정지 | 전체 |
| 2 | CHANGE_CONTROL | 제어권 변경 | 전체 |
| 201 | ON | 가동 (무기한) | FCU, FCU순환, CO2, Fan, Fog |
| 202 | TIMED_ON | 시간제한 가동 | FCU, FCU순환, CO2, Fan, Fog |
| 301 | OPEN | 열기 | 천창, 차광스크린, 보온커튼 |
| 302 | CLOSE | 닫기 | 천창, 차광스크린, 보온커튼 |
| 303 | TIMED_OPEN | 시간제한 열기 | 천창, 차광스크린, 보온커튼 |
| 304 | TIMED_CLOSE | 시간제한 닫기 | 천창, 차광스크린, 보온커튼 |
| 305 | SET_POSITION | 목표 개도율 설정 | 천창, 차광스크린, 보온커튼 |
| 403 | NUT_WATER | 양액 관수 | 양액기 |

### 1.2 상태 코드 (STATCODE)

| 코드 | 이름 | 설명 |
|------|------|------|
| 0 | READY | 정지/대기 |
| 1 | ERROR | 에러 |
| 201 | WORKING | 가동 중 |
| 301 | OPENING | 열리는 중 |
| 302 | CLOSING | 닫히는 중 |
| 401 | PREPARING | 양액 준비 중 |
| 402 | SUPPLYING | 양액 공급 중 |
| 403 | FINISHING | 양액 마무리 중 |

### 1.3 데이터 폴링

- **폴링 주기**: 약 60초 (1분 간격)
- **remaining_time**: 초 단위, 매 폴링마다 약 60씩 감소
- **opid**: 명령 고유 ID (시퀀스 번호). 새 명령마다 증가. 동일 가동 중에도 재명령 시 변경 가능

---

## 2. ON/OFF 계열 구동기

### 2.1 FCU (팬코일유닛)

**CSV 컬럼**: `fcu_opid`, `fcu_status`, `fcu_remaining_time`

**명령 → 상태 변화:**

| 명령 | 상태 변화 | remaining_time | 비고 |
|------|-----------|----------------|------|
| ON (201) | `0 → 201` | 항상 0 (무기한 가동) | OFF 명령 올 때까지 유지 |
| TIMED_ON (202) | `0 → 201` | 초기값 설정 후 countdown | 0 도달 시 자동 `201 → 0` |
| OFF (0) | `201 → 0` | 0 | 즉시 정지 |

**관측 특성:**
- remain_time은 관측 데이터에서 **항상 0** → 대부분 ON(201) 명령으로 무기한 가동
- 평균 가동 시간: 약 62분 (2~694행, 즉 2분~11.5시간)
- 가동 중 opid가 바뀌는 경우 있음 (174/283 시퀀스) → 재명령/유지 명령 발생

**시뮬레이터 구현:**
```
ON 명령 수신:
  status = 0 → 201 (WORKING)
  remaining_time = 0
  opid = 새 값

TIMED_ON 명령 수신:
  status = 0 → 201 (WORKING)
  remaining_time = 설정값 (초)
  매 초 remaining_time -= 1
  remaining_time == 0 → status = 0 (READY)

OFF 명령 수신:
  status = 201 → 0 (READY)
  remaining_time = 0
```

---

### 2.2 FCU 순환 (FCU Circulation)

**CSV 컬럼**: `fcu_circulation_opid`, `fcu_circulation_status`, `fcu_circulation_remaining_time`


- remain_time: 항상 0 (무기한 가동)
- 시뮬레이터 구현: FCU와 동일

---

### 2.3 CO2 공급기

**CSV 컬럼**: `co2_opid`, `co2_status`, `co2_remaining_time`

**명령 → 상태 변화:**

| 명령 | 상태 변화 | remaining_time |
|------|-----------|----------------|
| ON (201) | `0 → 201` | 항상 0 |
| OFF (0) | `201 → 0` | 0 |

**관측 특성:**
- remain_time: 항상 0 → 무기한 가동만 관측됨
- 시뮬레이터 구현: FCU와 동일 패턴

---

### 2.4 Fan (환풍기)

**CSV 컬럼**: `fan_opid`, `fan_status`, `fan_remaining_time`

**명령 → 상태 변화:**

| 명령 | 상태 변화 | remaining_time | 비고 |
|------|-----------|----------------|------|
| TIMED_ON (202) | `0 → 201` | 초기값 ~290초 (약 5분) | countdown 후 자동 정지 |
| OFF (0) | `201 → 0` | 0 | 즉시 정지 |

**관측 특성:**
- 거의 모든 시퀀스(852/854)에서 remaining_time > 0 → **TIMED_ON 명령만 사용**
- 초기 remaining_time: 평균 268초, 범위 0~299초
- countdown 속도: 약 60초/분 (매 폴링마다 ~60 감소)
- 평균 가동 시간: 약 5.8분 (5~6 폴링 행)

**시뮬레이터 구현:**
```
TIMED_ON 명령 수신:
  status = 0 → 201 (WORKING)
  remaining_time = 설정값 (약 300초)
  매 초 remaining_time -= 1
  remaining_time == 0 → status = 0 (READY)
```

---

### 2.5 Fog (분무기)

**CSV 컬럼**: `fog_opid`, `fog_status`, `fog_remain`

**명령 → 상태 변화:**

| 명령 | 상태 변화 | remaining_time | 비고 |
|------|-----------|----------------|------|
| TIMED_ON (202) | `0 → 201` | 초기값 ~30초 | 매우 짧은 가동 |
| OFF (0) | `201 → 0` | 0 | |

**관측 특성:**
- 초기 remaining_time: 약 20~56초
- 대부분 2행(1분 이내)에 완료되는 매우 짧은 가동
- 빈번하게 반복 (883회)

**시뮬레이터 구현:**
```
TIMED_ON 명령 수신:
  status = 0 → 201 (WORKING)
  remaining_time = 설정값 (약 30초)
  매 초 remaining_time -= 1
  remaining_time == 0 → status = 0 (READY)
```

---

## 3. OPEN/CLOSE 계열 구동기

이 계열의 구동기는 모두 `open_pct` (개도율, 0~100%)를 가지며, 동작 중 개도율이 점진적으로 변한다.

### 3.1 공통 동작 원리

```
OPEN/TIMED_OPEN 명령:
  status = 0 → 301 (OPENING)
  remaining_time = 설정값 (초)
  open_pct: 현재값에서 점진적 증가
  remaining_time == 0 → status = 0 (READY)

CLOSE/TIMED_CLOSE 명령:
  status = 0 → 302 (CLOSING)
  remaining_time = 설정값 (초)
  open_pct: 현재값에서 점진적 감소
  remaining_time == 0 → status = 0 (READY)

SET_POSITION (305):
  목표 개도율까지 OPEN(301) 또는 CLOSE(302) 동작 수행
  목표 도달 시 status = 0

OFF 명령:
  동작 즉시 중단, status = 0, open_pct는 현재값 유지
```

**중간 방향 전환**: 드물지만 `301 ↔ 302` 직접 전환 가능 (열리는 중 닫기 명령, 또는 그 반대)

---

### 3.2 천창 좌 (Sky Window Left)

**CSV 컬럼**: `sky_window_left_opid_status`, `sky_window_left_status`, `sky_window_left_remaining_time`, `sky_window_left_open_pct`

**관측 특성:**
- OPEN(301): 439회, 평균 initial remain ~12초, pct 변화 평균 +4%
- CLOSE(302): 4072회, 평균 initial remain ~40초, pct 변화 평균 -0.6%
- 닫기가 열기보다 약 10배 빈번 → 주로 미세 위치 조정용
- open_pct 범위: 0~100%
- 대부분 짧은 시퀀스 (평균 3행 = ~3분)

**개도율 변화 속도:**
- 천창은 상대적으로 빠르게 움직임
- 짧은 remain으로 미세 위치 조정이 많음 → SET_POSITION(305) 패턴으로 추정

---

### 3.3 천창 우 (Sky Window Right)

**CSV 컬럼**: `sky_window_right_opid_status`, `sky_window_right_status`, `sky_window_right_remaining_time`, `sky_window_right_open_pct`


- OPEN(301): 428회
- CLOSE(302): 4171회

---

### 3.4 차광 스크린 (Shading Screen)

**CSV 컬럼**: `shading_screen_opid_status`, `shading_screen_status`, `shading_screen_remaining_time`, `shading_screen_open_pct`

**관측 특성:**
- OPEN(301): 5076회, CLOSE(302): 4589회 (열림/닫힘 빈도 비슷)
- 방향 전환: 301→302 (63회), 302→301 (32회) 발생
- 초기 remaining_time: 약 470초 (8분)
- open_pct 범위: 0~100%

**개도율 변화 속도:**
- OPEN: 약 **+12%/분** (60초당 ~12% 증가)
- CLOSE: 약 **-12%/분** (60초당 ~12% 감소)
- 0→100% 완전 열기: 약 **8분** 소요

**remaining_time countdown:**
- 약 54~60초/분 감소 (폴링 간격 기준)

**시뮬레이터 구현:**
```
OPEN 명령:
  status = 0 → 301 (OPENING)
  remaining_time = 설정값 (약 480초)
  매 초: remaining_time -= 1, open_pct += 0.2 (≈12%/min)
  open_pct가 100 도달 또는 remaining_time == 0 → status = 0

CLOSE 명령:
  status = 0 → 302 (CLOSING)
  remaining_time = 설정값
  매 초: remaining_time -= 1, open_pct -= 0.2
  open_pct가 0 도달 또는 remaining_time == 0 → status = 0

SET_POSITION(305, target_pct):
  현재 pct < target → OPEN 동작
  현재 pct > target → CLOSE 동작
  목표 도달 시 status = 0
```

---

### 3.5 보온 커튼 (Heat Curtain)

**CSV 컬럼**: `heat_curtain_opid_status`, `heat_curtain_status`, `heat_curtain_remaining_time`, `heat_curtain_open_pct`

**관측 특성:**
- OPEN(301): 3825회, CLOSE(302): 5997회 (닫기가 더 빈번 → 보온 목적)
- 초기 remaining_time: 약 470초
- open_pct 범위: 0~100%

**개도율 변화 속도:**
- OPEN: 약 **+12%/분**
- CLOSE: 약 **-12%/분**
- 차광 스크린과 거의 동일한 물리적 특성

**시뮬레이터 구현:** 차광 스크린과 동일

---

## 4. 양액기 (Fertigation)

**CSV 컬럼**: `fert_opid_status`, `fert_status`, `fert_remain_time`, `fert_area`, `fert_alarm`, `nut_ec_value`, `nut_ph_value`, `total_flow_value`, `flow_value`

### 4.1 상태 변화

| 명령 | 상태 변화 | 비고 |
|------|-----------|------|
| NUT_WATER (403) | `0 → 402 (SUPPLYING)` | 양액 공급 시작 |
| 완료 | `402 → 0 (READY)` | 자동 정지 |

**관측 사항:**
- 데이터에서 관측된 상태는 `0`, `1(ERROR)`, `402(SUPPLYING)` 뿐
- `401(PREPARING)`, `403(FINISHING)` 중간 상태는 관측되지 않음
  - 가능성 1: 폴링 간격(60초)보다 짧아서 캡처 안 됨
  - 가능성 2: 이 시스템에서는 사용 안 함
- 시뮬레이터에서는 **PREPARING → SUPPLYING → FINISHING** 전체 흐름을 구현하는 것을 권장

### 4.2 가동 시퀀스 상세

```
NUT_WATER 명령 수신:
  fert_status: 0 → 402 (SUPPLYING)
  fert_area: 0 → 1 (관수 구역 활성)
  fert_remain_time: 설정값 (약 30~90초, 관측 범위 0~886초)

  매 초:
    fert_remain_time -= 1
    nut_ec_value: 양액 EC 실시간 변화 (0.4~1.8 범위)
    nut_ph_value: 양액 pH 실시간 변화 (4.9~6.1 범위)
    flow_value: 실시간 유량
    total_flow_value: 누적 유량 증가

  remain_time == 0:
    fert_status: 402 → 0 (READY)
    fert_area: 1 → 0
    fert_remain_time: 0
    total_flow_value: 관수량만큼 증가 (약 +90 per cycle)
```

### 4.3 관련 센서값 변화 패턴

| 필드 | 가동 전 | 가동 중 | 가동 후 |
|------|---------|---------|---------|
| nut_ec_value | 0.4~1.6 | 실시간 변동 | 안정화 |
| nut_ph_value | 5.4~6.1 | 실시간 변동 | 안정화 |
| total_flow_value | 누적값 | 변화 없음 | +90 증가 |
| flow_value | 0 | 실시간 유량 | 0 |
| fert_area | 0 | 1 | 0 |

### 4.4 알람 (fert_alarm)

| 코드 | 의미 | 빈도 |
|------|------|------|
| 0 | 정상 | 202,333행 |
| 3 | 알람3 (EC/pH 범위 이탈 등 추정) | 1,202행 |
| 1 | 알람1 | 17행 |

### 4.5 시뮬레이터 구현 (권장 - 전체 흐름 포함)

```
NUT_WATER 명령 수신:
  [PREPARING 단계] (선택적, 약 5~10초)
    fert_status = 401
    fert_area = 1
    밸브 개방, 배관 준비

  [SUPPLYING 단계]
    fert_status = 402
    fert_remain_time = 설정값 (초)
    매 초:
      fert_remain_time -= 1
      flow_value = 실시간 유량
      total_flow_value += 유량 누적
      nut_ec_value, nut_ph_value 변동

  [FINISHING 단계] (선택적, 약 5~10초)
    fert_status = 403
    배관 세척, 밸브 닫기

  [완료]
    fert_status = 0
    fert_area = 0
    flow_value = 0
    fert_remain_time = 0
```

---

## 5. 에러 상태 (status = 1)

모든 구동기에서 공통:

- 총 발생: 각 구동기당 정확히 **2회** (전체 데이터 기간)
- 패턴: `0 → 1 (ERROR)` → `1 → 0 (READY)`
- 원인 추정: 시스템 초기화, 통신 오류, 또는 하드웨어 이상

**시뮬레이터 구현:**
```
에러 발생 시:
  status = 현재값 → 1 (ERROR)
  모든 동작 중단
  remaining_time 유지 (또는 0)

에러 해제 시:
  status = 1 → 0 (READY)
```

---

## 6. 센서 상태 코드

센서 컬럼의 `_status` 값:

| 코드 | 의미 | 비고 |
|------|------|------|
| 0 | 정상 | 대부분 |
| 1 | 통신 오류 / 센서 이상 | 실외: 4296행, 실내: 289행 |
| 191 | 특수 상태 | 극히 드묾 (실내 CO2에서 6건) |

---

## 7. 시뮬레이터 구현 요약 테이블

| 구동기 | 가능한 명령 | 상태 흐름 | remaining_time | open_pct | 특이사항 |
|--------|------------|-----------|----------------|----------|----------|
| FCU | ON, TIMED_ON, OFF | 0 ↔ 201 | ON=0, TIMED=countdown | - | - |
| FCU순환 | ON, TIMED_ON, OFF | 0 ↔ 201 | ON=0, TIMED=countdown | - | - |
| CO2 | ON, TIMED_ON, OFF | 0 ↔ 201 | 항상 0 | - | - |
| Fan | TIMED_ON, OFF | 0 ↔ 201 | ~300초 countdown | - | - |
| Fog | TIMED_ON, OFF | 0 ↔ 201 | ~30초 countdown | - | - |
| 천창(좌) | OPEN, CLOSE, TIMED_*, SET_POS, OFF | 0 ↔ 301/302 | 가변 | 0~100% | 미세 위치조정 |
| 천창(우) | OPEN, CLOSE, TIMED_*, SET_POS, OFF | 0 ↔ 301/302 | 가변 | 0~100% | - |
| 차광스크린 | OPEN, CLOSE, TIMED_*, SET_POS, OFF | 0 ↔ 301/302 | ~480초 | 0~100% | ~12%/분 변화 |
| 보온커튼 | OPEN, CLOSE, TIMED_*, SET_POS, OFF | 0 ↔ 301/302 | ~480초 | 0~100% | ~12%/분 변화 |
| 양액기 | NUT_WATER, OFF | 0 → (401) → 402 → (403) → 0 | 가변 | - | EC/pH/유량 연동 |

---

## 8. opid 규칙

- **opid**는 명령 고유 식별자 (시퀀스 번호)
- 새 명령이 발행될 때마다 증가
- 동일 구동기가 가동 중일 때도 새 명령(유지/재명령)이 오면 opid 변경 가능
- 구동기별 독립 시퀀스 (각 구동기마다 별도의 opid 카운터)
- 시뮬레이터에서는 **전역 카운터** 또는 **구동기별 카운터**로 관리

---

## 9. 데이터 갱신 주기

- 실제 시스템 폴링: **60초 간격**
- 시뮬레이터에서는 1초 단위로 내부 상태를 갱신하되, 외부 리포트는 원하는 간격으로 설정 가능
- remaining_time은 실시간 감소, 폴링 시점의 스냅샷이 CSV에 기록됨
