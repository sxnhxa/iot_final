# 제스처 큐브 리모컨

큐브를 흔들고 두드리고 돌리거나 말로 명령하면, Jetson Orin Nano 안의 0.6B LLM이 지금 조명·타이머·모드 상태를 보고 어떤 함수를 부를지 정해서 LED 램프와 타이머를 움직이고, 한 일을 문장으로 알려 주는 프로젝트입니다. 클라우드 없이 젯슨 한 대에서 돕니다.

- 지능형 IoT 통신시스템 2026 기말 프로젝트, 3인 팀 (강선우·김승하·백찬희)
- 시연 영상: [1분 편집본](https://github.com/sunwookang0314-stack/gesture-cube-remote/releases/tag/demo-1213) (12/13, 실물 젯슨. 팀원 강선우의 사본 레포 릴리스에 있습니다)

## 결과

팀 전체 결과입니다.

| 항목 | 결과 (측정 조건) |
|---|---|
| LLM 함수 호출 정확도 | Qwen3 0.6B 튜닝 전 18.1% → LoRA v4 98.1%, 같은 GGUF Q8_0을 젯슨에서 다시 채점해도 98.1% (test 160상황) |
| 동작 인식 1D CNN | TensorRT FP16 배치 1, test 93/95창 |
| 음성 명령 | whisper.cpp base, 받아쓰기 11/13, 함수 호출 12/12, 받아쓰기 4.4초 (12/12 젯슨, 13문장) |
| 반응 시간 | 동작 → 조명 2.1초, 동작 → 보고 문장 2.9초 (중앙값, 12/12 젯슨 실물) |
| 실물 동작 | 흔들기 10/10, 돌리기 3/3, 한 번 두드리기 8/14, 두 번 두드리기 3/7 (12/12 젯슨, 아래 "남은 문제") |

## 내가 맡은 부분 (김승하)

센서 입력부터 LLM 호출, 장치 실행, 보고까지를 하나로 잇는 허브와 Arduino 펌웨어, 젯슨 환경을 맡았습니다.

- **허브 메인 루프** (`hub/main.py`): 입력 큐(명령 > 이벤트 > 동작), LLM 호출 앞뒤의 규칙, 장치 실행과 ACK 확인, 시연 전 점검(`--check`), JSONL 로그
- **장치 연결** (`hub/serial_link.py`, `hub/dial.py`): 100Hz IMU 수신과 명령·ACK 처리, USB 재연결, 큐브를 돌린 각도로 밝기를 바꾸는 다이얼
- **마이크 음성 명령**: 녹음 → 무음 거르기 → 받아쓰기 → LLM 연결과 노트북용 말하기 버튼(`jetson/voice_button.py`). 받아쓰기 함수(`hub/stt.py`)는 백찬희가 만든 것을 썼습니다
- **Arduino UNO 펌웨어** (`firmware/cube_arduino/`): `delay()` 없는 비차단 구조와 Serial 규칙. 12/10 배선에 맞춘 v2-led4 수정은 강선우가 했습니다
- **데이터 수집** (`gesture/collect.py`, `check_file.py`, `segment.py` 첫 판): 동작 녹음, 녹음 파일 점검, 창 자르기
- **젯슨 설치·점검** (`jetson/jetson_setup.sh`, `jetson_check.sh`, `install_wheels.sh`): 빠진 것만 설치, 인터넷 없이 파이썬 패키지 설치
- **측정**: 로그 정리 도구(`hub/report_logs.py`), 12/12 젯슨 실물 측정
- 그 밖에 배선도 초안, 설계 문서, 보고서·발표자료

LLM 튜닝과 함수 정의, 동작 모델 학습·TensorRT, 큐브 제작은 강선우, 폰 MQTT와 Whisper 받아쓰기 코드, 최종 핀 연결표는 백찬희가 맡았습니다. 기여도는 셋이 1/3씩이고, 자세한 분담은 맨 아래 [8. 팀원 및 역할](#8-팀원-및-역할)에 있습니다.

## 허브가 하는 일

```
동작(IMU) ─┐
음성·글자 ─┼→ 우선순위 큐 → 거르기 → LLM 한 턴 → 장치 실행·ACK → 보고 문장·로그
이벤트 ────┘  (한 번에 하나)  (신뢰도·상태)  (함수 선택)   (실패 확인)
```

LLM은 어떤 함수를 부를지만 정하고, 빨라야 하거나 틀리면 안 되는 일은 코드가 처리합니다.

- **다이얼은 LLM을 거치지 않습니다.** LLM은 `start_dial()`로 시작만 시키고, 돌리는 동안의 밝기는 허브가 자이로 값을 적분해 바로 바꿉니다.
- **장치가 응답했을 때만 성공으로 봅니다.** ACK가 1초 안에 안 오면 실패로 처리하고, 상태에는 실제로 바뀐 값만 남깁니다.
- **부품이 없어도 돌아갑니다.** Arduino·동작 모델·LLM·MQTT를 따로따로 가짜로 바꿀 수 있어서, 팀원 모듈이 나오기 전에도 노트북에서 전체 흐름을 확인했습니다.

부품 없이 바로 돌려 보려면:

```bash
pip install numpy jinja2 requests
python3 hub/main.py --fake --script hub/check_1211.txt
```

`--fake`에서는 LLM 대신 정답 규칙(`llm/rules.py`)이 답합니다.

## 풀면서 배운 것

- **다이얼이 끝나는 순간에 다른 명령이 겹치는 문제.** 다이얼 종료 이벤트가 큐에서 기다리는 사이 명령이 먼저 처리되면, 늦게 처리된 종료가 조명을 다시 건드릴 수 있었습니다. 명령을 처리하기 전에 다이얼을 먼저 마무리하고, 다이얼마다 세션 번호를 붙여 지난 세션의 종료 이벤트는 버리게 했습니다. 팀원 코드 리뷰(PR #10)에서 나온 문제입니다.
- **말을 안 했는데 명령이 실행되는 문제.** 무음을 넣으면 Whisper가 "구독과 좋아요" 같은 문장을 지어내 LLM까지 넘어갔습니다. 최댓값 500으로 거르니 잡음(최대 547)이 통과해서, 실제 녹음을 재 보고 "크기 1000을 넘는 소리가 0.1초 미만이면 버림"으로 바꿨습니다. 문장 녹음 14개는 이 소리가 0.26~1.02초였습니다.
- **10초 타이머인데 "1분 남았어요"라고 말하는 문제.** LLM 입력은 남은 시간을 분 단위로 올림해서 넣습니다. 입력 형식을 바꾸면 학습한 데이터와 달라지므로 그대로 두고, 1분 미만일 때 허브가 보고 문장만 초로 바꿨습니다.

## 남은 문제

- 실물 두드리기 인식률(한 번 8/14, 두 번 3/7)이 test 세트(93/95창)보다 많이 낮습니다. 한 번 두드리기 14번 중 6번은 두 번 두드리기로 잘못 인식됐습니다.
- 음성 명령은 확인 단계 없이 바로 실행해서, 받아쓰기가 틀리면 틀린 대로 실행됩니다. 녹음 길이도 4초로 고정이고 받아쓰기에 4.4초가 더 걸립니다.

---

아래는 팀이 함께 쓴 README입니다 (실행 방법·핀 연결·재현 절차).

## 팀 README

> 손에 쥔 큐브를 흔들고·두드리고·돌리거나 마이크에 말하면, 젯슨 안의 작은 LLM이 지금 상황(조명·타이머·시각·모드)을 보고 조명·타이머를 알맞게 움직이고 무엇을 했는지 알려 준다. 인터넷 없이 젯슨 안에서만 돈다.
> 시연 영상: [1분 편집본](https://github.com/sunwookang0314-stack/gesture-cube-remote/releases/tag/demo-1213)

지능형 IoT 통신시스템 2026 기말 프로젝트 — Jetson Orin Nano 기반 LLM 오케스트레이터 + 딥러닝 전문가 모델 지능형 IoT 에이전트 (Perceive → Plan → Act → Report)

```
큐브 = Arduino Nano 33 BLE (보드 안 IMU BMI270) ─USB Serial─┐
Arduino UNO (LED 램프 D2~D5 · 부저 D8) ─────USB Serial─┤
USB 마이크 ──────────────────────────────────USB─┴ Jetson ─ USB-C(ssh) ─ 노트북 (글자 명령 · '말:' 줄을 스피커로)
                                            ├ 동작 인식 1D CNN (TensorRT FP16)
                                            ├ Whisper base (USB 마이크 → 글, whisper.cpp)
                                            └ Qwen3 0.6B LoRA v4 (llama-server, 함수 호출)
```

설계 전체: [`docs/AIoT_기말프로젝트_방향성_최종.md`](docs/AIoT_기말프로젝트_방향성_최종.md) · 최종 핀 연결표(12/10): [`docs/arduino-pin-connections.md`](docs/arduino-pin-connections.md) (이전 배선도 [`docs/wiring.html`](docs/wiring.html)) · 진행 상황: [`docs/TODO.md`](docs/TODO.md)

### 1. 시스템 구성

- **Jetson 모델 / JetPack 버전**: Jetson Orin Nano 8GB Super 개발자 키트 / JetPack 6.2.1 (L4T R36.4.4), Python 3.10, 전력 모드 MAXN_SUPER (`llm/results/jetson_env.txt`, `docs/점검_1209_젯슨_파이프라인.md`)
- **LLM 오케스트레이터**: Qwen3 0.6B + LoRA 튜닝(v4) → GGUF Q8_0 → `llama-server`. 같은 test 160상황 함수 호출 정확도 튜닝 전 18.1%(판단 규칙을 system 문구에 넣어도 18.8%) → **튜닝 후 98.1%**, 같은 GGUF를 젯슨에서 다시 채점해도 98.1% (`llm/results/`, [`llm/README.md`](llm/README.md) "v4 결과")
- **전문가 모델(딥러닝)**: IMU 6축 100Hz 창을 받는 1D CNN 동작 분류 (`shake` `flip` `tap` `double_tap` `rotate` `idle` 6클래스, 방향성 문서 3.1) → ONNX → TensorRT FP32/FP16/INT8, 시연은 FP16 배치 1. 인식 결과(`gesture`·`conf`)는 이벤트로 LLM 입력 context에 들어가고, `flip`은 분류만 하고 허브가 거른다(`hub/config.json` `conf_min_by` flip 1.01)
- **음성 입력**: Jetson USB 마이크 → 4초 녹음 → whisper.cpp **base**(한국어 받아쓰기, CPU) → 받아쓴 글을 글자 문장 명령과 같은 길로 LLM에. 12/12 젯슨 측정 13문장: 받아쓰기 11/13 · 맞는 함수 호출 12/12 · 받아쓰기 4.4초 (tiny 2.0초·5/13, small 17초) (`jetson/voice_check.py`, [`hub/README.md`](hub/README.md) "마이크로 말해서 명령")
- **LLM에 제공하는 함수(도구) 10개** (`llm/cube_tools.py`): `set_light` `change_light` `set_blind` `set_mode` `start_timer` `stop_timer` `start_dial` `notify_phone` `get_status` `remap_gesture` (블라인드·폰은 시연에서 뺐지만 함수는 학습 데이터에 그대로 있다)
- **센서·액추에이터와 핀 연결표** — 12/10 배선, 펌웨어 `firmware/cube_arduino/cube_arduino.ino` v2-led4 맨 위 주석과 [`docs/arduino-pin-connections.md`](docs/arduino-pin-connections.md) 기준 (방향성 문서 2.5와 `docs/wiring.html`은 그 전 배선)

| 부품 | 핀 | 비고 |
|---|---|---|
| IMU BMI270 (Arduino Nano 33 BLE 보드 안, 큐브 한가운데) | 배선 없음 (보드 내부 I2C), Nano → Jetson USB | ±8g / ±1000°/s, 100Hz (`firmware/cube_nano33ble/`, 허브 `config.json` `imu_port`) |
| LED 램프 4개 (= 무드등) | UNO D2·D3·D4·D5 → 저항 → LED → GND (하나씩) | `C,LED,0~100`, 네 개가 같이 밝아짐 |
| 부저 (능동) | UNO D8 → 저항 → 부저 +, 부저 − → GND | 확인음·타이머 끝 |
| USB 마이크 | Jetson USB (ALSA `plughw:2,0`, `arecord -l`의 USB 장치) | 16kHz·모노·16비트, 4초 녹음 → Whisper. 입력 볼륨 0%면 `amixer -c 2 sset Mic 80% cap` |
| 조도센서 CdS | 뺌 (UNO A0 비어 있음, 펌웨어 `LIGHT_SENSOR=false`) | A0를 내부 풀업으로 묶어 늘 밝음(약 1023)으로 보냄 → 어두움 판단 안 함 |
| 음성 스피커 DFR1173 | 뺌 (펌웨어 핀만 D12→1kΩ→RX, TX→D11, BUSY→D10) | 말은 노트북 스피커가 읽음 (`jetson/speak_laptop.py`) |
| 서보 (블라인드) | 뺌 (12/9) | 블라인드는 허브에서 상태만 바꾸는 가상 장치 |

폰 MQTT(`hub/mqtt_link.py`, `cube/cmd`·`cube/log`)는 12/7 아이폰으로 주고받는 것까지 확인했지만, 명령은 큐브 동작이랑 음성으로 넣을 수 있고 알림은 부저랑 스피커로 나와서 시연에서는 뺐다. 허브는 `--mqtt fake`로 켜고, 폰으로 갈 메시지는 허브 화면에 `[폰]` 줄로 찍힌다.

### 2. 디렉터리 구조

```
docs/       방향성 문서(처음 설계, 뒤집기·폰 장면은 그 뒤에 뺌), TODO(진행 기록), arduino-pin-connections.md(12/10 최종 핀 연결표),
            wiring.html(그 전 배선도), cube_build.md(큐브 만들기·Nano 펌웨어 올리기), lamp.html(램프 커버), 점검·작업지시서
firmware/   cube_arduino/ — Arduino UNO 펌웨어 v2-led4 (LED D2~D5·부저 D8, Serial 규칙은 방향성 문서 2.6, delay() 없는 비차단)
            cube_nano33ble/ — 큐브 안 Arduino Nano 33 BLE 펌웨어 (IMU 100Hz를 USB Serial로)
gesture/    동작 데이터 수집(collect.py) · 자동 분할(segment.py) · 창 만들기(dataset.py) · 1D CNN 학습·ONNX 내보내기(train.py)
            TensorRT 입력 준비(prep_trt.py) · 엔진 빌드·측정(bench_trt.py) · 실시간 인식(realtime.py) · 최종 모델 설명(MODEL.md)
llm/        함수·검증·도구 결과(cube_tools.py), 정답 규칙(rules.py), 데이터 생성, 채점(eval_fc.py), 튜닝 노트북(colab/),
            Kaggle 실행 로그(kaggle_runs/), 결과(results/)
hub/        메인 루프 — 큐브 동작·음성·글자 명령·이벤트 → LLM 한 턴 → 장치 실행·ACK → 보고 (main.py, serial_link.py, dial.py, stt.py(Whisper 받아쓰기),
            fakes.py, config.json, mqtt_link.py(폰, 시연에서 끔), report_logs.py(측정 로그 정리), check_1211.txt(지금 설정 확인 대본))
jetson/     젯슨 점검(jetson_check.sh)·설치(jetson_setup.sh), Whisper 설치(whisper_setup.sh)·음성 측정(voice_check.py),
            시연 도구: hub_fifo.sh(허브 켜기)·voice_button.py/.cmd(엔터 = 말하기)·speak_laptop.py/speak_hub.cmd(노트북 스피커)
```

팀원 모듈과 맞춘 함수 모양(동작 인식 `GestureRecognizer`, `run_turn`, `mqtt_link`)은 [`hub/README.md`](hub/README.md) "팀원 모듈과 맞춘 모양".

### 3. 전문가 모델 준비

- **모델 파일 다운로드**: 시연 모델(invlag, test 95창 중 93창)은 git에 없고 릴리스 [`gesture-model-1210`](https://github.com/sxnhxa/iot_final/releases/tag/gesture-model-1210)에 있다. 아래는 레포 루트(`~/iot_final`, 5장에서 clone)에서 돌린다

```bash
gh release download gesture-model-1210 -R sxnhxa/iot_final -D final_model   # gh가 없으면 릴리스 페이지에서 파일을 직접 받는다
cd final_model && sha256sum -c SHA256SUMS.txt     # model.onnx, trt_inputs.zip, intrusion_flags_union.npy 등 파일 12개 (OK 11줄)
unzip trt_inputs.zip -d ../gesture/               # → gesture/trt_inputs/ (젯슨 엔진 빌드 입력 6개)
cp intrusion_flags_union.npy ../gesture/          # 다시 학습할 때만 필요
```

- **다시 학습해서 ONNX 만들기** (선택. 시연·측정은 릴리스 파일을 쓰니 시연용이면 건너뛴다. `gesture` 폴더, 릴리스 `intrusion_flags_union.npy`를 `gesture` 폴더에 먼저 둔다. 자세한 것은 [`gesture/MODEL.md`](gesture/MODEL.md) 5절)

```bash
pip install -r requirements.txt
python dataset.py data/raw --out data/windows.npz                      # 녹음 파일 → 1.5초 창 650개
python -c "import numpy as np; d=dict(np.load('data/windows.npz')); f=np.load('intrusion_flags_union.npy'); d['split']=np.where(f&(d['split']==0),-1,d['split']); np.savez('data/windows_notail.npz',**d)"   # 뒤 동작이 들어온 학습 창 빼기
python train.py data/windows_notail.npz --out out                      # 1D CNN(invlag) 학습 → out/model.onnx
python prep_trt.py data/windows_notail.npz out/model.onnx --out trt_inputs_retrain   # 젯슨으로 가져갈 묶음 (릴리스판 trt_inputs를 덮지 않게 다른 이름)
```

- **TensorRT 엔진 빌드** (젯슨, `trt_inputs`가 있는 `gesture` 폴더): `python3 bench_trt.py trt_inputs --out trt_results` → FP32(TF32 끔)/FP16/INT8 × 배치 1·8·32·128 엔진 12개를 만들고 정확도·지연까지 잰다. 재기 전에 `sudo jetson_clocks`로 클럭을 고정하고 LLM 서버는 꺼 둔다(`bench_trt.py` 맨 위 설명). 시연은 `trt_results/engines/fp16_b1.engine`. 엔진 찾는 순서와 주의할 점은 [`gesture/MODEL.md`](gesture/MODEL.md) 6절

### 4. LLM Fine-tuning (Colab · Kaggle)

- 노트북: [`llm/colab/`](llm/colab/) — 시연 모델(v4)은 Colab판 `finetune_qwen3-0.6b-v4.ipynb` [Open in Colab](https://colab.research.google.com/github/sxnhxa/iot_final/blob/main/llm/colab/finetune_qwen3-0.6b-v4.ipynb)와 같은 칸의 Kaggle판 `finetune_qwen3-0.6b-v4_kaggle.ipynb`. 시연용 GGUF는 Kaggle판으로 만들었고(무료 T4, 전체 6.45시간, Kaggle로 학습하는 건 교수님께 확인받음) 셀 출력은 [`llm/kaggle_runs/`](llm/kaggle_runs/)에 판마다 있다. v1~v3·FunctionGemma 노트북도 같은 폴더. 노트북은 `colab/make_notebook_v4.py`(v4)·`colab/make_notebooks.py`(v1~v3)로 만든다
- 데이터셋: `llm/data/train_v4.jsonl`(학습 10,282줄) · `dev.jsonl`+`dev_v4.jsonl`(체크포인트 고르기 300상황) · `demo_v4.jsonl`(시연 대본 모의 89상황) · `test.jsonl`(평가 160상황, 튜닝 전후 같은 것). messages 형식, 정답은 `llm/rules.py`가 만든다 (방향성 문서 5장)
- 순서: 파일 7개 업로드 → 모두 실행 → 학습(체크포인트 5개 채점, 고르는 규칙은 노트북 첫 칸) → 병합 → GGUF 변환 → **GGUF 다운로드** → 채점. 젯슨으로는 `ssh 사용자@젯슨IP 'mkdir -p ~/jetson_kit/models'`, `scp <gguf> 사용자@젯슨IP:~/jetson_kit/models/` 후 `sha256sum`이 [`llm/README.md`](llm/README.md) "젯슨에서 다시 잴 것"의 해시와 같은지 확인 (v4 `0c068fff…`)
- 시연에 쓴 GGUF는 릴리스 [`llm-v4`](https://github.com/sxnhxa/iot_final/releases/tag/llm-v4): `gh release download llm-v4 -R sxnhxa/iot_final -p "*.gguf"` (gh가 없으면 릴리스 페이지에서 직접)
- 자세한 것: [`llm/README.md`](llm/README.md)

### 5. Jetson 환경 설치

```bash
git clone https://github.com/sxnhxa/iot_final ~/iot_final && cd ~/iot_final   # 젯슨 스크립트들이 ~/iot_final 위치를 가정
bash jetson/jetson_check.sh           # 항목마다 OK/FAIL/WARN — 무엇이 모자란지
bash jetson/jetson_setup.sh           # 모자란 것만 설치 (시계 맞추기·apt·pip --user(오프라인이면 jetson/wheels)·dialout·docker 그룹·llama.cpp 도커 이미지·mosquitto·jtop)
bash jetson/whisper_setup.sh          # 음성: whisper.cpp 빌드 + 모델 tiny·base·small → build/whisper/ (sudo 없음, cmake 필요)
python3 jetson/voice_check.py --mic-test    # 음성: USB 마이크 소리 크기 확인 (3초 녹음)
```

- 교내 Wi-Fi는 로그인 페이지 때문에 설치가 막힘 → 폰 핫스팟(데이터 켬)으로. 반납 전 되돌리기는 [`jetson/README.md`](jetson/README.md)
- **llama-server** (도커, 측정·시연에 쓴 명령 그대로). GGUF는 `~/jetson_kit/models/`에 둔다(없으면 `mkdir -p ~/jetson_kit/models`, 폴더가 비어 있으면 서버가 모델을 못 찾는다). 인터넷 끊기 전에 이미지를 받아 둔다

```bash
docker run -d --name cube_demo --runtime=nvidia --network host \
  -v ~/jetson_kit/models:/models:ro \
  ghcr.io/nvidia-ai-iot/llama_cpp:r36.4-tegra-aarch64-cu126-22.04 \
  llama-server -m /models/qwen3-0.6b-cube-v4-Q8_0.gguf --jinja -c 4096 -ngl 99 --reasoning-budget 0 \
  --host 127.0.0.1 --port 8080
# 끄기: docker rm -f cube_demo
```

### 6. 실행 방법

1. 펌웨어: UNO는 Arduino IDE로 `firmware/cube_arduino/cube_arduino.ino`, 큐브 안 Nano 33 BLE는 `firmware/cube_nano33ble/`를 arduino-cli로 올린다 ([`docs/cube_build.md`](docs/cube_build.md) 4절)
2. 포트: 보드 두 개를 젯슨에 꽂고 `ls /dev/serial/by-id/`에 나온 이름을 `hub/config.json`의 `serial_port`(UNO)·`imu_port`(Nano)에 적는다 (`ACM0`·`ACM1` 번호는 꽂는 순서에 따라 바뀜, [`hub/README.md`](hub/README.md) "센서 보드가 따로일 때")
3. 동작 모델 엔진(3장)과 llama-server(5장)를 준비한 뒤 허브를 켠다

```bash
pip install pyserial numpy requests jinja2                 # 젯슨은 jetson_setup.sh가 jetson/wheels로 깔아 둠
python3 hub/main.py --check --mqtt fake                    # 시연 직전 초기화·점검 (포트·IMU·모델 경로·LLM 연결)
python3 hub/main.py --mqtt fake                            # 실물: 두 보드 + 동작 모델 + LLM + LED 램프 (폰 MQTT는 시연에서 뺌)
python3 hub/main.py --fake --script hub/check_1211.txt     # 부품·모델 없이 지금 설정(타이머 10초·뒤집기 끔) 확인, 줄마다 기대 결과
```

부품마다 가짜로 바꾸는 옵션(`--serial fake` `--gestures keys` `--llm rules` `--light fake` `--mqtt fake`)과 설정(`hub/config.json`)은 [`hub/README.md`](hub/README.md). `hub/demo_scenes.txt`는 뒤집기·폰 장면이 들어 있는 옛 대본이라 지금 설정(flip 1.01)으로 돌리면 그 장면은 인식 안 됨으로 끝난다. 지금 시연 순서는 7장 표.

#### 음성으로 명령 (마이크 + 노트북 스피커)

```bash
# 젯슨: 허브를 파이프 입력으로 켠다 (USB가 끊겨도 허브는 안 꺼짐)
PYTHONUNBUFFERED=1 setsid nohup bash jetson/hub_fifo.sh > ~/hub_console.log 2>&1 < /dev/null &
# 노트북 1: 허브 화면 + '말:' 줄을 스피커로   (윈도우: jetson\speak_hub.cmd 더블클릭)
ssh hansungai@192.168.55.1 'tail -n 0 -F ~/hub_console.log' | python3 jetson/speak_laptop.py
# 노트북 2: 엔터 = 4초 녹음 → 받아쓰기 → 바로 실행, 글자+엔터 = 그 문장을 보냄   (윈도우: jetson\voice_button.cmd)
python3 jetson/voice_button.py
```

허브 입력에 `v`를 넣어도 같다(`printf 'v\n' > ~/hub_in`). 말소리가 없으면(크기 1000 넘는 소리 0.1초 미만) 받아쓰지 않는다. 확인 단계 없이 바로 실행하므로 받아쓰기가 틀리면 틀린 대로 실행된다. 노트북에는 젯슨 SSH 키를 등록해 둔다(안 하면 엔터마다 비밀번호를 묻는다).

### 7. 검증 방법

- **테스트 시나리오** (시연 순서, 허브 `python3 hub/main.py --mqtt fake`로 실물 실행. 기대 함수 호출은 `llm/rules.py` 정답 규칙, 규칙 자체 검사는 `cd llm && python test_rules.py`)

| 입력 (센서 조건 / 명령) | 전문가 모델 결과 | 기대 함수 호출 | 기대 동작 |
|---|---|---|---|
| 큐브 흔들기 (램프 꺼짐) | `shake`, conf ≥ 0.6 | `set_light(level=60)` | 램프 60. 한 번 더 흔들면 `set_light(level=0)`로 꺼짐 |
| 두 번 두드리기 | `double_tap`, conf ≥ 0.5 | `start_timer()` (타이머 도는 중이면 `stop_timer()`) | 10초 타이머(시연 설정), 끝나면 부저 |
| 돌리기 (램프가 꺼져 있으면 흔들어 켠 뒤) | `rotate` | `start_dial()` | 다이얼 모드, 밝기는 허브가 회전을 바로 따라감. 멈추면 맞춘 밝기를 말함 |
| 한 번 두드리기 | `tap` | `get_status()` | 모드·조명·타이머를 한 문장으로 말함 |
| 들고 걷기·내려놓기 | `idle` 또는 conf < 0.6 | 없음 | 반응 없음 |
| 문장 "밝기 30으로 해줘" → "조금 더 밝았으면 좋겠어" | (글자·음성 명령) | `set_light(level=30)` → `change_light(direction="up")` | 램프 30 → 60 |
| 문장 "공부할게" → 흔들기 두 번 | `shake` ×2 | `set_mode(mode="study")` → `set_light(level=0)` → `set_light(level=80)` | 공부 모드 램프 80 → 꺼짐 → 80으로 켜짐 |
| 문장 "흔들기를 상태 확인으로 바꿔줘" → 흔들기 | `shake` | `remap_gesture(gesture="shake", action="status")` → `get_status()` | 불은 그대로, 상태를 말함 |

- **튜닝 전후 비교**: llama-server를 먼저 띄우고 `cd llm && python eval_fc.py --tag <이름> --prompt short` → `llm/results/<이름>_short.json` (<이름>은 커밋된 결과와 겹치지 않게, 예: `ft-qwen3-0.6b-v4_recheck`). 같은 test 160상황, 단계별 지표. 기대 결과: 튜닝 전 Qwen3 0.6B 18.1% → v4 98.1% (`llm/results/qwen3-0.6b_short.json`, `ft-qwen3-0.6b-v4_short.json`, 젯슨 `ft-qwen3-0.6b-v4_jetson_short.json`)
- **추론 지연·정확도**: 젯슨 `gesture` 폴더에서 `sudo jetson_clocks` 뒤 LLM 서버를 끄고 `python3 bench_trt.py trt_inputs --out trt_results` — TensorRT FP32(TF32 끔)/FP16/INT8 × 배치 1·8·32·128 엔진마다 test 정확도, onnxruntime FP32와 같은 답인지, GPU 지연(중앙값), 복사 포함 왕복, 처리량 → `trt_results/results.json`. 12/10 결과는 엔진 12개 모두 test 93/95창, 배치 1 GPU 지연 중앙값 FP32 0.64·FP16 0.78·INT8 0.62ms (클럭 고정 없이 잰 값, [`gesture/MODEL.md`](gesture/MODEL.md) 4절)
- **전체 루프 지연**: `hub/logs/*.jsonl`의 `llm_ms`·`loop_ms`, 정리는 `python hub/report_logs.py hub/logs/*.jsonl` (`--tegra`·`--md`·`--json` 옵션은 [`hub/README.md`](hub/README.md))
- **음성**: `python3 jetson/voice_check.py` — 문장 13개를 녹음해 모델별(tiny·base·small) 받아쓰기 일치·초, 받아쓴 글로 LLM 함수 호출 일치를 잰다 → `build/voice/<시각>/summary.txt`

### 8. 팀원 및 역할

| 팀원 | 담당 역할 (구체적 작업·산출물) | 기여도(%) |
|------|------|------|
| 강선우 | LLM 판단 규칙(`llm/rules.py`)·함수 정의와 실행 전 검증(`llm/cube_tools.py`)·에이전트 루프(`llm/agent.py`)·데이터 생성기(`make_data.py`)·채점기(`eval_fc.py`), Qwen3·FunctionGemma 튜닝 노트북 v1~v4, Jetson 재채점(PR #27), 동작 모델 학습·TensorRT 스크립트(`train.py`, `prep_trt.py`, `bench_trt.py`), 수집 키보드 모드·B2 소리 결합 실험, 개선 동작 모델(invlag)·`gesture/MODEL.md`, 큐브 제작·Nano 33 BLE 펌웨어(PR #18), 램프 커버 설계(`docs/lamp.html`), LED 램프 배선도 첫 판(PR #26), 12/10 배선용 UNO 펌웨어 v2-led4(PR #44), 허브 시연 설정(PR #41), 주말 젯슨 작업지시서·음성 측정 스크립트(PR #45: `jetson/voice_check.py` `whisper_setup.sh` `speak_laptop.py`), 일정 관리, 실시간 인식(`gesture/realtime.py`), Kaggle 학습 기록 정리(PR #50), 보고서 정리 | 1/3 (33.3) |
| 김승하 | Arduino 펌웨어(`firmware/cube_arduino`), 허브 메인 루프(`hub/main.py`: 판단 전후 규칙·다이얼·로그·점검·포트 두 개), 수집기·창 자르기(`gesture/collect.py`, `segment.py`, `check_file.py`), Jetson 설치·점검 스크립트(`jetson/jetson_check.sh` `jetson_setup.sh` 등), 측정 로그 정리(`hub/report_logs.py`), Roofline 한계값(`gesture/orin_peaks.json`), 배선도 초안(`docs/wiring.html`), 12/12 주말 Jetson 실물 측정(동작별 횟수·루프 시간·tegrastats·음성 받아쓰기), 남은 타이머를 초로 말하게 허브 수정(PR #46), 마이크 음성 명령·윈도우 한글 입력 우회(PR #47), 설계 문서·매핑표, 보고서·발표자료 | 1/3 (33.3) |
| 백찬희 | 폰 MQTT 연동(`hub/mqtt_link.py`, 12/7 아이폰으로 확인했고 시연에서는 뺌), 배선도 정리(PR #33·#40, 병합 전)·12/10 최종 핀 연결표(`docs/arduino-pin-connections.md`)·램프 커버 3D 출력, Whisper 받아쓰기 코드(`hub/stt.py`, PR #32·#43, 병합 전), 12/9 Jetson 파이프라인 점검·시연 문장 검증, 동작 데이터 수집(shake 79창) | 1/3 (33.3) |
| 합계 | | 100 |
