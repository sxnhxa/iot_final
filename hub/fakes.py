"""부품·팀원 모듈이 없을 때 대신 쓰는 가짜들. 모양은 선우 문서 0절·찬희 모듈과 같다.

- FakeSerial : Arduino 대역. 명령에 바로 ACK, IMU 100Hz를 만들어 냄(가만히 / turn으로 돌리기 / flip_cube)
- FakeLight  : 무드등 대역 (light.set(level, color) → None 또는 이유)
- FakeMQTT   : mqtt_link 대역 (start(on_cmd), publish(topic, text))
- rules_run_turn : llm/agent.py의 run_turn 대역. LLM 대신 선우의 정답 규칙(llm/rules.py)으로 판단
                   → 메인 루프가 맞는지 LLM 없이 확인할 수 있음. 명령 문장은 간단한 낱말 규칙으로 해석
"""
import re
import threading
import time

import numpy as np

from hub.stt import timer_seconds_command
from llm.cube_tools import tool_result, validate
from llm import rules


class FakeSerial:
    def __init__(self, log=print):
        self.log = log
        self.light_raw = 700                 # 밝은 방
        self.fail = set()                    # 여기 넣은 대상은 ACK 안 옴 (실패 시험)
        self.up = np.array([0.0, 0.0, 1.0])  # 센서 기준 '위' 방향
        self.w_world, self.rot_until = 0.0, 0.0
        self.port = "fake"
        self.voice_playing = False
        self.bad_lines = 0

    def start(self, on_imu):
        self.on_imu = on_imu
        threading.Thread(target=self._imu_loop, daemon=True, name="fake-imu").start()
        return self

    def _imu_loop(self):
        rng = np.random.default_rng(0)
        nxt = time.time()
        while True:
            nxt += 0.01
            now = time.time()
            w = self.w_world if now < self.rot_until else 0.0
            acc = self.up + rng.normal(0, 0.01, 3)
            gyr = w * self.up + rng.normal(0, 0.8, 3)
            self.on_imu(now, [int(v) for v in np.r_[acc * 4096, gyr * 32.8]])
            time.sleep(max(0.0, nxt - time.time()))

    def turn(self, deg, sec=1.0):
        """세상 기준 수직축으로 deg도 돌리기 (+는 위에서 봐서 반시계)."""
        self.w_world = deg / sec
        self.rot_until = time.time() + sec

    def flip_cube(self):
        self.up = -self.up

    def command(self, target, value=None):
        self.log(f"   [Arduino] C,{target}" + (f",{value}" if value is not None else ""))
        if target in self.fail:
            time.sleep(0.05)
            return "ack_timeout"
        time.sleep(0.003)
        return None

    def close(self):
        pass


class FakeLight:
    def __init__(self, log=print):
        self.log, self.fail = log, False

    def connect(self):
        return "ble_not_connected" if self.fail else None

    def set(self, level, color=None):
        if self.fail:
            return "ble_not_connected"
        self.log(f"   [무드등] 밝기 {level}" + (f" 색 {tuple(color)}" if color else ""))
        return None


class FakeMQTT:
    def __init__(self, log=print):
        self.log = log

    def start(self, on_cmd):
        self.on_cmd = on_cmd
        return self

    def publish(self, topic, text):
        self.log(f"   [폰] {topic}: {text}")


# ---------------- run_turn 대역 (정답 규칙) ----------------
G_WORDS = [("두 번 두드리기", "double_tap"), ("두번 두드리기", "double_tap"), ("두드리기", "tap"),
           ("흔들기", "shake"), ("뒤집기", "flip"), ("돌리기", "rotate")]
A_WORDS = [("블라인드", "blind_toggle"), ("타이머", "timer"), ("다이얼", "dial"), ("모드", "mode"),
           ("상태", "status"), ("불", "light_toggle"), ("조명", "light_toggle")]
YES = {"응", "어", "그래", "좋아", "네", "ㅇㅇ", "꺼줘", "응 꺼줘"}
NO = {"아니", "아니야", "됐어", "그냥 둬", "ㄴㄴ"}


def parse_command(text):
    """폰 명령 문장 → rules.py intent. 시연 문장 정도만 알아듣는 단순 규칙 (진짜는 LLM이 함)."""
    t = text.strip()
    if t in YES:
        return ("yes",)
    if t in NO:
        return ("no",)
    seconds = timer_seconds_command(t)
    if seconds is not None:
        return ("timer_start_seconds", seconds)
    if "바꿔" in t:
        hit = next(((k, v) for k, v in G_WORDS if k in t), None)
        if hit:
            rest = t.replace(hit[0], "", 1)                 # 동작 낱말을 빼고 남은 데서 의미 낱말 찾기
            a = next((v for k, v in A_WORDS if k in rest), None)
            if a:
                return ("remap", hit[1], a)
    num = re.search(r"(\d+)\s*분", t)
    if "타이머" in t or "집중" in t:
        if any(w in t for w in ("멈춰", "꺼", "정지", "그만")):
            return ("timer_stop",)
        return ("timer_start", int(num.group(1)) if num else None)
    if "공부" in t:
        return ("mode", "study")
    if any(w in t for w in ("잘래", "잘게", "수면", "자러")):
        return ("mode", "sleep")
    if any(w in t for w in ("외출", "나갈게", "나간다")):
        return ("mode", "away")
    if "블라인드" in t:
        return ("blind", "close" if "닫" in t else "open")
    lv = re.search(r"밝기\s*(\d+)", t)
    if lv:
        return ("light_set", max(0, min(100, int(lv.group(1)))))
    if any(w in t for w in ("환하게", "밝게")):
        return ("light_change", "up")
    if "어둡게" in t:
        return ("light_change", "down")
    if "꺼" in t:
        return ("light_off",)
    if "켜" in t:
        return ("light_on",)
    if "상태" in t or "어때" in t:
        return ("status",)
    return ("chat", "그건 제가 할 수 없어요.")


def rules_run_turn(ctx, command, execute, timer_default_sec=1500):
    """선우 문서 0절 run_turn과 같은 모양: {"say", "calls": [(name, args, 결과)], "state", "ms"}."""
    t0 = time.perf_counter()
    intent = parse_command(command) if command else None
    try:
        calls, say = rules.decide(ctx, intent)
    except ValueError as e:
        return {"say": f"(규칙 대역이 처리 못 함: {e})", "calls": [], "state": dict(ctx),
                "ms": round((time.perf_counter() - t0) * 1000, 1)}
    state, done, results = dict(ctx), [], []
    for name, args in calls:
        err = validate(name, args) or execute(name, args)
        res, state = tool_result(name, args, state, error=err, timer_default_sec=timer_default_sec)
        done.append((name, args, res))
        results.append(res)
        if not res["ok"]:
            break
    if calls:
        say = rules.report(ctx, intent, calls, results)
    return {"say": say, "calls": done, "state": state, "ms": round((time.perf_counter() - t0) * 1000, 1)}

