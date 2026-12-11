"""메인 루프 — 큐브 동작·폰 명령·이벤트 → LLM 한 턴 → 장치 실행 → 보고 (방향성 문서 1장, 4.4-A P1~P9, 3.3, 3.4, 7장).

    python hub/main.py --fake                 # 부품·모델 없이: 키보드로 동작·명령 넣기 (아래 '키보드 입력')
    python hub/main.py --fake --script hub/demo_scenes.txt    # 시연 8장 2~10번을 자동으로
    python hub/main.py --check                # 초기화·점검만 하고 끝 (시연 8장 0번)
    python hub/main.py                        # 실물: Arduino + 선우 rec·run_turn + 찬희 light·mqtt_link
    python hub/main.py --gestures keys        # 실물 Arduino인데 동작 모델이 아직 없을 때 (동작은 키보드로)

부품은 따로따로 가짜로 바꿀 수 있다: --serial fake / --gestures keys / --llm rules / --light fake / --mqtt fake
팀원 모듈이 아직 없으면 경고를 찍고 가짜로 돈다.
  선우: gesture/realtime.py  GestureRecognizer().push(raw6) → None | {"gesture","conf","t"}, .paused
        llm/agent.py         run_turn(ctx, command, execute) → {"say","calls","state","ms"}
  찬희: hub/light.py         set(level, color=None) → None | 이유, (있으면) connect()
        hub/mqtt_link.py     start(on_cmd), publish(topic, text)

키보드 입력 (--fake 또는 --gestures keys):
  shake / flip / tap / double_tap / rotate / idle [conf]   동작 (conf 기본 0.95)
  > 문장                                                  폰 명령 (cube/cmd로 온 것처럼)
  voice WAV경로                                           Whisper 음성 명령 (모델 옵션 필요)
  dark / bright                                           조도 (가짜 Arduino)
  night / day / now                                       시각 강제 (now = 실제 시계)
  turn 90 [초]                                            큐브를 수직축으로 돌리기 (다이얼 시험, 가짜 Arduino)
  flipcube                                                큐브 위아래 뒤집기 (가짜 Arduino)
  skip 분                                                 시계를 앞으로 (타이머·자동 확인 시험)
  lamp off / lamp on                                      무드등 연결 끊기 흉내 (가짜 무드등)
  servo off / servo on                                    서보 ACK 안 옴 흉내 (가짜 Arduino)
  wait 초 / state / quit
"""
import argparse
import importlib
import inspect
import itertools
import json
import queue
import sys
import threading
import time
import traceback
import urllib.request
from datetime import datetime
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "hub"), str(ROOT / "llm")]   # llm/rules.py가 cube_tools를 바로 import함

from llm import rules  # noqa: E402
from llm.cube_tools import CONTEXT_KEYS, DEFAULT_MAPPING, MODE_PRESET, timer_duration_seconds, tool_result, validate  # noqa: E402
from hub.dial import Dial  # noqa: E402
from hub.stt import TranscriptionError, timer_seconds_command, transcribe, voice_command  # noqa: E402

PRIO_CMD, PRIO_EVENT, PRIO_GESTURE = 0, 1, 2          # P3: 겹치면 명령 먼저
MODE_KO = {"study": "공부", "sleep": "수면", "away": "외출", "none": "없음"}
GESTURES_ALL = ["shake", "flip", "tap", "double_tap", "rotate", "idle"]
VOICE_LIGHT_INTENTS = {"불 켜줘": ("light_on",), "불 꺼줘": ("light_off",)}


def echo(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def initial_state():
    """시연 초기 상태 (8장 0번): 모드 none, 매핑 기본값, 조명 끔, 블라인드 열림 (타이머는 Hub.timer_end)."""
    return {"mode": "none", "light": 0, "blind": "open", "pending": None, "mapping": dict(DEFAULT_MAPPING)}


def voice_key(calls, say=""):
    """턴 결과 → config voice.files 키. 실패가 있으면 fail, 마지막 호출 (타이머 끄고 수면 모드 → set_mode:sleep).
    인자 하나짜리는 '이름:값'도 먼저 찾아봄. 호출 없이 말만 했으면 '이미 …'일 때만 already, 그 밖은 None(음성 없음)
    — "안녕"→"그건 제가 할 수 없어요", 소등 질문에 "아니"→"그대로 둘게요"에 '이미 그렇게 돼 있어요'가 나오지 않게."""
    if not calls:
        return "already" if say.lstrip().startswith("이미") else None
    if not all(r["ok"] for _, _, r in calls):
        return "fail"
    name, args, _ = calls[-1]
    if name == "set_light" and isinstance(args, dict) and args.get("level") == 0:
        return "light_off"
    vals = list(args.values()) if isinstance(args, dict) else []
    return f"{name}:{vals[0]}" if len(vals) == 1 and isinstance(vals[0], str) else name


class SerialLed:
    """백업 조명 (2.7): 무드등 대신 Arduino D6 LED."""
    def __init__(self, link):
        self.link = link

    def set(self, level, color=None):
        return self.link.command("LED", int(level))


class Hub:
    def __init__(self, cfg, link, light, mqtt, rec, run_turn, log_path):
        self.cfg, self.link, self.light, self.mqtt, self.rec, self.run_turn = cfg, link, light, mqtt, rec, run_turn
        self.topics = cfg["mqtt_topics"]
        self.q = queue.PriorityQueue()
        self._seq = itertools.count()
        self.busy = False
        self.stopped = False
        self.skew = 0.0                       # 'skip'으로 시계 앞당기기 (시험용)
        self.force_tod = None
        self.state = initial_state()
        self.timer_end = None
        self.last_action = self.clock()
        self.last_idle_check = None
        self.pending_since = None
        self.dial = Dial(cfg["dial"], on_end=lambda reason, gen: self.put(PRIO_EVENT, ("dial_end", (gen, reason))))
        self.dial_session = 0                 # 지금(또는 마지막) 다이얼 세션 번호 — 옛 세션의 dial_end는 무시
        self.dial_closed_at = 0.0             # 다이얼을 마무리한 시각(time.time). 이보다 먼저 감지된 동작은 버림
        self.dial_sent, self.dial_sent_at = None, 0.0
        self.dial_open = False                # 다이얼을 시작했고 아직 마무리(finish_dial) 안 함
        self.dial_ok_level = 0                # 다이얼 중 마지막으로 쓰기에 성공한 밝기
        self.applied = {}                     # 이번 턴에 장치에 실제로 적용된 값 (부분 실패 때도 상태에 반영)
        params = inspect.signature(run_turn).parameters
        self.supports_seconds_timer_only = "seconds_timer_only" in params
        self.turn_kw = {}                     # 선우 run_turn이 받는 것만 넘김
        if "timer_default_sec" in params:
            self.turn_kw["timer_default_sec"] = cfg["timer_default_sec"]
        if "url" in params and cfg.get("llm_url"):
            self.turn_kw["url"] = cfg["llm_url"].rstrip("/")
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        self.logf = open(log_path, "a", encoding="utf-8")
        self.log_path = log_path

    # ---------- 공통 ----------
    def clock(self):
        return time.time() + self.skew

    def log(self, kind, **kw):                # P9: 입력·context·호출·ACK·지연 전부 JSONL
        self.logf.write(json.dumps({"t": round(self.clock(), 3), "kind": kind, **kw}, ensure_ascii=False) + "\n")
        self.logf.flush()

    def put(self, prio, item):
        self.q.put((prio, next(self._seq), item))

    def wait_idle(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end and (self.busy or not self.q.empty()):
            time.sleep(0.02)

    # ---------- 입력 ----------
    def on_imu(self, t, raw6):                # Serial 읽는 스레드에서 100Hz로 불림
        if self.dial.active:
            self.dial.push(t, raw6)
        if self.rec is not None:
            ev = self.rec.push(raw6)
            if ev:
                self.put(PRIO_GESTURE, ("gesture", ev))

    def on_phone(self, text):                 # mqtt_link가 cube/cmd를 받으면
        self.put(PRIO_CMD, ("cmd", text))

    # ---------- 처리 스레드 (입력은 한 번에 하나, P3) ----------
    def run(self):
        while not self.stopped:
            try:
                _, _, item = self.q.get(timeout=0.05)
            except queue.Empty:
                item = None
            if item:
                self.busy = True
                try:
                    self.handle(item)
                except Exception as e:
                    echo(f"!! 처리 중 오류: {type(e).__name__}: {e}")
                    self.log("error", where=item[0], error=traceback.format_exc())
                finally:
                    self.busy = False
                    self.q.task_done()
            self.tick()

    def handle(self, item):
        kind, val = item
        if kind == "gesture":
            self.on_gesture(val)
        elif kind in ("cmd", "voice_cmd"):
            self.on_command(val, source="voice" if kind == "voice_cmd" else "phone")
        elif kind == "event" and val == "idle_check":
            if self.state["light"] > 0 and self.state["mode"] != "sleep" and not self.dial.active:
                self.turn(event="idle_check")
        elif kind == "dial_end":                                  # 이미 마무리했거나(명령이 먼저 처리) 옛 세션이면 무시
            gen, reason = val
            if self.dial_open and gen == self.dial_session:
                self.finish_dial(report=True, reason=reason)
            else:
                self.log("dial_end_stale", gen=gen, session=self.dial_session, reason=reason)

    def on_gesture(self, ev):
        g, conf = ev["gesture"], float(ev.get("conf", 1.0))
        t_det = ev.get("t")
        self.log("gesture", gesture=g, conf=round(conf, 3), dial=self.dial.active, t=t_det, infer_ms=ev.get("infer_ms"))
        if t_det is not None and not self.dial_open and t_det < self.dial_closed_at:   # 다이얼 중(돌리는 손)에 감지된 늦은 결과
            echo(f"   ({g} — 다이얼 중 감지라 무시)")
            return
        if g == "idle":                                           # P1
            echo(f"   (idle {conf:.2f} — 무시)")
            return
        if conf < self.cfg["conf_min"]:                           # P1
            echo(f"   인식 안 됨 ({g} conf {conf:.2f})")
            return
        if self.dial.active:                                      # P4: 다이얼 중엔 LLM에 안 보냄, tap은 종료
            if g == "tap" and self.dial.end("tap"):
                self.finish_dial(report=True, reason="tap")
            return
        if self.dial_open:                                        # 다이얼은 끝났는데 종료 이벤트가 아직 큐에 있음
            self.finish_dial(report=True, reason=getattr(self.dial, "reason", "still"))
        self.last_action = self.clock()
        echo(f"▶ 동작 {g} ({conf:.2f})")
        self.turn(gesture=g, conf=round(conf, 2), t_in=ev.get("t"))

    def on_command(self, text, *, source="phone"):
        self.log("command", text=text, source=source)
        label = "음성" if source == "voice" else "폰"
        echo(f"▶ {label} 명령: {text}")
        if self.dial_open:                                        # P4: 다이얼을 먼저 끝내고(보고 없이) 명령 처리
            self.dial.end("command")                              # IMU 스레드가 이미 끝냈어도(종료 이벤트가 큐에 대기) 여기서 마무리
            self.finish_dial(report=False, reason="command")      # → 큐의 dial_end는 나중에 무시됨
        self.last_action = self.clock()
        had_pending = self.state["pending"]
        self.turn(command=text, voice_input=source == "voice")
        if had_pending:                                           # P5: 다음 명령 1개를 받으면 지움
            self.state["pending"] = None

    def finish_dial(self, report, reason=None):
        if not self.dial_open:
            return
        self.dial_open = False
        self.dial_closed_at = time.time()
        if self.rec is not None:                                  # 다이얼 동안 멈춰 둔 인식을 풀고 1.5초 쉼 (선우 realtime.py 약속)
            self.rec.paused = False
            if hasattr(self.rec, "hold"):
                self.rec.hold()
        want = self.dial.level
        err = self.light.set(want)                                # 3.4: 마지막 값은 반드시 한 번 더
        if not err:
            self.dial_ok_level = want
        level = self.dial_ok_level                                # 실패하면 마지막으로 성공한 밝기가 실제 상태
        self.state["light"] = level
        if level == 0:
            self.state["pending"] = None
        self.dial_sent = None
        echo(f"   다이얼 끝 ({reason}) → 밝기 {level}" + (f" (원하던 {want} 전송 실패: {err})" if err else ""))
        self.log("dial_end", reason=reason, level=level, want=want, error=err)
        if not report:
            return
        if err:                                                   # 실패는 LLM 없이 그대로 알림 (성공처럼 말하지 않게)
            self.say(f"무드등이 응답하지 않아 밝기를 {level}에서 멈췄어요.", kind="dial_fail", error=err)
            return
        echo("▶ 이벤트 dial_end")                                # L13: event dial_end로 LLM이 한 문장
        self.turn(event="dial_end")

    def say(self, text, kind, voice="fail", **kw):
        """LLM을 거치지 않는 보고 (장치 실패 등). 폰 cube/log + 화면 + 스피커(2.8) + 로그."""
        self.mqtt.publish(self.topics["log"], text)
        echo(f"   말: {text}")
        self.log(kind, say=text, voice=self.speak(voice), **kw)

    # ---------- LLM 한 턴 ----------
    def context(self, gesture=None, conf=None, event=None):
        now = self.clock()
        ctx = {**self.state, "gesture": gesture, "conf": conf, "event": event,
               "brightness": self.brightness(), "time_of_day": self.time_of_day(),
               "timer_left_min": self.timer_left_min(), "idle_min": int((now - self.last_action) // 60),
               "mapping": dict(self.state["mapping"])}
        return {k: ctx[k] for k in CONTEXT_KEYS}

    def brightness(self):                                          # P8
        raw = self.link.light_raw
        return "bright" if raw is None else ("dark" if raw < self.cfg["dark_below"] else "bright")

    def time_of_day(self):                                         # P8
        if self.force_tod:
            return self.force_tod
        h = datetime.fromtimestamp(self.clock()).hour
        return "night" if h >= self.cfg["night_from_hour"] or h < self.cfg["night_until_hour"] else "day"

    def timer_left_min(self):                                      # 5.1: 남은 분 올림, 최소 1
        if not self.timer_end:
            return None
        return max(1, -int(-(self.timer_end - self.clock()) // 60))

    def turn(self, gesture=None, conf=None, event=None, command="", t_in=None, *, voice_input=False):
        ctx = self.context(gesture, conf, event)
        self.live = dict(ctx)
        echo(f"   context: {'어두움' if ctx['brightness'] == 'dark' else '밝음'}·{'밤' if ctx['time_of_day'] == 'night' else '낮'}, "
             f"모드 {MODE_KO[ctx['mode']]}, 조명 {ctx['light']}, 블라인드 {ctx['blind']}, "
             f"타이머 {str(ctx['timer_left_min']) + '분' if ctx['timer_left_min'] else '없음'}"
             + (f", 대기 질문 {ctx['pending']}" if ctx["pending"] else ""))
        if self.rec is not None:
            self.rec.paused = True                                  # P2 뒷부분: LLM·ACK 끝날 때까지
        t0 = time.time()
        self.applied = {}
        voice_rejected = False
        voice_timer_seconds = timer_seconds_command(command) if voice_input else None
        try:
            execute = self.execute
            if voice_input:
                intent = VOICE_LIGHT_INTENTS.get(command)
                expected_calls, _ = rules.decide(ctx, intent) if intent else ([], None)
                allowed_call = expected_calls[0] if expected_calls else None
                if voice_timer_seconds is not None:
                    allowed_call = ("start_timer", {"seconds": voice_timer_seconds})

                def execute_voice(name, args):
                    nonlocal allowed_call, voice_rejected
                    if validate(name, args) or (name, args) != allowed_call:
                        voice_rejected = True
                        self.log("voice_tool_rejected", command=command, name=name, args=args,
                                 allowed_call=allowed_call)
                        return "voice_command_mismatch"
                    allowed_call = None
                    return self.execute(name, args)

                execute = execute_voice
            turn_kw = dict(self.turn_kw)
            if voice_timer_seconds is not None and self.supports_seconds_timer_only:
                turn_kw["seconds_timer_only"] = True
            out = self.run_turn(ctx, command, execute, **turn_kw)
        except Exception as e:                                      # LLM 서버가 죽어도 루프는 계속
            self.log("error", where="run_turn", error=traceback.format_exc())
            out = {"say": f"(판단 실패: {type(e).__name__})", "calls": [], "state": ctx, "ms": None, "failed": True}
        calls = out["calls"]
        all_ok = bool(calls) and all(r["ok"] for _, _, r in calls)
        for k in ("mode", "light", "blind", "pending", "mapping"):
            self.state[k] = out["state"][k]
        self.state.update(self.applied)                             # 부분 실패: 실제로 바뀐 조명·블라인드는 반영
        if event == "idle_check" and any(n == "notify_phone" and r["ok"] for n, _, r in calls):
            self.state["pending"], self.pending_since = "light_off", self.clock()   # P5
        if self.state["light"] == 0:
            self.state["pending"] = None
        if any(n == "start_dial" and r["ok"] for n, _, r in calls):
            self.dial_session = self.dial.start(self.state["light"])
            self.dial_sent = self.dial_ok_level = self.state["light"]
            self.dial_open = True
        beep = self.link.command("BEEP", "confirm") if all_ok else "skip"   # P6: 호출이 모두 성공한 턴만 1번
        steps = out.get("steps") or []                              # 선우 agent: 단계별 모델 출력·서버 ms·실패 이유
        failed = out.get("failed") or any(st.get("error") for st in steps)   # LLM 요청 실패도 실패 음성
        voice = self.speak("fail" if failed else "dial_end" if event == "dial_end" else voice_key(calls, out["say"]))
        if self.rec is not None:
            self.rec.paused = self.dial_open                        # 다이얼 중엔 계속 멈춤 → finish_dial에서 풂
        say = out["say"]
        if voice_rejected:
            say = "확인한 음성 명령과 다른 동작을 막았어요."
        elif voice_timer_seconds is not None and not all_ok:
            say = "타이머를 설정하지 못했어요."
        self.mqtt.publish(self.topics["log"], say)                  # 7장 cube/log: 판단 이유·보고
        loop_ms = round((time.time() - (t_in or t0)) * 1000)
        echo(f"   말: {say}   (LLM {out.get('ms', '?')}ms · 전체 {loop_ms}ms)")
        self.log("turn", ctx=ctx, command=command, calls=[[n, a, r] for n, a, r in calls], say=say,
                 llm_ms=out.get("ms"), loop_ms=loop_ms, beep=beep, voice=voice, state=dict(self.state), steps=steps)

    def speak(self, key):
        """음성 스피커 (2.5·3.6): 결과 종류 → 미리 녹음한 파일 번호 → C,VOICE. 꺼져 있거나 파일이 없으면 None."""
        v = self.cfg.get("voice", {})
        if not key or not v.get("enabled"):
            return None
        files = v.get("files", {})
        n = files.get(key, files.get(key.split(":")[0]))           # set_mode:study 없으면 set_mode
        if n is None:
            return None
        err = self.link.command("VOICE", n)
        return {"key": key, "file": n, "error": err}

    def execute(self, name, args):
        """선우 run_turn이 함수마다 부름. 장치를 움직이고 ACK 확인 → 성공 None, 실패 이유 (도구 결과는 run_turn이 만듦)."""
        t0 = time.perf_counter()
        err = None
        try:
            if name in ("set_light", "change_light"):
                _, new = tool_result(name, args, self.live)
                err = self.light.set(new["light"])                  # 색은 그대로 (2.7)
                if not err:
                    self.applied["light"] = new["light"]
            elif name == "set_blind":
                err = self.link.command("SERVO", self.cfg["servo_angle"][args["state"]])
                if not err:
                    self.applied["blind"] = args["state"]
            elif name == "set_mode":
                m, p = args["mode"], MODE_PRESET[args["mode"]]
                lerr = self.light.set(p["light"], color=None if p["light"] == 0 else self.cfg["mode_color"][m])
                if not lerr:                                        # 하나만 성공해도 그 장치는 바뀐 것 → 상태에 반영
                    self.applied["light"] = self.live["light"] = p["light"]
                serr = self.link.command("SERVO", self.cfg["servo_angle"][p["blind"]])
                if not serr:
                    self.applied["blind"] = self.live["blind"] = p["blind"]
                err = lerr or serr
                if not err:
                    if m == "away":
                        self.timer_end = None
                    self.mqtt.publish(self.topics["mode"], MODE_KO[m])
            elif name == "start_timer":                              # P7: 인자 없으면 설정값
                sec = timer_duration_seconds(args, self.cfg["timer_default_sec"])
                self.timer_end = self.clock() + sec
            elif name == "stop_timer":
                self.timer_end = None
            elif name == "notify_phone":
                self.mqtt.publish(self.topics["alert"], args["message"])
            # get_status · start_dial · remap_gesture: 장치 없음 (다이얼은 턴이 끝난 뒤 시작)
        except Exception as e:
            err = f"{type(e).__name__}"
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if not err:
            _, self.live = tool_result(name, args, self.live, timer_default_sec=self.cfg["timer_default_sec"])
        echo(f"   {'✓' if not err else '✗'} {name}{json.dumps(args, ensure_ascii=False) if args else '()'}"
             f"  {ms}ms" + (f"  ({err})" if err else ""))
        self.log("call", name=name, args=args, error=err, ms=ms)
        return err

    # ---------- 시간으로 생기는 일 ----------
    def tick(self):
        now = self.clock()
        if self.timer_end and now >= self.timer_end:                # P6: 타이머 끝 → alert + 폰
            self.timer_end = None
            echo("⏰ 타이머 끝 → 부저 alert + 폰 알림")
            self.link.command("BEEP", "alert")
            self.speak("timer_end")
            self.mqtt.publish(self.topics["alert"], "타이머가 끝났어요.")
            self.log("timer_end")
        if self.dial.active:                                        # 3.4: 초당 최대 send_hz번, 값이 바뀔 때만
            lvl = self.dial.level
            if lvl != self.dial_sent and time.monotonic() - self.dial_sent_at >= 1 / self.cfg["dial"]["send_hz"]:
                if not self.light.set(lvl):
                    self.dial_ok_level = lvl
                self.dial_sent, self.dial_sent_at = lvl, time.monotonic()
        if self.state["pending"] and self.pending_since and now - self.pending_since >= self.cfg["pending_timeout_min"] * 60:
            self.state["pending"] = None                            # P5: 10분 지나면 지움
            self.log("pending_expired")
        if (not self.dial.active and self.state["light"] > 0 and self.state["mode"] != "sleep"
                and self.state["pending"] is None and now - self.last_action >= self.cfg["idle_check_min"] * 60
                and (self.last_idle_check is None or now - self.last_idle_check >= self.cfg["idle_check_every_min"] * 60)):
            self.last_idle_check = now                              # P5: 1시간에 1번까지
            echo("▶ 이벤트 idle_check (오래 안 썼는데 불이 켜져 있음)")
            self.put(PRIO_EVENT, ("event", "idle_check"))


# ---------------- 초기화·점검 (8장 0번) ----------------
def reset_and_check(hub, llm_real, fallback=()):
    """fallback: 실물을 쓰려 했는데 모듈이 없어 대역으로 바뀐 것 → 시연 준비가 안 된 것이므로 FAIL.
    대역을 직접 고른 경우(--fake, --light fake 등)만 대역 결과를 통과로 친다."""
    cfg, rows = hub.cfg, []

    def row(name, ok, detail=""):
        rows.append((name, ok))
        echo(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))

    echo("초기화·점검")
    hub.state, hub.timer_end, hub.last_action = initial_state(), None, hub.clock()
    hub.last_idle_check = hub.pending_since = None
    err = hub.link.command("PING")
    row("Arduino 연결 (PING)", err is None, f"{getattr(hub.link, 'port', '?')}" + (f" {err}" if err else ""))
    imu_ev = getattr(hub.link, "imu_ok", None)
    row("IMU (I,IMU,ok)", imu_ev is None or imu_ev.is_set(), "가짜" if imu_ev is None else "")
    if "light" in fallback:
        row("무드등 연결·끄기", False, "hub/light.py가 없어 가짜 무드등으로 바뀜 — 실물 점검 안 됨")
    else:
        conn = getattr(hub.light, "connect", None)
        err = conn() if conn else None
        err = err or hub.light.set(0)
        row("무드등 연결·끄기", err is None, err or type(hub.light).__name__)
    err = hub.link.command("SERVO", cfg["servo_angle"]["open"])
    row("블라인드 열기 (SERVO ACK)", err is None, err or "")
    err = hub.link.command("BEEP", "off")
    row("부저 끄기 (BEEP ACK)", err is None, err or "")
    if cfg.get("voice", {}).get("enabled"):
        err = hub.link.command("VOL", cfg["voice"]["volume"])
        row("음성 스피커 음량 (VOL ACK)", err is None, err or f"{cfg['voice']['volume']}/30")
    if llm_real:
        url = cfg.get("llm_url", "http://127.0.0.1:8080").rstrip("/") + "/health"
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                row("LLM 서버", r.status == 200, url)
        except Exception as e:
            row("LLM 서버", False, f"{url} {type(e).__name__} — llama-server를 -m 로컬 경로로 먼저 띄우기")
    elif "llm" in fallback:
        row("LLM", False, "llm/agent.py가 없어 규칙 대역으로 바뀜 — 실물 점검 안 됨")
    else:
        row("LLM", True, "규칙 대역 (직접 고름)")
    if "gestures" in fallback:
        row("동작 인식", False, "gesture/realtime.py 또는 동작 모델(gesture/out/model.onnx, 젯슨 엔진)이 없어 키보드로 바뀜 — 실물 점검 안 됨")
    if "mqtt" in fallback:
        row("MQTT", False, "hub/mqtt_link.py가 없어 가짜 MQTT로 바뀜 — 실물 점검 안 됨")
    elif type(hub.mqtt).__name__ == "FakeMQTT":
        row("MQTT", True, "가짜 (직접 고름)")
    else:                                                          # 찬희 mqtt_link: connected 속성 또는 is_connected()
        wait_ready = getattr(hub.mqtt, "wait_ready", None)
        if callable(wait_ready):
            ready = wait_ready(timeout=3)
            row("MQTT 브로커 연결·명령 구독", ready,
                "" if ready else "브로커 실행·주소·인증·명령 토픽 구독 권한 확인")
        else:
            f = getattr(hub.mqtt, "is_connected", None)
            conn = f() if callable(f) else getattr(hub.mqtt, "connected", None)
            row("MQTT 브로커 연결", conn is True,
                "" if conn else ("연결 안 됨 — mosquitto 실행·주소 확인" if conn is False
                                 else "연결 상태를 알 수 없음 (mqtt_link에 connected 속성 필요)"))
    now = datetime.now()
    row("젯슨 시각", now.year >= 2026, f"{now:%Y-%m-%d %H:%M} → {hub.time_of_day()} (젯슨은 부팅 때 시계가 밀림, 틀리면 sudo date -s)")
    raw = hub.link.light_raw
    row("조도", raw is not None, f"{raw} → {hub.brightness()} (기준 {cfg['dark_below']})")
    echo(f"  상태: 모드 none, 매핑 기본값, 조명 0, 블라인드 열림, 타이머 없음 · 로그 {hub.log_path}")
    hub.log("reset", rows=rows)
    return all(ok for _, ok in rows)


# ---------------- 키보드·대본 입력 ----------------
def console_voice(hub, path, lines, transcribe_wav):
    if transcribe_wav is None:
        echo("   음성 입력: --whisper-cli와 --whisper-model을 지정하세요.")
        return
    if not path:
        echo("   사용법: voice WAV경로")
        return
    try:
        transcript = transcribe_wav(path)
    except TranscriptionError as error:
        echo(f"   음성 입력 실패: {error}")
        return
    echo(f"   Whisper 전사: {transcript!r}" if transcript else "   Whisper 전사: 비어 있음")
    command = voice_command(transcript)
    if command is None:
        echo("   음성 입력 무시: 지원하는 조명·타이머 명령이 아닙니다.")
        return
    echo(f"   '{command}' 실행? yes 입력 후 Enter (그 외 취소)")
    if next(lines, "").strip().lower() == "yes":
        hub.put(PRIO_CMD, ("voice_cmd", command))
        hub.q.join()
    else:
        echo("   음성 입력 취소")


def console(hub, lines, fake_serial, fake_light, script, transcribe_wav=None):
    lines = iter(lines)
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if script:
            echo(f"$ {line}")
        w = line.split()
        try:
            if line.startswith(">"):
                hub.on_phone(line[1:].strip())
            elif w[0] == "voice":
                parts = line.split(maxsplit=1)
                console_voice(hub, parts[1] if len(parts) == 2 else "", lines, transcribe_wav)
            elif w[0] in GESTURES_ALL:
                conf = float(w[1]) if len(w) > 1 else 0.95
                hub.put(PRIO_GESTURE, ("gesture", {"gesture": w[0], "conf": conf, "t": time.time()}))
            elif w[0] in ("dark", "bright") and fake_serial:
                fake_serial.light_raw = 100 if w[0] == "dark" else 700
            elif w[0] in ("night", "day"):
                hub.force_tod = w[0]
            elif w[0] == "now":
                hub.force_tod = None
            elif w[0] == "turn" and fake_serial:
                fake_serial.turn(float(w[1]), float(w[2]) if len(w) > 2 else 1.0)
            elif w[0] == "flipcube" and fake_serial:
                fake_serial.flip_cube()
            elif w[0] == "skip":
                hub.skew += float(w[1]) * 60
            elif w[0] == "lamp" and fake_light:
                fake_light.fail = w[1] == "off"
            elif w[0] == "servo" and fake_serial:
                (fake_serial.fail.add if w[1] == "off" else fake_serial.fail.discard)("SERVO")
            elif w[0] == "wait":
                time.sleep(float(w[1]))
            elif w[0] == "state":
                hub.wait_idle()
                echo(f"   상태 {hub.state} · 타이머 {hub.timer_left_min()} · 다이얼 {hub.dial.active}")
            elif w[0] == "quit":
                break
            else:
                echo(f"   ? 모르는 입력 (dark·bright·turn·flipcube·servo는 가짜 Arduino, lamp는 가짜 무드등에서만): {line}")
        except (IndexError, ValueError):
            echo(f"   ? 형식 오류: {line}")
        if script:
            time.sleep(0.05)
            hub.wait_idle()
    hub.stopped = True


def load(modname, attr=None):
    try:
        m = importlib.import_module(modname)
        return getattr(m, attr) if attr else m
    except ImportError as e:
        if e.name and modname.split(".")[-1] in e.name:
            return None
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "hub" / "config.json"))
    ap.add_argument("--fake", action="store_true", help="전부 가짜 (부품·모델 없이)")
    ap.add_argument("--serial", help="포트 경로 또는 fake")
    ap.add_argument("--gestures", choices=["model", "keys"])
    ap.add_argument("--llm", choices=["agent", "rules"])
    ap.add_argument("--light", choices=["module", "serial", "fake"])
    ap.add_argument("--mqtt", choices=["module", "fake"])
    ap.add_argument("--script", help="키보드 입력 대신 파일의 줄을 차례로 넣고 끝냄")
    ap.add_argument("--check", action="store_true", help="초기화·점검만 하고 끝")
    ap.add_argument("--whisper-cli", type=Path, help="whisper.cpp 실행 파일 경로")
    ap.add_argument("--whisper-model", type=Path, help="한국어를 지원하는 다국어 Whisper 모델 경로")
    a = ap.parse_args()
    if bool(a.whisper_cli) != bool(a.whisper_model):
        ap.error("--whisper-cli와 --whisper-model을 함께 지정하세요.")
    transcribe_wav = None
    if a.whisper_cli:
        transcribe_wav = partial(transcribe, executable=a.whisper_cli.expanduser().resolve(),
                                 model=a.whisper_model.expanduser().resolve())
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    if a.fake:
        a.serial, a.gestures, a.llm, a.light, a.mqtt = (a.serial or "fake", a.gestures or "keys", a.llm or "rules",
                                                       a.light or "fake", a.mqtt or "fake")
    from hub import fakes

    fallback = set()                         # 실물을 쓰려다 모듈이 없어 대역으로 바뀐 것 (--check에서 FAIL)
    # 동작 인식 (선우)
    rec = None
    if (a.gestures or "model") == "model":
        GR = load("gesture.realtime", "GestureRecognizer")
        if GR:
            try:
                rec = GR()
            except Exception as e:           # 모델 파일(gesture/out/model.onnx, 젯슨 엔진)이 아직 없음 등
                echo(f"!! 동작 모델을 못 염 ({type(e).__name__}: {e}) → 동작은 키보드로")
                fallback.add("gestures")
        else:
            echo("!! gesture/realtime.py가 아직 없음 → 동작은 키보드로 (--gestures keys)")
            fallback.add("gestures")
    # 판단 (선우)
    run_turn, llm_real = fakes.rules_run_turn, False
    if (a.llm or "agent") == "agent":
        rt = load("llm.agent", "run_turn")
        if rt:
            run_turn, llm_real = rt, True
        else:
            echo("!! llm/agent.py가 아직 없음 → LLM 대신 정답 규칙(llm/rules.py)으로")
            fallback.add("llm")
    # Arduino
    fake_serial = None
    if (a.serial or cfg["serial_port"]) == "fake":
        link = fake_serial = fakes.FakeSerial(log=echo)
    else:
        from hub.serial_link import SerialLink
        link = SerialLink(a.serial or cfg["serial_port"], cfg["baud"], cfg["ack_timeout_sec"],
                          on_info=lambda line: echo(f"   [Arduino] {line}"))
    # 조명 (찬희, 백업은 Arduino LED)
    fake_light = None
    backend = a.light or ("serial" if cfg["light_backend"] == "serial" else "module")
    light = SerialLed(link) if backend == "serial" else (load("light") if backend == "module" else None)
    if light is None:
        if backend == "module":
            echo("!! hub/light.py가 아직 없음 → 가짜 무드등")
            fallback.add("light")
        light = fake_light = fakes.FakeLight(log=echo)
    # MQTT (찬희)
    mqtt = load("mqtt_link") if (a.mqtt or "module") == "module" else None
    mqtt_real = mqtt is not None
    if mqtt is None:
        if (a.mqtt or "module") == "module":
            echo("!! hub/mqtt_link.py가 아직 없음 → 가짜 MQTT (폰 명령은 키보드 '> 문장')")
            fallback.add("mqtt")
        mqtt = fakes.FakeMQTT(log=echo)

    log_path = ROOT / cfg["log_dir"] / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    hub = Hub(cfg, link, light, mqtt, rec, run_turn, log_path)
    link.start(hub.on_imu)
    try:
        if mqtt_real:
            mqtt.start(hub.on_phone, config=cfg)
        else:
            mqtt.start(hub.on_phone)
        ok = reset_and_check(hub, llm_real, fallback)
        if a.check:
            sys.exit(0 if ok else 1)

        keys = rec is None
        if a.script:
            lines = Path(a.script).read_text(encoding="utf-8").splitlines()
        elif keys or fake_serial or fake_light or isinstance(mqtt, fakes.FakeMQTT) or transcribe_wav:
            echo("키보드 입력 받는 중 (도움말: python hub/main.py -h)")
            lines = sys.stdin
        else:
            lines = None
        if lines is not None:
            threading.Thread(
                target=console, args=(hub, lines, fake_serial, fake_light, bool(a.script), transcribe_wav),
                daemon=True,
            ).start()
        hub.run()
    except KeyboardInterrupt:
        if a.check:
            sys.exit(130)
    finally:
        if mqtt_real:
            mqtt.stop()
        link.close()
        if not a.check:
            echo(f"끝. 로그: {log_path}")


if __name__ == "__main__":
    main()
