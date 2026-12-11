"""규칙 코드 자체 검사: 방향성 문서 4.3 표(LLM이 판단하는 25행)와 8장 시연 장면을 그대로 넣어 본다.
실행: python test_rules.py   (전부 맞으면 '통과' 출력, 하나라도 틀리면 AssertionError)
4.3의 'idle 또는 conf 0.6 미만' 행은 LLM을 부르지 않는 Python 규칙(P1)이라 여기서 뺀다.
"""
from cube_tools import DEFAULT_MAPPING, IDLE_CHECK_MSG, TOOLS, tool_result, user_content, validate
from rules import decide, report

BASE = {"gesture": None, "conf": None, "event": None, "brightness": "bright", "time_of_day": "day",
        "mode": "none", "light": 0, "blind": "open", "timer_left_min": None, "idle_min": 3,
        "pending": None, "mapping": dict(DEFAULT_MAPPING)}
WEATHER = "날씨는 모르지만 방 상태는 알려드릴 수 있어요."
BLIND_MAP = {**DEFAULT_MAPPING, "shake": "blind_toggle"}


def ctx(**kw):
    c = {**BASE, **kw}
    if c["gesture"]:
        c["conf"] = 0.9
    return c


def run(c, intent=None, timer_default_sec=1500):
    """정답 호출을 순서대로 적용하고 (호출 목록, 마지막 말, 바뀐 상태)를 돌려준다."""
    calls, say = decide(c, intent)
    state, results = c, []
    for name, args in calls:
        assert validate(name, args) is None, (name, args)
        res, state = tool_result(name, args, state, timer_default_sec=timer_default_sec)
        results.append(res)
    if calls:
        say = report(c, intent, calls, results)
    return calls, say, state


# (설명, context, intent, 기대 호출, 기대 문장 또는 None)
ROWS = [
    ("flip 낮·밝음·none", ctx(gesture="flip"), None, [("set_mode", {"mode": "study"})], "밝아서 공부 모드로 바꿨어요."),
    ("flip 낮·밝음·이미 study", ctx(gesture="flip", mode="study", light=80), None, [], "이미 공부 모드예요."),
    ("flip 어두움·study", ctx(gesture="flip", brightness="dark", mode="study", light=80), None,
     [("set_mode", {"mode": "sleep"})], "어두워서 수면 모드로 전환했어요."),
    ("flip 밤·어두움·이미 sleep", ctx(gesture="flip", brightness="dark", time_of_day="night", mode="sleep", light=10),
     None, [], "이미 수면 모드예요."),
    ("shake 조명 켜짐", ctx(gesture="shake", light=80), None, [("set_light", {"level": 0})], "불 껐어요."),
    ("shake 조명 꺼짐·sleep", ctx(gesture="shake", mode="sleep"), None, [("set_light", {"level": 10})], None),
    ("shake 매핑 blind_toggle·닫힘", ctx(gesture="shake", mapping=BLIND_MAP, blind="close"), None,
     [("set_blind", {"state": "open"})], "블라인드를 열었어요."),
    ("double_tap 타이머 꺼짐", ctx(gesture="double_tap"), None, [("start_timer", {})], "25분 타이머를 시작했어요."),
    ("idle_check", ctx(event="idle_check", idle_min=60, light=80), None,
     [("notify_phone", {"message": IDLE_CHECK_MSG})], None),
    ("응 + pending", ctx(pending="light_off", light=80), ("yes",), [("set_light", {"level": 0})], "불 껐어요."),
    ("아니 + pending", ctx(pending="light_off", light=80), ("no",), [], "그대로 둘게요."),
    ("나 나갈게", ctx(), ("mode", "away"), [("set_mode", {"mode": "away"})], None),
    ("공부할래 밤·어두움·sleep", ctx(brightness="dark", time_of_day="night", mode="sleep", light=10),
     ("mode", "study"), [("set_mode", {"mode": "study"})], None),
    ("좀 어둡게 밝기 80", ctx(light=80), ("light_change", "down"), [("change_light", {"direction": "down"})], None),
    ("좀 어둡게 꺼짐", ctx(), ("light_change", "down"), [], "이미 꺼져 있어요."),
    ("좀 밝게 밝기 10", ctx(light=10), ("light_change", "up"), [("change_light", {"direction": "up"})], None),
    ("25분 집중 타이머 꺼짐", ctx(), ("timer_start", 25), [("start_timer", {"minutes": 25})], None),
    ("25분 집중 타이머 진행 중", ctx(timer_left_min=10), ("timer_start", 25),
     [("stop_timer", {}), ("start_timer", {"minutes": 25})], None),
    ("3초 타이머로 교체", ctx(timer_left_min=10), ("timer_start_seconds", 3),
     [("start_timer", {"seconds": 3})], "기존 타이머를 끄고 3초 타이머를 새로 시작했어요."),
    ("잘래 타이머 진행·study", ctx(mode="study", light=80, timer_left_min=10), ("mode", "sleep"),
     [("stop_timer", {}), ("set_mode", {"mode": "sleep"})], None),
    ("잘래 이미 sleep·타이머 진행", ctx(mode="sleep", light=10, timer_left_min=10), ("mode", "sleep"),
     [("stop_timer", {})], "이미 수면 모드라 타이머만 껐어요."),
    ("잘래 이미 sleep·타이머 없음", ctx(mode="sleep", light=10), ("mode", "sleep"), [], "이미 수면 모드예요."),
    ("흔들기를 블라인드로", ctx(), ("remap", "shake", "blind_toggle"),
     [("remap_gesture", {"gesture": "shake", "action": "blind_toggle"})], None),
    ("흔들기를 블라인드로 (이미)", ctx(mapping=BLIND_MAP), ("remap", "shake", "blind_toggle"), [], "이미 그렇게 돼 있어요."),
    ("불 꺼줘 이미 꺼짐", ctx(), ("light_off",), [], "이미 꺼져 있어요."),
    ("오늘 날씨 어때?", ctx(), ("chat", WEATHER), [], WEATHER),
]


def test_rows():
    for label, c, intent, want_calls, want_say in ROWS:
        calls, say, _ = run(c, intent)
        assert calls == want_calls, f"{label}: {calls} != {want_calls}"
        assert want_say is None or say == want_say, f"{label}: {say!r} != {want_say!r}"
        assert say, label                                    # 어떤 상황이든 마지막 말은 있어야 함


def test_demo():
    """8장 시연 장면 2·3·4·5·7·8·9를 상태를 이어 가며 따라간다 (초기화: none, 조명 끔, 블라인드 열림)."""
    s = ctx()
    calls, say, s = run({**s, "gesture": "flip"})                          # 2 밝은 방에서 뒤집기
    assert calls == [("set_mode", {"mode": "study"})] and (s["light"], s["blind"]) == (80, "open")
    calls, say, s = run({**s, "gesture": "flip"})                          # 3 한 번 더
    assert calls == [] and say == "이미 공부 모드예요."
    calls, say, s = run({**s, "gesture": "double_tap"}, timer_default_sec=75)   # 4 타이머 (시연용 75초)
    assert calls == [("start_timer", {})] and say == "1분 15초 타이머를 시작했어요." and s["timer_left_min"] == 2
    calls, say, s = run({**s, "gesture": "flip", "brightness": "dark"})    # 5 가리고 뒤집기
    assert calls == [("set_mode", {"mode": "sleep"})] and s["timer_left_min"] == 2   # 타이머는 그대로
    assert (s["light"], s["blind"]) == (10, "close")
    s = {**s, "brightness": "bright", "gesture": None, "conf": None}
    calls, say, s = run(s, ("remap", "shake", "blind_toggle"))             # 7 말로 규칙 바꾸기
    assert s["mapping"]["shake"] == "blind_toggle" and say == "흔들기를 블라인드 여닫기에 쓰도록 바꿨어요."
    calls, say, s = run({**s, "gesture": "shake", "conf": 0.9})            #   흔들기 → 블라인드 열림
    assert calls == [("set_blind", {"state": "open"})] and s["blind"] == "open"
    calls, say, s = run({**s, "gesture": None, "conf": None}, ("light_change", "up"))   # 8 더 환하게
    assert calls == [("change_light", {"direction": "up"})] and s["light"] == 40 and say == "밝기를 40으로 올렸어요."
    calls, say, s = run({**s, "gesture": "rotate", "conf": 0.9})           # 9 돌리기
    assert calls == [("start_dial", {})]
    calls, say, s = run({**s, "gesture": None, "conf": None, "event": "dial_end", "light": 65})
    assert calls == [] and say == "밝기를 65로 맞췄어요."


def test_tools():
    assert len(TOOLS) == 10
    assert validate("set_light", {"level": 101}) and validate("set_light", {}) and validate("nope", {})
    assert validate("start_timer", {}) is None and validate("start_timer", {"minutes": 25}) is None
    assert validate("start_timer", {"seconds": 3}) is None
    assert validate("start_timer", {"seconds": 0}) and validate("start_timer", {"seconds": 60})
    assert validate("start_timer", {"seconds": 3, "minutes": 1})
    res, _ = tool_result("start_timer", {"seconds": 3}, ctx(), timer_default_sec=600)
    assert res == {"ok": True, "applied": {"timer_sec": 3}}
    res, s = tool_result("set_mode", {"mode": "away"}, ctx(timer_left_min=5, light=80))
    assert res == {"ok": True, "applied": {"mode": "away", "light": 0, "blind": "close", "timer": "off"}}
    assert s["timer_left_min"] is None
    res, s = tool_result("change_light", {"direction": "up"}, ctx(light=80))        # 범위 자르기
    assert res["applied"] == {"light": 100}
    res, s2 = tool_result("set_blind", {"state": "close"}, ctx(), error="ack_timeout")   # 실패
    assert res == {"ok": False, "error": "ack_timeout"} and s2["blind"] == "open"
    assert '"command": ""' in user_content(ctx())
    res, s = tool_result("set_light", {"level": 0}, ctx(pending="light_off", light=80))   # 꺼지면 pending 지움 (P5)
    assert s["pending"] is None


def raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def test_failures():
    """실패 결과: 어떤 함수든 보고가 죽지 않고, 첫 호출이 실패하면 그 함수의 실패 문장으로 끝난다."""
    fail = {"ok": False, "error": "ack_timeout"}
    for t in TOOLS:
        name = t["function"]["name"]
        assert report(ctx(), None, [(name, {})], [fail]), name
    c = ctx(mode="study", light=80, timer_left_min=10)
    calls, _ = decide(c, ("mode", "sleep"))
    assert report(c, ("mode", "sleep"), calls, [fail]) == "타이머를 끄지 못했어요."
    ok, _ = tool_result("stop_timer", {}, c)
    assert report(c, ("mode", "sleep"), calls, [ok, fail]) == "타이머는 껐지만 장치가 응답하지 않아서 모드를 바꾸지 못했어요."
    assert raises(lambda: report(c, ("mode", "sleep"), calls, [ok]))            # 실패 없이 결과가 모자람
    # 실행 중에 안 생기는 입력과 범위 밖 숫자는 정답을 내지 않고 멈춘다
    assert raises(lambda: decide(ctx(pending="light_off"), ("yes",)))
    assert raises(lambda: decide(ctx(event="idle_check", idle_min=60)))
    assert raises(lambda: decide(ctx(event="idle_check", idle_min=60, light=10, mode="sleep")))
    assert raises(lambda: decide(ctx()))
    assert raises(lambda: decide(ctx(light=50), ("light_set", 150)))
    assert raises(lambda: decide(ctx(), ("timer_start", 180)))


if __name__ == "__main__":
    test_rows()
    test_demo()
    test_tools()
    test_failures()
    print(f"통과: 4.3 표 {len(ROWS)}행 + 시연 장면 + 도구 결과 + 실패 처리")
