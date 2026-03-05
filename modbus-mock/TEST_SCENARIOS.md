# Modbus Mock Server 테스트 시나리오

> 실행 환경: `docker compose up -d --build`
> pymodbus 3.12+ (`device_id` 파라미터 사용)

## 사전 준비

```python
from pymodbus.client import ModbusTcpClient
import time, struct

c = ModbusTcpClient('localhost', port=502)
c.connect()

def read_float(addr, uid):
    """float32 레지스터 2개 읽어서 float로 변환"""
    r = c.read_holding_registers(addr, count=2, device_id=uid)
    return struct.unpack('f', struct.pack('HH', r.registers[0], r.registers[1]))[0]
```

---

## 1. 스위치 ON/OFF (Unit 4)

**목적**: 스위치 명령 → 상태 전이 확인

```python
# FCU팬 상태 확인 (addr 203: [opid, status, remain_lo, remain_hi])
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers == [0, 0, 0, 0]  # READY

# ON 명령 (addr 503: [cmd=201, opid=1, time_lo=0, time_hi=0])
c.write_registers(503, values=[201, 1, 0, 0], device_id=4)
time.sleep(1)
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers[0] == 1    # opid
assert r.registers[1] == 201  # status = WORKING

# OFF 명령
c.write_registers(503, values=[0, 2, 0, 0], device_id=4)
time.sleep(1)
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers[1] == 0    # status = READY
```

**실행 결과**: PASS

---

## 2. TIMED_ON 카운트다운 (Unit 4)

**목적**: 설정 시간 후 자동 정지 확인

```python
# TIMED_ON 5초 (cmd=202, opid=3, time_lo=5)
c.write_registers(503, values=[202, 3, 5, 0], device_id=4)
time.sleep(1)
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers[1] == 201  # WORKING
assert r.registers[2] == 4    # remain ~4초

time.sleep(5)
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers[1] == 0    # 자동 → READY
assert r.registers[2] == 0    # remain = 0
```

**실행 결과**: PASS

---

## 3. 5개 스위치 독립 동작 (Unit 4)

**목적**: 각 스위치가 서로 간섭 없이 독립 동작

```python
switches = [
    ("FCU팬",   503, 203),
    ("FCU순환", 507, 207),
    ("CO2",     511, 211),
    ("유동팬",  515, 215),
    ("FOG",     519, 219),
]

# 전부 ON (각각 다른 opid)
for i, (name, cmd_addr, _) in enumerate(switches):
    c.write_registers(cmd_addr, values=[201, 10+i, 0, 0], device_id=4)

time.sleep(1)

# 전부 WORKING 확인
for name, _, status_addr in switches:
    r = c.read_holding_registers(status_addr, count=4, device_id=4)
    assert r.registers[1] == 201, f"{name} should be WORKING"
```

**실행 결과**: PASS

---

## 4. 개폐장치 OPEN + 개도율 변화 (Unit 4)

**목적**: OPEN 명령 시 개도율 0.2%/초 증가 확인

```python
# 천창좌 OPEN (addr 567: [cmd=301, opid=1])
c.write_registers(567, values=[301, 1, 0, 0], device_id=4)

time.sleep(5)
r = c.read_holding_registers(267, count=5, device_id=4)  # [opid, status, r_lo, r_hi, degree]
assert r.registers[1] == 301  # OPENING
assert r.registers[4] == 1    # degree ~1% (5초 × 0.2)

time.sleep(5)
r = c.read_holding_registers(267, count=5, device_id=4)
assert r.registers[4] == 2    # degree ~2%
```

**실행 결과**: PASS

---

## 5. 개폐장치 OFF 시 개도 유지 (Unit 4)

**목적**: OFF 명령 시 즉시 정지, 현재 개도율 유지

```python
# (T4에서 이어서) 천창좌 OFF
c.write_registers(567, values=[0, 2, 0, 0], device_id=4)
time.sleep(1)
r = c.read_holding_registers(267, count=5, device_id=4)
assert r.registers[1] == 0    # READY
assert r.registers[4] == 2    # degree 유지 (OFF해도 닫히지 않음)
```

**실행 결과**: PASS

---

## 6. SET_POSITION (Unit 4)

**목적**: 목표 개도율까지 자동 열기/닫기

```python
# 천창좌 SET_POSITION 50% (cmd=305, opid=3, target=50)
c.write_registers(567, values=[305, 3, 50, 0], device_id=4)
time.sleep(2)
r = c.read_holding_registers(267, count=5, device_id=4)
assert r.registers[1] == 301  # OPENING (현재 < 50%)
degree_start = r.registers[4]

time.sleep(10)
r = c.read_holding_registers(267, count=5, device_id=4)
assert r.registers[4] > degree_start  # 개도율 증가 중
```

**실행 결과**: PASS

---

## 7. 개폐장치 방향 전환 (Unit 4)

**목적**: OPEN 중에 CLOSE 명령 → 즉시 방향 전환

```python
# CLOSE
c.write_registers(567, values=[302, 5, 0, 0], device_id=4)
time.sleep(3)
r = c.read_holding_registers(267, count=5, device_id=4)
assert r.registers[1] == 302  # CLOSING
```

**실행 결과**: PASS

---

## 8. 양액기 전체 사이클 (Unit 5)

**목적**: PREPARING → SUPPLYING → FINISHING → READY 단계 전이

```python
# NUT_WATER 15초 공급 (addr 504: [cmd=403, opid=1, time_lo=15, time_hi=0, ec, ec, ph, ph])
c.write_registers(504, values=[403, 1, 15, 0, 0, 0, 0, 0], device_id=5)

time.sleep(2)
r = c.read_holding_registers(401, count=6, device_id=5)
assert r.registers[1] == 401  # PREPARING

time.sleep(7)  # PREPARING(7초) 끝
r = c.read_holding_registers(401, count=6, device_id=5)
assert r.registers[1] == 402  # SUPPLYING

# SUPPLYING 중 EC 변동 확인
ec = read_float(204, 5)
assert ec > 0  # EC가 변동 중

time.sleep(15)  # SUPPLYING 끝
r = c.read_holding_registers(401, count=6, device_id=5)
assert r.registers[1] == 403  # FINISHING

time.sleep(8)  # FINISHING(7초) 끝
r = c.read_holding_registers(401, count=6, device_id=5)
assert r.registers[1] == 0    # READY
```

**실행 결과**: PASS (타이밍 오차 ±1초)

---

## 9. Pause: 센서 고정 + 액추에이터 동작

**목적**: 시뮬레이션 일시정지 시 센서값은 고정, 구동기는 명령에 반응

이 시나리오가 **제어 로직 테스트의 핵심**입니다.

```python
import urllib.request

# 현재 센서값 확인
temp = read_float(203, 3)   # 내부온도
hum = read_float(212, 3)    # 내부습도
print(f"온도: {temp:.1f}C, 습도: {hum:.1f}%")

# Pause (센서 고정)
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/pause', method='POST'))

time.sleep(3)

# 센서값이 변하지 않는지 확인
temp2 = read_float(203, 3)
hum2 = read_float(212, 3)
assert abs(temp - temp2) < 0.01  # 고정됨
assert abs(hum - hum2) < 0.1     # 고정됨

# Pause 중에도 구동기 명령은 동작
c.write_registers(503, values=[201, 20, 0, 0], device_id=4)
time.sleep(2)
r = c.read_holding_registers(203, count=4, device_id=4)
assert r.registers[1] == 201  # WORKING (Pause 중에도!)

# Resume (센서 다시 변동)
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/resume', method='POST'))
```

**실행 결과**: PASS

---

## 10. 제어 로직 테스트 시나리오 (예시)

**목적**: "내부 습도 40% 이하이면 FOG 가동" 제어 로직 검증

```python
import urllib.request

# 1) 시뮬레이션 일시정지
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/pause', method='POST'))

# 2) 내부 습도를 30%로 설정
#    addr 212 (float32, unit 3)
low_hum = struct.pack('f', 30.0)
lo, hi = struct.unpack('HH', low_hum)
c.write_registers(212, values=[lo, hi], device_id=3)

# 3) 제어 프로그램이 읽는 것처럼 확인
hum = read_float(212, 3)
assert abs(hum - 30.0) < 0.1
print(f"습도: {hum:.1f}% → FOG 가동 조건 충족")

# 4) 제어 프로그램의 판단: 습도 < 40% → FOG ON
if hum < 40.0:
    c.write_registers(519, values=[201, 1, 0, 0], device_id=4)

time.sleep(1)

# 5) FOG 상태 확인
r = c.read_holding_registers(219, count=4, device_id=4)
assert r.registers[1] == 201  # WORKING!
print("FOG 가동 확인!")

# 6) Resume
urllib.request.urlopen(urllib.request.Request(
    'http://localhost:8080/api/simulation/resume', method='POST'))

# Cleanup
c.write_registers(519, values=[0, 2, 0, 0], device_id=4)
```

---

## 레지스터 주소 요약

### 스위치 (Unit 4) — 상태 4 regs, 명령 4 regs

| 구동기 | 상태 | 명령 |
|--------|------|------|
| FCU팬 | 203-206 | 503-506 |
| FCU순환 | 207-210 | 507-510 |
| CO2 | 211-214 | 511-514 |
| 유동팬 | 215-218 | 515-518 |
| FOG | 219-222 | 519-522 |

### 개폐장치 (Unit 4) — 상태 5 regs, 명령 4 regs

| 구동기 | 상태 | 명령 |
|--------|------|------|
| 천창좌 | 267-271 | 567-570 |
| 천창우 | 272-276 | 572-575 |
| 스크린 | 277-281 | 577-580 |
| 보온커튼 | 282-286 | 582-585 |

### 양액기 (Unit 5) — 상태 6 regs, 명령 8 regs

| 항목 | 주소 |
|------|------|
| 상태 | 401-406 |
| 명령 | 504-511 |
| EC 센서 | 204-205 |
| pH 센서 | 213-214 |
| 누적유량 | 225-226 |

### 내부센서 (Unit 3)

| 센서 | 주소 | 타입 |
|------|------|------|
| 내부온도 | 203-204 | float32 |
| 내부습도 | 212-213 | float32 |
| 내부CO2 | 221-222 | float32 |

### 명령/상태 코드

| 코드 | 명령 | 상태 |
|------|------|------|
| 0 | OFF | READY |
| 201 | ON | WORKING |
| 202 | TIMED_ON | - |
| 301 | OPEN | OPENING |
| 302 | CLOSE | CLOSING |
| 305 | SET_POSITION | - |
| 403 | NUT_WATER | FINISHING |
| 401 | - | PREPARING |
| 402 | - | SUPPLYING |
