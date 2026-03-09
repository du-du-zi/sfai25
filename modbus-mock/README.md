# Modbus Mock Server — SFAI25 온실 시뮬레이터

실제 온실 장비 없이 Modbus TCP 통신을 테스트할 수 있는 모의 서버입니다.
`KSB7958/` 코드와 동일한 프로토콜(Unit ID, 레지스터 주소, 명령/상태 코드)을 사용합니다.

## 빠른 시작

```bash
cd modbus-mock
docker compose up -d --build
```

- **Modbus TCP**: `localhost:502` (컨테이너 내부 502)
- **웹 대시보드**: http://localhost:8080

## 지원 장비

| Unit | 장비 | 구동기 |
|------|------|--------|
| 2 | 기상대 | 온도, 습도, 강우, 일사량, 풍속, 풍향 |
| 3 | 내부센서 | 온도, 습도, CO2, 배지EC, 수분율, 배지온도 |
| 4 | 액추에이터 | FCU팬, FCU순환, CO2, 유동팬, FOG, 천창좌, 천창우, 스크린, 보온커튼 |
| 5 | 양액기 | 양액 EC, pH, 누적유량 + 양액 공급 제어 |

## 구동기 동작

### 스위치류 (Unit 4)

`KSB7958/switch.py`와 동일한 명령 코드를 사용합니다.

```python
from pymodbus.client import ModbusTcpClient

c = ModbusTcpClient('localhost', port=502)
c.connect()

# FCU팬 ON (무기한)
c.write_registers(503, values=[201, 1, 0, 0], device_id=4)  # [cmd, opid, time_lo, time_hi]

# 상태 확인
r = c.read_holding_registers(203, count=4, device_id=4)
print(r.registers)  # [1, 201, 0, 0] → opid=1, status=WORKING

# FCU팬 OFF
c.write_registers(503, values=[0, 2, 0, 0], device_id=4)
```

| 구동기 | 상태 주소 | 명령 주소 |
|--------|----------|----------|
| FCU팬 | 203 | 503 |
| FCU순환 | 207 | 507 |
| CO2 | 211 | 511 |
| 유동팬 | 215 | 515 |
| FOG | 219 | 519 |

### 개폐류 (Unit 4)

`KSB7958/retractable.py`와 동일한 명령 코드를 사용합니다.

```python
# 천창좌 OPEN
c.write_registers(567, values=[301, 1, 0, 0], device_id=4)

# 상태 확인 (5개 레지스터: opid, status, remain_lo, remain_hi, degree)
r = c.read_holding_registers(267, count=5, device_id=4)
print(r.registers)  # [1, 301, 0, 0, 2] → OPENING, 개도 2%
```

| 구동기 | 상태 주소 | 명령 주소 |
|--------|----------|----------|
| 천창좌 | 267 | 567 |
| 천창우 | 272 | 572 |
| 스크린 | 277 | 577 |
| 보온커튼 | 282 | 582 |

### 양액기 (Unit 5)

`KSB7958/nutsupply.py`와 동일한 명령 코드를 사용합니다.

```python
# 양액 관수 (30초)
c.write_registers(504, values=[403, 1, 30, 0, 0, 0, 0, 0], device_id=5)

# 상태: PREPARING(401) → SUPPLYING(402) → FINISHING(403) → READY(0)
r = c.read_holding_registers(401, count=6, device_id=5)
```

## 명령/상태 코드 참조

`KSB7958/ksconstants.py`와 동일합니다.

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
| 403 | NUT_WATER | FINISHING |

## 센서 시뮬레이션

센서값은 자동으로 변동합니다 (random_walk, sine_wave 등).
웹 대시보드에서 실시간 확인 및 수동 값 변경이 가능합니다.

## KSB7958 테스트 클라이언트 연결

Mock 서버로 `KSB7958/` 테스트 코드를 사용하려면 `KSB7958/conf.json`의 IP를 localhost로 변경해야 합니다.

```json
{
    "modbus_ip": "127.0.0.1",
    "modbus_port": 502
}
```

> 실제 장비에 연결할 때는 원래 IP(예: `192.168.0.10`)로 되돌려야 합니다.

테스트 실행:

```bash
cd KSB7958
python3 kstest_cli.py switch           # 스위치 전체 테스트
python3 kstest_cli.py retractable      # 개폐장치 전체 테스트
python3 kstest_cli.py nutsupply        # 양액기 테스트
python3 kstest_cli.py switch --device 0  # FCU팬만 테스트
```

## 센서 수동 오버라이드

웹 대시보드에서 내부 센서(Unit 3) 등의 값을 수동으로 고정할 수 있습니다.

- 센서 옆 ✏️ 클릭 → 값 입력 → "수동 설정" → 시뮬레이션 중단, 해당 값 고정
- "자동 복귀" 버튼으로 다시 시뮬레이션 재개

REST API로도 제어 가능합니다:

```bash
# 내부 온도를 30.0으로 고정
curl -X PUT http://localhost:8080/api/devices/3/registers/holding/203/override \
  -H 'Content-Type: application/json' -d '{"value": 30.0}'

# 자동 시뮬레이션 복귀
curl -X DELETE http://localhost:8080/api/devices/3/registers/holding/203/override
```

## 설정

`config/server.yaml`에서 포트 등을 변경할 수 있습니다.
`config/devices/*.yaml`에서 레지스터 정의를 확인할 수 있습니다.
