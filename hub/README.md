# 메인 루프 (C 파트)

큐브 동작 · 폰 명령 · 이벤트 → LLM 한 턴 → 장치 실행·ACK → 보고 (방향성 문서 1장, 4.4-A P1~P9, 3.3, 3.4, 7장, 8장 0번)

```bash
pip install pyserial numpy 'paho-mqtt>=2,<3'
python hub/main.py --fake                                  # 부품·모델 없이, 키보드로 동작·명령
python hub/main.py --fake --script hub/demo_scenes.txt     # 시연 8장 2~10번 자동 재생
python hub/main.py --check                                 # 초기화·점검만 (시연 8장 0번)
python hub/main.py                                         # 실물
python hub/main.py --gestures keys                         # 실물 Arduino + 동작은 키보드 (동작 모델 전)
```

부품마다 따로 가짜로 바꿀 수 있다: `--serial fake` `--gestures keys` `--llm rules` `--light fake` `--mqtt fake`.
팀원 모듈이 아직 없으면 경고를 찍고 가짜로 돈다. **단 `--check`에서는 그렇게 대역으로 바뀐 부품을 FAIL로 표시**한다 (직접 고른 대역만 통과).
`--check`는 PING·IMU·무드등 연결·서보 ACK·부저 ACK·LLM 서버·MQTT 브로커 연결과 명령 구독·시각·조도를 보고, 하나라도 FAIL이면 끝나는 코드 1. 키보드 입력 목록은 `python hub/main.py -h`.

## 파일

| 파일 | 하는 일 |
|---|---|
| `main.py` | 메인 루프. 입력 큐(명령 > 이벤트 > 동작, P3), 4.4-A 규칙, `execute`, 초기화·점검, 키보드·대본 입력 |
| `serial_link.py` | Arduino Serial(2.6). 읽는 스레드 하나가 머리표별로 나눔, `command()`는 ACK·`E`·1초 시간 초과를 돌려줌. `voice_playing`은 마지막 `P` 줄 (스피커 재생 중이면 True — 마이크 소리 인식을 만들 때 연결 예정, 지금은 값만) |
| `mqtt_link.py` | 브로커 연결과 재연결, 폰 명령 구독, 결과 발행 |
| `dial.py` | 다이얼(3.4). 가속도로 구한 '위' 방향 기준 회전 적분 → 밝기, 끝 조건 3개 |
| `fakes.py` | 가짜 Arduino(IMU 100Hz, 돌리기·뒤집기 흉내)·무드등·MQTT, `run_turn` 대역(선우 `llm/rules.py` 정답 규칙) |
| `config.json` | 포트, 서보 각도, 모드 색, 조도 기준값, 타이머 기본값, 다이얼 감도, 스피커(`voice`) 등 — 젯슨에서는 여기만 바꿈 |
| `demo_scenes.txt` | 시연 장면 2~10 대본 (+ 자동 확인 P5) |

로그: `hub/logs/<시각>.jsonl` (git 제외) — 입력, context, 호출·ACK·ms, 보고, LLM ms·전체 ms (P9, 9장 측정에 씀)

## 팀원 모듈과 맞춘 모양 (선우 문서 0절)

| 모듈 | 위치 | 모양 |
|---|---|---|
| 동작 인식 (선우) | `gesture/realtime.py` | `GestureRecognizer().push(raw6)` → `None` 또는 `{"gesture", "conf", "t", "infer_ms"}` (idle·낮은 conf도 돌려주면 화면 로그에 찍음, `infer_ms`는 로그에). `.paused`는 메인 루프가 LLM·ACK 동안, **다이얼 동안에도** True. 다이얼이 끝나면 `paused=False` + `hold()`(있으면). 1.5초 쿨다운은 rec 안에서 |
| LLM 한 턴 (선우) | `llm/agent.py` | `run_turn(ctx, command, execute)` → `{"say", "calls": [(name, args, 결과)], "state", "ms"}`. **`timer_default_sec` 키워드를 받으면 config 값을 넘김** → `start_timer()` 결과의 `timer_sec`가 실제 타이머(시연용 초 단위)와 같아짐. `url` 키워드를 받으면 config `llm_url`을 넘김 (`--check`가 보는 서버와 같은 곳) |
| 무드등 (찬희) | `hub/light.py` | 모듈 함수 `set(level, color=None)` → `None` 또는 이유 문자열, 있으면 `connect()`. `color`는 RGB 3개(config `mode_color`), `None`이면 지금 색 유지. **백업 LED는 메인 루프가 처리**(`config.json`의 `light_backend: "serial"` → `C,LED`) |
| MQTT (찬희) | `hub/mqtt_link.py` | `start(on_cmd)` (cube/cmd 오면 `on_cmd(문장)`), `publish(topic, text)`, **`connected` 속성(또는 `is_connected()`)** — `--check`가 브로커 연결을 확인함 (없으면 FAIL) |

`execute(name, args)`는 장치만 움직이고 ACK를 확인해 성공 `None` / 실패 이유를 돌려준다. 검증(`validate`)과 도구 결과(`tool_result`)는 `run_turn`이 만든다.

## 폰과 MQTT 연결 확인

Mosquitto를 실행한 뒤 `config.json`의 `mqtt`에 브로커 주소, 포트, 계정을 맞춘다. 기본은 같은 장치에서 실행하는 `127.0.0.1:1883`, 계정 `cube`다. 인증을 쓰는 브로커에서는 아래처럼 실행할 터미널에서 `CUBE_MQTT_PASS`를 설정한다(bash·zsh). 익명 접속을 허용한 테스트 브로커에서는 `mqtt.user`를 `""`로 비운다.

```bash
printf 'MQTT 비밀번호: '
IFS= read -rs CUBE_MQTT_PASS
printf '\n'
export CUBE_MQTT_PASS

python hub/main.py --check --serial fake --gestures keys --llm rules --light fake
python hub/main.py --serial fake --gestures keys --llm rules --light fake
```

폰은 같은 네트워크에서 브로커를 띄운 장치의 IP와 1883 포트로 접속한다. `cube/log`를 구독하고 `cube/cmd`에 일반 텍스트 `불 꺼줘`를 Retain 없이 보낸다. 메인 루프에 `폰 명령: 불 꺼줘`가 출력되고 폰 앱에 보고 문장이 오면 양방향 연결이 된 것이다. 토픽을 바꾸려면 `mqtt_topics`를 수정한다.

## 녹음 파일로 조명과 타이머 제어

다국어 Whisper 모델과 `whisper-cli`를 준비한다. 아래 경로는 저장소 루트 기준이다.
맥에서는 `--fake`로 시작해 Whisper 전사부터 테스트 조명 상태까지 확인한다.

```bash
python hub/main.py --fake \
  --whisper-cli build/whisper/whisper-cli \
  --whisper-model build/whisper/ggml-tiny.bin
```

테스트에 쓸 녹음을 16kHz·모노·16비트 PCM WAV로 변환한다. 아래는 켜기 녹음 변환 예다.
끄기와 탭 녹음도 같은 방식으로 각각 `light_off.wav`와 `tab.wav`로 준비한다.

```bash
mkdir -p wav/pcm16
ffmpeg -i "<켜기 녹음 WAV 경로>" -ar 16000 -ac 1 -c:a pcm_s16le wav/pcm16/light_on.wav
```

허브 콘솔에서 다음 순서로 입력한다. 허브가 전사문과 실행할 명령을 보여 준 뒤 `yes`를 입력해야 실행한다.

```text
voice wav/pcm16/light_on.wav
yes
state
voice wav/pcm16/light_off.wav
yes
state
voice wav/pcm16/tab.wav
state
```

전사문이 지원하는 조명 또는 타이머 명령과 일치할 때만 확인을 받는다.
현재 녹음의 전사 결과인 “불을 켜줘”와 “불 꺼져”도 각각 켜기와 끄기로 표시한다.
허용 문구 밖의 전사나 파일 오류는 명령 큐에 넣지 않는다.
승인한 조명 명령은 현재 조명 상태와 모드에 맞는 `set_light` 호출을 한 번까지 허용한다.
다른 호출을 시도하면 장치로 보내기 전에 차단하고 `voice_tool_rejected`로 기록한다.

타이머 시연은 더블탭으로 기본 10분 타이머를 시작한다. “타이머 3초로 맞춰줘” 녹음을 같은 WAV 형식으로 준비해 `voice <WAV 경로>`로 입력한다. `yes`로 확인하면 `start_timer(seconds=3)` 한 번으로 기존 타이머를 교체하고, 3초 뒤 부저와 폰 알림이 울린다. 다음 더블탭 시작에는 기본 10분을 사용한다. 실제 모델로 함수 호출을 시연하려면 허브를 실행할 때 `--llm agent`를 지정한다.

## 4.4-A 규칙이 어디 있나

| 규칙 | 구현 |
|---|---|
| P1 idle·conf 0.6 미만 무시 | `Hub.on_gesture` |
| P2 쿨다운 | rec 안(1.5초) + `rec.paused`(LLM·ACK·부저 끝날 때까지) |
| P3 한 번에 하나, 명령 먼저, 대화 기록 없음 | 우선순위 큐 + 처리 스레드 하나, 턴마다 context 새로 |
| P4 다이얼 중 동작은 LLM에 안 보냄, tap = 끝, 명령 오면 보고 없이 끝 | `on_gesture`, `on_command`, `finish_dial` — 다이얼 종료 이벤트가 큐에 남아 있어도 명령보다 먼저 마무리하고, 큐의 종료 이벤트는 무시 (`dial_open`). 종료 이벤트엔 세션 번호(`Dial.start()`가 돌려줌)가 붙어서 옛 세션의 늦은 종료가 새 다이얼을 끝내지 않음. 마무리 전에 감지된(`ev["t"]` < 마무리 시각) 늦은 동작 결과는 버림. 실물에선 rec가 다이얼 동안 멈춰 있어 tap 종료는 키보드(`--fake`)에서만 되고, 실제로는 멈춤·무회전·폰 명령으로 끝남 |
| 장치 일부만 성공 (예: 공부 모드에서 조명 OK·서보 실패) | `execute`가 성공한 장치 값을 `applied`에 모아 턴 뒤 상태에 반영 → 다음 "불 꺼줘"가 실제로 끔 |
| 다이얼 마지막 쓰기 실패 | 마지막으로 성공한 밝기를 상태로 두고, LLM 없이 "무드등이 응답하지 않아 밝기를 N에서 멈췄어요" (`Hub.say`) |
| P5 자동 확인 60분, 1시간에 1번, pending 지우기(명령 1개·10분·조명 0) | `tick`, `turn`, `on_command` |
| P6 부저: 호출이 모두 성공한 턴만 confirm 1번, 타이머 끝 alert | `turn`, `tick` |
| P7 타이머 기본값 | `execute` (`timer_default_sec`) |
| P8 조도·시각 범주 | `brightness`, `time_of_day` (`dark_below`, `night_from_hour`…) |
| P9 JSONL 로그 | `Hub.log` |
| 다이얼 전송 초당 10번, 값 바뀔 때만, 끝날 때 한 번 더 | `tick`, `finish_dial` |
| 음성 스피커 (2.8): 턴 결과 → `voice.files` 번호 → `C,VOICE` (`voice.enabled`가 false면 안 보냄). 호출 없는 답은 "이미 …"일 때만 `already`, 그 밖은 소리 없음. 장치 실패(다이얼 마지막 전송 포함)는 `fail` | `voice_key`, `Hub.speak`, `Hub.say`, 타이머 끝은 `tick` |

## 확인한 것 (12/6, 부품 없이)

- `--fake --script hub/demo_scenes.txt`: 장면 2~10이 문서대로 나옴 — 공부 모드 → "이미 공부 모드예요"(부저 없음) → 타이머 → 어두우면 수면 → idle·conf 0.42 무시 → 흔들기 remap → 블라인드 → "더 환하게" 10→40 → 다이얼 90° → 밝기 90 → 타이머 끝 alert, 자동 확인 → "응" → 끔
- 다이얼: **뒤집은 큐브도 같은 방향으로 돌리면 밝기가 같은 쪽으로**, tap(키보드)·폰 명령·5초 무회전으로 끝남
- 다이얼 경합: 옛 세션 종료가 큐에 남은 채 새 다이얼 시작 → 옛 종료 무시, 새 다이얼 유지 → "불 꺼줘"가 끔. 다이얼 중 감지된 동작이 끝난 뒤 도착 → 버림. 다이얼 동안 rec 멈춤, 끝나면 풀고 hold()
- 실패: 서보 ACK 없음 → "블라인드가 응답하지 않아요"(부저 없음), 무드등 끊김 → "무드등이 연결돼 있지 않아요"
- 실제 `serial_link` 경로: 가상 시리얼 포트의 가짜 Arduino로 `I,IMU` 대기, PING·SERVO ACK 확인
- **아직 안 한 것**: 실물 Arduino, 진짜 LLM(`llm/agent.py`), 무드등 BLE. 다이얼 감도(`deg_per_step` 1.8 = 반 바퀴에 0→100)와 방향(`sign`)은 실물에서 맞춤
