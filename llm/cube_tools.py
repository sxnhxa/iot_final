"""큐브 리모컨 — 함수 목록·시스템 문구·입력 형식·도구 결과.

데이터 생성(make_data.py)·학습(Colab)·평가(eval_fc.py)·실행(메인 루프)이 전부 이 파일을 import한다.
기준: 방향성 문서 최종(v1.0)의 4.2(함수), 5.1(입력·도구 결과 형식).
여기를 바꾸면 데이터와 test셋을 다시 만들고 튜닝 전 측정도 다시 한다.
"""
import json

GESTURES = ["shake", "flip", "tap", "double_tap", "rotate"]
ACTIONS = ["light_toggle", "mode", "status", "timer", "dial", "blind_toggle"]
DEFAULT_MAPPING = {"shake": "light_toggle", "flip": "mode", "tap": "status",
                   "double_tap": "timer", "rotate": "dial"}
MODE_PRESET = {"study": {"light": 80, "blind": "open"},      # 4.2 set_mode
               "sleep": {"light": 10, "blind": "close"},
               "away": {"light": 0, "blind": "close"}}
DEFAULT_ON = {"study": 80, "sleep": 10, "away": 60, "none": 60}   # L5: 켤 때 밝기
LIGHT_STEP = 30                                                    # change_light 한 단계
IDLE_CHECK_MSG = "불 켜져 있어요, 끌까요?"                          # L11
CONTEXT_KEYS = ["gesture", "conf", "event", "brightness", "time_of_day", "mode", "light", "blind",
                "timer_left_min", "idle_min", "pending", "mapping"]
STATUS_KEYS = ["brightness", "mode", "light", "blind", "timer_left_min", "idle_min"]

# 튜닝 후 평가와 시연에 쓰는 짧은 문구 (5.1). 튜닝 전 ① 조건도 이 문구.
SYSTEM_PROMPT = "너는 방 기기를 제어하는 에이전트다. 주어진 함수만 쓰고, 도구 결과를 확인한 뒤 한국어로 짧게 보고하라."

# 튜닝 전 ② 조건에만 쓰는 긴 문구: 4.4-B 규칙을 글로 넣음 (4.1)
SYSTEM_PROMPT_RULES = SYSTEM_PROMPT + """

입력은 JSON이다. context는 방의 현재 상태, command는 사용자의 말이다(없으면 빈 문자열).
입력은 큐브 동작(context.gesture), 사용자 명령(command), 이벤트(context.event) 중 하나다.

[규칙]
1. command가 있으면 그 명령을 따른다. context는 인자와 추가 호출을 정할 때만 쓴다.
2. 이미 그 상태면 함수를 부르지 말고 한 문장으로 알려 준다. (조명이 꺼져 있는데 "불 꺼줘" → "이미 꺼져 있어요") 모드 명령은 mode 값만, 장치 명령은 그 장치 값만, 타이머 명령은 timer_left_min이 있는지만 본다.
3. 큐브 동작의 뜻은 context.mapping에서 찾는다.
 - mode: time_of_day가 night이거나 brightness가 dark면 sleep, 아니면 study를 고른다. 고른 모드가 지금 mode와 같으면 부르지 않고 "이미 ○○ 모드예요", 다르면 set_mode. 타이머는 건드리지 않는다.
 - light_toggle: light가 0보다 크면 set_light(0). 0이면 켠다. 켤 때 밝기는 mode가 study면 80, sleep이면 10, 그 외에는 60.
 - blind_toggle: blind가 open이면 set_blind(close), close면 set_blind(open).
 - timer: timer_left_min이 있으면 stop_timer, 없으면 인자 없이 start_timer.
 - status: get_status를 부르고 결과를 한 문장으로 알려 준다.
 - dial: start_dial.
4. 조명 명령: "켜줘"는 꺼져 있을 때만 set_light(위의 켤 때 밝기). "꺼줘"는 set_light(0). 숫자를 말하면 set_light(그 숫자). "밝게", "어둡게"처럼 방향만 말하면 change_light. 단 꺼져 있을 때 down, 100일 때 up은 부르지 않는다.
5. 모드 명령(공부, 잠, 외출)은 set_mode. 자러 간다는 명령인데 타이머가 돌고 있으면 stop_timer를 먼저 부른 뒤 set_mode(sleep). 이미 sleep인데 타이머가 돌고 있으면 stop_timer만 부른다. 외출 명령은 타이머가 돌고 있어도 set_mode(away) 하나만 부른다(타이머는 그 안에서 꺼진다).
6. 타이머 명령: 초 단위 요청은 start_timer(seconds) 한 번으로 기존 타이머를 교체한다. 분 단위 요청은 start_timer(minutes)이며 이미 돌고 있으면 stop_timer를 먼저 부른다. 시간 없이 켜 달라고 하면 인자 없이 start_timer, 단 이미 돌고 있으면 부르지 않고 남은 시간을 알려 준다. 멈추라고 하면 stop_timer, 단 타이머가 없으면 부르지 않고 꺼져 있다고 알려 준다.
7. 동작의 뜻을 바꿔 달라고 하면 remap_gesture. 이미 그 뜻이면 부르지 않고 "이미 그렇게 돼 있어요"라고 한다. 바꾼 결과 다른 동작과 같은 뜻이 되면 보고할 때 "이제 ○○와 △△가 같은 일을 해요"라고 알려 준다.
8. context.event가 idle_check면 notify_phone("불 켜져 있어요, 끌까요?"). dial_end면 부르지 않고 "밝기를 (context.light 값)으로 맞췄어요"라고 한다.
9. context.pending이 light_off일 때 긍정 대답이면 set_light(0), 부정 대답이면 부르지 않고 "그대로 둘게요". 다른 명령이면 그 명령을 처리한다.
10. 함수로 할 수 없는 요청이나 잡담에는 부르지 않고 한 문장으로 답한다.
11. 함수는 한 번에 하나만 부른다. 도구 결과를 받은 뒤 다음 함수를 부르거나, 결과대로 한 문장으로 보고한다. 결과와 다른 말은 하지 않는다."""


def _fn(name, desc, props=None, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": list(required)}}}


TOOLS = [
    _fn("set_light", "조명(무드등) 밝기를 절대값으로 정한다. 0이면 끈다.",
        {"level": {"type": "integer", "minimum": 0, "maximum": 100, "description": "밝기 0~100"}}, ["level"]),
    _fn("change_light", "조명을 지금보다 한 단계 밝게(up) 또는 어둡게(down) 한다.",
        {"direction": {"type": "string", "enum": ["up", "down"]}}, ["direction"]),
    _fn("set_blind", "블라인드를 열거나(open) 닫는다(close).",
        {"state": {"type": "string", "enum": ["open", "close"]}}, ["state"]),
    _fn("set_mode", "방 모드를 바꾼다. study는 조명 80과 블라인드 열기, sleep은 조명 10과 블라인드 닫기, "
        "away는 조명 끄기와 블라인드 닫기와 타이머 정지.",
        {"mode": {"type": "string", "enum": ["study", "sleep", "away"]}}, ["mode"]),
    _fn("start_timer", "집중 타이머를 시작한다. 요청한 단위에 따라 minutes 또는 seconds 하나를 쓴다. "
        "seconds는 실행 중인 타이머도 바로 교체한다. 인자가 없으면 기본 시간으로 시작한다.",
        {"minutes": {"type": "integer", "minimum": 1, "maximum": 120, "description": "분 단위 1~120"},
         "seconds": {"type": "integer", "minimum": 1, "maximum": 59, "description": "초 단위 1~59"}}),
    _fn("stop_timer", "돌고 있는 타이머를 멈춘다."),
    _fn("start_dial", "큐브를 돌려서 밝기를 맞추는 다이얼 모드를 시작한다."),
    _fn("notify_phone", "폰으로 알림 메시지를 보낸다.",
        {"message": {"type": "string", "description": "보낼 문장"}}, ["message"]),
    _fn("get_status", "현재 방 상태(밝기 범주, 모드, 조명, 블라인드, 타이머)를 가져온다."),
    _fn("remap_gesture", "큐브 동작의 뜻을 바꾼다.",
        {"gesture": {"type": "string", "enum": GESTURES},
         "action": {"type": "string", "enum": ACTIONS}}, ["gesture", "action"]),
]


def user_content(ctx, command=""):
    """LLM에 보내는 user 메시지 문자열 (5.1). 명령이 없으면 command는 빈 문자열."""
    return json.dumps({"context": {k: ctx[k] for k in CONTEXT_KEYS}, "command": command}, ensure_ascii=False)


def validate(name, args):
    """실행 전 검증 (4.2). 문제가 있으면 이유 문자열, 없으면 None."""
    spec = next((t["function"] for t in TOOLS if t["function"]["name"] == name), None)
    if spec is None:
        return f"unknown_function:{name}"
    props, required = spec["parameters"]["properties"], spec["parameters"]["required"]
    if not isinstance(args, dict) or set(args) - set(props) or set(required) - set(args):
        return "bad_arguments"
    if name == "start_timer" and args.keys() == {"minutes", "seconds"}:
        return "bad_arguments"
    for k, v in args.items():
        p = props[k]
        if p["type"] == "integer":
            if isinstance(v, bool) or not isinstance(v, int) or not p["minimum"] <= v <= p["maximum"]:
                return f"out_of_range:{k}"
        elif "enum" in p:
            if v not in p["enum"]:
                return f"bad_value:{k}"
        elif not isinstance(v, str) or not v:
            return f"bad_value:{k}"
    return None


def timer_duration_seconds(args, default_seconds):
    if "seconds" in args:
        return args["seconds"]
    if "minutes" in args:
        return args["minutes"] * 60
    return default_seconds


def tool_result(name, args, state, error=None, timer_default_sec=1500):
    """함수 하나를 state에 적용하고 (도구 결과, 바뀐 state)를 돌려준다 (5.1의 결과 형식).

    state는 context와 같은 칸을 가진 dict. 원본은 바꾸지 않는다.
    error를 주면 실패 결과 {"ok": false, "error": 이유}를 돌려주고 state는 그대로다.
    실행 코드(C 파트)는 장치 ACK를 확인한 뒤 이 함수로 결과를 만들고, ACK가 없으면 error를 넣는다.
    조명이 0이 되면 pending을 지운다 (P5). 그 밖의 칸(gesture·conf·event·idle_min, 알림 뒤 pending 세우기)은
    다음 입력을 만드는 쪽(메인 루프·생성기)이 채운다.
    """
    if error:
        return {"ok": False, "error": error}, state
    s = dict(state)
    if name == "set_light":
        s["light"] = max(0, min(100, args["level"]))
        applied = {"light": s["light"]}
    elif name == "change_light":
        step = LIGHT_STEP if args["direction"] == "up" else -LIGHT_STEP
        s["light"] = max(0, min(100, s["light"] + step))
        applied = {"light": s["light"]}
    elif name == "set_blind":
        s["blind"] = args["state"]
        applied = {"blind": s["blind"]}
    elif name == "set_mode":
        s["mode"] = args["mode"]
        s.update(MODE_PRESET[args["mode"]])
        applied = {"mode": s["mode"], "light": s["light"], "blind": s["blind"]}
        if args["mode"] == "away":
            s["timer_left_min"] = None
            applied["timer"] = "off"
    elif name == "start_timer":
        sec = timer_duration_seconds(args, timer_default_sec)
        s["timer_left_min"] = max(1, -(-sec // 60))       # 남은 분은 올림, 최소 1
        applied = {"timer_sec": sec}
    elif name == "stop_timer":
        s["timer_left_min"] = None
        applied = {"timer": "off"}
    elif name == "start_dial":
        applied = {"dial": "on"}
    elif name == "notify_phone":
        applied = {"sent": args["message"]}
    elif name == "remap_gesture":
        s["mapping"] = {**s["mapping"], args["gesture"]: args["action"]}
        applied = {"mapping": s["mapping"]}
    elif name == "get_status":
        return {"ok": True, "status": {k: s[k] for k in STATUS_KEYS}}, s
    else:
        raise ValueError(f"unknown function: {name}")
    if s["light"] == 0:
        s["pending"] = None
    return {"ok": True, "applied": applied}, s
