"""4.4-B 정답 규칙을 코드로 옮긴 것. 데이터 생성기는 정답을 여기서만 받는다.

decide(ctx, intent) -> (calls, say)
    calls: [(함수 이름, 인자 dict), ...]  순서대로 하나씩 부른다 (0~2개)
    say:   호출이 없을 때 할 말. 호출이 있으면 None (보고는 report()가 도구 결과로 만든다)
intent: 명령의 뜻을 적은 튜플. 생성기가 문장을 만들 때 같이 정한다. 동작·이벤트 입력이면 None.
    ("mode", "study|sleep|away")   ("light_on",)  ("light_off",)  ("light_set", 숫자)  ("light_change", "up|down")
    ("blind", "open|close")        ("timer_start", 분 또는 None)  ("timer_stop",)      ("status",)
    ("remap", 동작, 의미)           ("yes",)  ("no",)              ("chat", 대답 문장)
"""
from cube_tools import DEFAULT_ON, GESTURES, IDLE_CHECK_MSG, validate

MODE_KO = {"study": "공부", "sleep": "수면", "away": "외출"}
MODE_DONE = {"study": "공부 모드로 바꿨어요", "sleep": "수면 모드로 전환했어요", "away": "외출 모드로 바꿨어요"}
GESTURE_KO = {"shake": "흔들기", "flip": "뒤집기", "tap": "두드리기", "double_tap": "두 번 두드리기", "rotate": "돌리기"}
ACTION_KO = {"light_toggle": "조명 켜고 끄기", "mode": "모드 전환", "status": "상태 확인",
             "timer": "타이머", "dial": "밝기 다이얼", "blind_toggle": "블라인드 여닫기"}
FAIL_SAY = {"set_light": "무드등이 연결돼 있지 않아요.", "change_light": "무드등이 연결돼 있지 않아요.",   # v1.0 5.1
            "set_blind": "블라인드가 응답하지 않아요.", "set_mode": "장치가 응답하지 않아서 모드를 바꾸지 못했어요.",
            "notify_phone": "폰 알림을 보내지 못했어요.", "start_timer": "타이머를 시작하지 못했어요.",
            "stop_timer": "타이머를 끄지 못했어요.", "start_dial": "다이얼 모드를 켜지 못했어요.",
            "get_status": "상태를 가져오지 못했어요.", "remap_gesture": "동작 뜻을 바꾸지 못했어요."}
NO_PENDING_SAY = "지금은 여쭤본 게 없어요."


def ro(n):
    """숫자 뒤 조사: 30으로, 25로."""
    return "으로" if n % 10 in (0, 3, 6) else "로"


def decide(ctx, intent=None):
    """정답 호출과 할 말. 실행 중에 안 생기는 입력이면 ValueError (생성기가 잘못 뽑았을 때 바로 드러나게)."""
    if ctx["pending"] == "light_off" and ctx["light"] == 0:
        raise ValueError("pending=light_off인데 조명이 꺼져 있음 (P5에서 안 생기는 상태)")
    if ctx["event"] == "idle_check" and (ctx["light"] == 0 or ctx["mode"] == "sleep"):
        raise ValueError("idle_check는 조명이 켜져 있고 수면 모드가 아닐 때만 옴 (P5)")
    if not (intent or ctx["event"] or ctx["gesture"]):
        raise ValueError("동작·명령·이벤트가 모두 없음")
    calls, say = _decide(ctx, intent)
    for name, args in calls:
        if validate(name, args):
            raise ValueError(f"범위 밖 호출 {name}{args}: {validate(name, args)} (이런 명령은 만들지 않는다)")
    return calls, say


def _decide(ctx, intent):
    if intent:                                             # L1 명령이 먼저
        return _command(ctx, intent)
    if ctx["event"] == "idle_check":                       # L11
        return [("notify_phone", {"message": IDLE_CHECK_MSG})], None
    if ctx["event"] == "dial_end":                         # L13
        return [], f"밝기를 {ctx['light']}{ro(ctx['light'])} 맞췄어요."
    return _action(ctx, ctx["mapping"][ctx["gesture"]])    # L3


def _action(ctx, action):
    if action == "mode":                                   # L4 (타이머는 건드리지 않음, L2)
        pick = "sleep" if ctx["time_of_day"] == "night" or ctx["brightness"] == "dark" else "study"
        if pick == ctx["mode"]:
            return [], f"이미 {MODE_KO[pick]} 모드예요."
        return [("set_mode", {"mode": pick})], None
    if action == "light_toggle":                           # L5
        return [("set_light", {"level": 0 if ctx["light"] > 0 else DEFAULT_ON[ctx["mode"]]})], None
    if action == "blind_toggle":                           # L6
        return [("set_blind", {"state": "close" if ctx["blind"] == "open" else "open"})], None
    if action == "timer":                                  # L7
        return [("stop_timer", {}) if ctx["timer_left_min"] else ("start_timer", {})], None
    if action == "status":                                 # L8
        return [("get_status", {})], None
    if action == "dial":                                   # L9
        return [("start_dial", {})], None
    raise ValueError(action)


def _command(ctx, intent):
    kind, light, timer = intent[0], ctx["light"], ctx["timer_left_min"]
    if kind == "mode":
        mode = intent[1]
        if mode == "sleep" and timer:                      # L2 (L10보다 먼저)
            if ctx["mode"] == "sleep":
                return [("stop_timer", {})], None
            return [("stop_timer", {}), ("set_mode", {"mode": "sleep"})], None
        if ctx["mode"] == mode:                            # L10: 모드 명령은 mode 값만 본다
            return [], f"이미 {MODE_KO[mode]} 모드예요."
        return [("set_mode", {"mode": mode})], None
    if kind in ("yes", "no"):
        if ctx["pending"] != "light_off":                  # 물어본 게 없으면 잡담 (L14)
            return [], NO_PENDING_SAY
        if kind == "no":                                   # L12
            return [], "그대로 둘게요."
        return [("set_light", {"level": 0})], None
    if kind == "light_on":                                 # L20
        if light > 0:
            return [], "이미 켜져 있어요."
        return [("set_light", {"level": DEFAULT_ON[ctx["mode"]]})], None
    if kind == "light_off":
        if light == 0:
            return [], "이미 꺼져 있어요."
        return [("set_light", {"level": 0})], None
    if kind == "light_set":
        if intent[1] == light:                             # L10: 장치 값이 이미 같음
            return [], "이미 꺼져 있어요." if light == 0 else "이미 그 밝기예요."
        return [("set_light", {"level": intent[1]})], None
    if kind == "light_change":                             # L18
        if intent[1] == "down" and light == 0:
            return [], "이미 꺼져 있어요."
        if intent[1] == "up" and light == 100:
            return [], "이미 가장 밝아요."
        return [("change_light", {"direction": intent[1]})], None
    if kind == "blind":                                    # L21 + L10
        if ctx["blind"] == intent[1]:
            return [], "이미 열려 있어요." if intent[1] == "open" else "이미 닫혀 있어요."
        return [("set_blind", {"state": intent[1]})], None
    if kind == "timer_start_seconds":
        return [("start_timer", {"seconds": intent[1]})], None
    if kind == "timer_start":
        minutes = intent[1]
        if minutes is None:
            if timer:                                      # L10: 시간 없이 "타이머 켜줘"
                return [], f"이미 타이머가 돌고 있어요, {timer}분 남았어요."
            return [("start_timer", {})], None
        start = ("start_timer", {"minutes": minutes})
        return ([("stop_timer", {}), start] if timer else [start]), None   # L17
    if kind == "timer_stop":
        if not timer:                                      # L10
            return [], "타이머가 꺼져 있어요."
        return [("stop_timer", {})], None
    if kind == "status":                                   # L21
        return [("get_status", {})], None
    if kind == "remap":                                    # L16
        if ctx["mapping"][intent[1]] == intent[2]:
            return [], "이미 그렇게 돼 있어요."
        return [("remap_gesture", {"gesture": intent[1], "action": intent[2]})], None
    if kind == "chat":                                     # L14
        return [], intent[1]
    raise ValueError(intent)


def _duration(sec):
    m, s = divmod(sec, 60)
    return " ".join(p for p in (f"{m}분" if m else "", f"{s}초" if s else "") if p)


def report(ctx, intent, calls, results):
    """마지막 보고 문장 (L15). 요청 값이 아니라 도구 결과 값으로 만든다 (5.1).

    호출이 실패하면 거기서 멈추고 그 함수의 실패 문장으로 끝낸다 (뒤 호출은 하지 않는다).
    그래서 results는 실패한 호출까지만 있어도 된다.
    """
    for i, ((failed, _), res) in enumerate(zip(calls, results)):
        if not res["ok"]:
            say = FAIL_SAY[failed]
            return f"타이머는 껐지만 {say}" if i and calls[0][0] == "stop_timer" else say
    if len(results) != len(calls):
        raise ValueError("실패가 없는데 호출 수와 결과 수가 다름")
    name, last = calls[-1][0], results[-1]
    ap = last.get("applied", {})
    if name == "set_mode":
        done = MODE_DONE[ap["mode"]]
        if len(calls) == 2:                                # stop_timer → set_mode(sleep)
            return f"타이머를 끄고 {done}."
        if intent:
            return f"{done}."
        if ap["mode"] == "study":
            return f"밝아서 {done}."
        return f"{'어두워서' if ctx['brightness'] == 'dark' else '밤이라서'} {done}."
    if name == "stop_timer":
        if intent and intent[0] == "mode":                 # 이미 sleep + 타이머 (L2)
            return "이미 수면 모드라 타이머만 껐어요."
        return "타이머를 껐어요."
    if name == "start_timer":
        dur = _duration(ap["timer_sec"])
        replaced = len(calls) == 2 or ("seconds" in calls[-1][1] and ctx["timer_left_min"])
        return f"기존 타이머를 끄고 {dur} 타이머를 새로 시작했어요." if replaced else f"{dur} 타이머를 시작했어요."
    if name == "set_light":
        v = ap["light"]
        if v == 0:
            return "불 껐어요."
        return f"조명을 밝기 {v}{ro(v)} 켰어요." if ctx["light"] == 0 else f"밝기를 {v}{ro(v)} 맞췄어요."
    if name == "change_light":
        v = ap["light"]
        if v > ctx["light"]:
            return "가장 밝게 했어요." if v == 100 else f"밝기를 {v}{ro(v)} 올렸어요."
        return "가장 어둡게 해서 불이 꺼졌어요." if v == 0 else f"밝기를 {v}{ro(v)} 낮췄어요."
    if name == "set_blind":
        return "블라인드를 열었어요." if ap["blind"] == "open" else "블라인드를 닫았어요."
    if name == "start_dial":
        return "다이얼 모드예요, 큐브를 돌려서 밝기를 맞추세요."
    if name == "notify_phone":
        return "폰으로 알림을 보냈어요."
    if name == "get_status":
        st = last["status"]
        mode = f"{MODE_KO[st['mode']]} 모드" if st["mode"] in MODE_KO else "모드 없음"
        light = "조명은 꺼짐" if st["light"] == 0 else f"조명은 {st['light']}"
        blind = "블라인드는 열림" if st["blind"] == "open" else "블라인드는 닫힘"
        timer = f"타이머는 {st['timer_left_min']}분 남았어요" if st["timer_left_min"] else "타이머는 꺼져 있어요"
        return f"{mode}, {light}, {blind}, {timer}."
    if name == "remap_gesture":
        new = ap["mapping"]
        g = next(k for k in GESTURES if new[k] != ctx["mapping"][k])
        same = [GESTURE_KO[k] for k in GESTURES if k != g and new[k] == new[g]]
        say = f"{GESTURE_KO[g]}를 {ACTION_KO[new[g]]}에 쓰도록 바꿨어요."
        return say + f" 이제 {GESTURE_KO[g]}와 {'·'.join(same)}가 같은 일을 해요." if same else say
    raise ValueError(name)
