# Modbus Mock Server — 커스터마이징 가이드

이 문서는 시뮬레이터를 커스터마이징하거나 문제를 해결할 때 어떤 파일을 수정해야 하는지 안내합니다.

---

## 파일 구조 한눈에 보기

```
modbus-mock/
├── config/
│   ├── server.yaml              ← 서버 포트, 시뮬레이션 설정
│   └── devices/
│       ├── actuator.yaml        ← Unit 4: 스위치/개폐장치 레지스터 정의
│       ├── internal_sensor.yaml ← Unit 3: 내부센서 레지스터 정의
│       ├── nutrient_supply.yaml ← Unit 5: 양액기 레지스터 정의
│       └── weather_station.yaml ← Unit 2: 기상대 레지스터 정의
├── src/
│   ├── main.py                  ← 엔트리포인트
│   ├── config_loader.py         ← YAML 파싱, 레지스터 모델
│   ├── register_store.py        ← 레지스터 메모리 저장소
│   ├── modbus_server.py         ← Modbus TCP 서버
│   ├── simulation.py            ← 시뮬레이션 엔진 (센서 + 액추에이터)
│   ├── actuator.py              ← 액추에이터 상태 머신 (스위치/개폐/양액)
│   └── web/                     ← 웹 대시보드 (FastAPI)
├── docker-compose.yml
├── Dockerfile
└── TEST_SCENARIOS.md            ← 테스트 시나리오 모음
```

---

## 자주 하는 수정별 가이드

### 1. 레지스터 주소가 바뀌었을 때

**수정 파일 2곳:**

#### (1) `config/devices/*.yaml` — 레지스터 정의

예: FCU팬 상태 주소가 203 → 300으로 변경된 경우

```yaml
# config/devices/actuator.yaml
# 변경 전
- address: 203
  name: "FCU팬-opid"

# 변경 후
- address: 300
  name: "FCU팬-opid"
```

같은 구동기의 레지스터 4개(opid, 상태, 잔여시간L, 잔여시간H)를 모두 연번으로 바꿔야 합니다.
명령 레지스터도 마찬가지 (503→600 등).

#### (2) `src/actuator.py` — 하드코딩된 주소 매핑

`build_actuators()` 함수 하단에서 주소를 수정합니다.

```python
# src/actuator.py — build_actuators()

# 변경 전
switch_defs = [
    (203, 503, "FCU팬"),    # (상태주소, 명령주소, 이름)
    ...
]

# 변경 후
switch_defs = [
    (300, 600, "FCU팬"),    # 새 주소
    ...
]
```

> **주의**: YAML과 actuator.py 주소가 일치해야 합니다. 둘 중 하나만 바꾸면 상태 머신이 엉뚱한 레지스터를 읽/씁니다.

---

### 2. 구동기를 추가하고 싶을 때

예: "환기팬"이라는 새 스위치를 Unit 4에 추가

#### (1) `config/devices/actuator.yaml`에 레지스터 추가

기존 스위치 패턴(4 regs 상태 + 4 regs 명령)을 따릅니다:

```yaml
# 상태 (예: 주소 223-226)
- address: 223
  name: "환기팬-opid"
  type: uint16
  default: 0
  writable: false

- address: 224
  name: "환기팬-상태"
  type: uint16
  default: 0
  writable: false
  values:
    0: "READY"
    1: "ERROR"
    201: "WORKING"

- address: 225
  name: "환기팬-잔여시간L"
  type: uint16
  default: 0
  writable: false

- address: 226
  name: "환기팬-잔여시간H"
  type: uint16
  default: 0
  writable: false

# 명령 (예: 주소 523-526)
- address: 523
  name: "환기팬-명령"
  type: uint16
  default: 0

- address: 524
  name: "환기팬-opid"
  type: uint16
  default: 0

- address: 525
  name: "환기팬-시간L"
  type: uint16
  default: 0

- address: 526
  name: "환기팬-시간H"
  type: uint16
  default: 0
```

#### (2) `src/actuator.py`에 매핑 추가

```python
switch_defs = [
    (203, 503, "FCU팬"),
    (207, 507, "FCU순환"),
    (211, 511, "CO2"),
    (215, 515, "유동팬"),
    (219, 519, "FOG"),
    (223, 523, "환기팬"),   # ← 추가
]
```

이것만으로 ON/OFF/TIMED_ON 동작이 자동으로 됩니다.

---

### 3. 센서 시뮬레이션 방식을 바꾸고 싶을 때

**수정 파일: `config/devices/*.yaml`**

각 센서 레지스터의 `simulation` 블록을 변경합니다.

```yaml
# config/devices/internal_sensor.yaml
- address: 203
  name: "내부온도"
  type: float32
  default: 25.0
  simulation:
    type: sine_wave       # ← 시뮬레이션 방식
    amplitude: 5.0        # ← 진폭 (±5°C)
    period: 300           # ← 주기 (300초 = 5분)
    offset: 25.0          # ← 기준값
```

지원되는 시뮬레이션 방식:

| 타입 | 설명 | 주요 파라미터 |
|------|------|--------------|
| `fixed` | 값 고정 (기본) | 없음 |
| `random_walk` | 랜덤 변동 | `range`: 변동 폭 |
| `sine_wave` | 사인파 | `amplitude`, `period`, `offset` |
| `drift_toward` | 목표값 수렴 | `target_register`, `speed`, `noise` |
| `increment` | 일정 간격 증가 | `interval` |
| `conditional` | 조건부 값 | `condition_register`, `rules` |

---

### 4. Modbus 포트를 바꾸고 싶을 때

**수정 파일 2곳:**

```yaml
# config/server.yaml
server:
  port: 1502    # ← Modbus TCP 포트 변경
```

```yaml
# docker-compose.yml
ports:
  - "1502:1502"   # ← 호스트:컨테이너 포트 매핑
```

---

### 5. Unit ID를 바꾸고 싶을 때

**수정 파일 2곳:**

```yaml
# config/devices/actuator.yaml
device:
  unit_id: 10    # ← Unit ID 변경 (기존: 4)
```

```python
# src/actuator.py — build_actuators()
# mapping의 unit_id 파라미터도 변경
mapping = SwitchMapping(
    unit_id=10,   # ← 동일하게 변경
    ...
)
```

---

### 6. 제어 로직 테스트할 때 (센서 고정 + 구동기 명령)

시뮬레이션을 **Pause** 하면 센서값이 고정되고, 구동기 명령은 계속 동작합니다.

```python
import urllib.request, struct
from pymodbus.client import ModbusTcpClient

c = ModbusTcpClient('localhost', port=502)
c.connect()

# 1) 센서 고정 (Pause)
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/pause', method='POST'))

# 2) 센서값 수동 설정 (예: 내부습도 = 30%)
low_hum = struct.pack('f', 30.0)
lo, hi = struct.unpack('HH', low_hum)
c.write_registers(212, values=[lo, hi], device_id=3)

# 3) 제어 로직 실행 (예: 습도 < 40% → FOG ON)
c.write_registers(519, values=[201, 1, 0, 0], device_id=4)

# 4) 결과 확인
r = c.read_holding_registers(219, count=4, device_id=4)
print(r.registers)  # [1, 201, 0, 0] → WORKING

# 5) 센서 다시 변동 시작 (Resume)
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/resume', method='POST'))
```

---

## 명령/상태 코드 참조

| 코드 | 명령 | 상태 |
|------|------|------|
| 0 | OFF | READY |
| 1 | - | ERROR |
| 201 | ON | WORKING |
| 202 | TIMED_ON | - |
| 301 | OPEN | OPENING |
| 302 | CLOSE | CLOSING |
| 303 | TIMED_OPEN | - |
| 304 | TIMED_CLOSE | - |
| 305 | SET_POSITION | - |
| 401 | - | PREPARING |
| 402 | - | SUPPLYING |
| 403 | NUT_WATER | FINISHING |

## 레지스터 주소 요약

### 스위치 (Unit 4) — 상태 4 regs, 명령 4 regs

| 구동기 | 상태 주소 | 명령 주소 |
|--------|----------|----------|
| FCU팬 | 203-206 | 503-506 |
| FCU순환 | 207-210 | 507-510 |
| CO2 | 211-214 | 511-514 |
| 유동팬 | 215-218 | 515-518 |
| FOG | 219-222 | 519-522 |

### 개폐장치 (Unit 4) — 상태 5 regs, 명령 4 regs

| 구동기 | 상태 주소 | 명령 주소 |
|--------|----------|----------|
| 천창좌 | 267-271 | 567-570 |
| 천창우 | 272-276 | 572-575 |
| 스크린 | 277-281 | 577-580 |
| 보온커튼 | 282-286 | 582-585 |

### 양액기 (Unit 5) — 상태 6 regs, 명령 8 regs

| 항목 | 주소 |
|------|------|
| 상태 | 401-406 |
| 명령 | 504-511 |
| EC 센서 | 204-205 (float32) |
| pH 센서 | 213-214 (float32) |
| 누적유량 | 225-226 (float32) |

### 내부센서 (Unit 3) — float32 (2 regs)

| 센서 | 주소 |
|------|------|
| 내부온도 | 203-204 |
| 내부습도 | 212-213 |
| 내부CO2 | 221-222 |

---

## 자주 묻는 질문

**Q: 왜 YAML과 actuator.py 두 군데를 모두 수정해야 하나요?**

YAML은 Modbus 서버가 해당 주소의 레지스터를 "존재하는 것으로 인식"하게 합니다.
`actuator.py`는 해당 주소에서 명령을 읽고 상태를 쓰는 "동작 로직"을 정의합니다.
둘 중 하나만 바꾸면: YAML만 → 레지스터 존재하지만 명령 무반응, actuator.py만 → 읽기/쓰기 실패.

**Q: 32비트 값(잔여시간 등)은 어떻게 인코딩되나요?**

두 개의 16비트 레지스터를 사용합니다. **낮은 주소 = Low word, 높은 주소 = High word** (little-endian word order).
Python으로 읽을 때: `struct.unpack('i', struct.pack('HH', reg_lo, reg_hi))[0]`

**Q: float32 센서값은 어떻게 읽나요?**

두 개의 16비트 레지스터를 읽어서 변환합니다:
```python
r = c.read_holding_registers(203, count=2, device_id=3)
val = struct.unpack('f', struct.pack('HH', r.registers[0], r.registers[1]))[0]
```

**Q: 웹 대시보드 URL은?**

`http://localhost:8080` — 실시간 센서값, 구동기 상태, 로그를 확인할 수 있습니다.
