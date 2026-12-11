"""LLM 한 턴 실행 (메인 루프용). 프롬프트 그리기·출력 읽기는 eval_fc와 같은 함수를 쓴다 → 채점 수치와 시연 동작이 같다.

한 턴 = 입력 하나(동작·명령·이벤트) → [함수 호출 → 실행 → 도구 결과]를 0~2번 → 보고 문장.
턴마다 [system, user(context)]에서 새로 시작하고 그 턴 안의 호출·결과만 이어 붙인다 (4.4-A P3).

사용 (llama-server를 먼저 띄운다. 젯슨에서는 -m 로컬 경로로, 인터넷 끊기 전에):
    out = run_turn(ctx, command, execute)
    ctx     : cube_tools.CONTEXT_KEYS 칸을 다 가진 dict. 지금 상태 + 이번 입력(gesture·conf 또는 event) + pending·mapping
    command : 폰 명령 문장, 없으면 ""
    execute : execute(name, args) → 장치를 실제로 움직이고 성공이면 None, 실패면 이유 문자열 (예외도 실패로 본다)
              인자 검증(validate)과 도구 결과 만들기(tool_result)는 여기서 하니 execute는 실행과 ACK 확인만 한다
    out     : {"say": 보고 문장, "calls": [(name, args, 도구 결과)], "state": 바뀐 상태, "steps": [단계별 기록], "ms": 턴 전체}
out["state"]에는 이번 입력 칸(gesture·conf·event)이 그대로 남아 있으니 다음 입력 전에 메인 루프가 지운다.
steps는 JSONL 로그(P9)에 그대로 넣는다: 모델 출력 글자, 서버 ms, 프롬프트 토큰 수, 실행한 호출과 실제 실패 이유.

모델에게 보이는 실패 이유는 학습 데이터와 같은 코드(make_data.FAIL: ble_write_failed·ack_timeout·mqtt_disconnected)로
바꾼다. 모델은 그 코드만 보고 배웠다. execute가 돌려준 실제 이유는 steps에 남긴다.
모델이 이상한 출력을 내면 실행하지 않고 턴을 끝낸다:
  깨진 호출·목록에 없는 함수·범위 밖 인자 / 한 턴에 세 번째 호출 / 같은 턴에서 같은 함수를 또 부름
  (학습 데이터는 한 턴 최대 2번이고 두 번이면 늘 서로 다른 함수다. change_light가 두 번 실행되는 걸 막는다)
  / 앞 호출이 실패했는데 또 부름 (정답 규칙: 실패하면 거기서 멈추고 실패를 보고한다, rules.report)
그때 보고 문장은 아무것도 실행 안 했으면 FALLBACK_NONE, 실행한 게 있으면 FALLBACK_DONE이다.
실패한 호출이 있으면 '처리했어요'라고 하지 않고 그 함수의 실패 문장(rules.FAIL_SAY)으로 끝낸다.

시연 보험 (기본 꺼짐): 환경 변수 CUBE_GUARD=1 또는 run_turn(guard=True).
  동작·이벤트 입력은 정답이 표(rules.decide)로 정해져 있다. 켜면 그 입력에서 모델의 호출이 표와 다를 때 표의 호출로 바꿔 실행하고
  steps에 guard로 남긴다 (모델이 낸 것, 표가 정한 것). 보고 문장은 그대로 모델이 만든다. 폰 명령(문장)은 건드리지 않는다.
  켜고 시연하면 동작 판단은 LLM이 아니라 표가 한 것이 되므로 발표에서 그렇게 밝혀야 한다. 채점(eval_fc)에는 쓰지 않는다.
"""
import json
import os
import time
from functools import lru_cache

import requests

from cube_tools import SYSTEM_PROMPT, TOOLS, tool_result, user_content, validate
from eval_fc import ask, norm, parse, renderer
from make_data import FAIL
from rules import FAIL_SAY, decide, report

URL = "http://127.0.0.1:8080"     # Windows는 localhost로 쓰면 요청마다 약 2초 늦어진다
MAX_CALLS = 2
FALLBACK_NONE = "요청을 처리하지 못했어요."
FALLBACK_DONE = "요청한 걸 처리했어요."
GUARD = os.environ.get("CUBE_GUARD") == "1"


def _fallback(calls):
    """모델 출력으로 턴을 끝낼 수 없을 때의 보고 문장. 실패한 호출이 있으면 그 실패를 말한다 (rules.report와 같은 문장)."""
    for i, (name, _, res) in enumerate(calls):
        if not res["ok"]:
            return f"타이머는 껐지만 {FAIL_SAY[name]}" if i and calls[0][0] == "stop_timer" else FAIL_SAY[name]
    return FALLBACK_DONE if calls else FALLBACK_NONE


@lru_cache(maxsize=None)
def _render(url):
    """서버에 올라간 모델 GGUF의 채팅 템플릿. 서버를 다른 모델로 다시 띄우면 프로그램도 다시 시작한다."""
    d = requests.get(f"{url}/props", timeout=30).json()
    if "chat_template" not in d:
        raise RuntimeError(f"llama-server가 아직 모델을 올리는 중이다 ({url}/health가 ok일 때까지 기다린 뒤 부른다): {d}")
    return renderer(d["chat_template"])


def run_turn(ctx, command, execute, url=URL, timer_default_sec=1500, guard=None, *, seconds_timer_only=False):
    t0 = time.perf_counter()
    render = _render(url)
    state = dict(ctx)
    plan = None                                      # 시연 보험이 켜져 있을 때만: 동작·이벤트 입력의 (정답 호출들, 호출이 없을 때 할 말)
    if (GUARD if guard is None else guard) and not command:
        try:
            plan = decide(state, None)
        except ValueError:                           # 표에 없는 입력이면 모델 출력을 그대로 쓴다
            plan = None
    prompt = SYSTEM_PROMPT
    tools = TOOLS
    if seconds_timer_only:
        tools = [tool for tool in TOOLS if tool["function"]["name"] == "start_timer"]
        prompt += (' 타이머 시간을 초 단위로 요청하면 기존 타이머 여부와 관계없이 '
                   'start_timer를 한 번 호출하고 초 숫자를 seconds 인자에 넣어라. '
                   '예: "타이머 5초로 맞춰줘" → start_timer({"seconds": 5}).')
    msgs = [{"role": "system", "content": prompt}, {"role": "user", "content": user_content(state, command)}]
    calls, steps = [], []
    while True:
        step = {}
        steps.append(step)
        try:
            text, tm = ask(url, render(msgs, tools=tools))
        except (requests.RequestException, ValueError) as e:
            step["error"] = f"LLM 요청 실패: {e}"
            say = _fallback(calls)
            break
        got = parse(text)
        step.update(text=text, server_ms=round(tm.get("prompt_ms", 0) + tm.get("predicted_ms", 0), 1),
                    prompt_tokens=tm.get("prompt_tokens"))
        if plan is not None:                         # 시연 보험: 이 단계에서 표가 정한 호출(없으면 None)과 모델 출력을 맞춰 본다
            want = plan[0][len(calls)] if len(calls) < len(plan[0]) and all(r["ok"] for _, _, r in calls) else None
            first = got[0] if got else None
            same = (first is None) == (want is None) and (
                want is None or (first[0] == want[0] and first[1] is not None and norm(first[1]) == norm(want[1])))
            if not same:
                step["guard"] = {"model": first and list(first), "rule": want and list(want)}
                if want is None:                     # 표로는 호출이 없어야 한다 → 실행하지 않고 표의 문장으로 끝낸다
                    say = report(ctx, None, plan[0], [r for _, _, r in calls]) if calls else plan[1]
                    break
                got = [want]
        if not got:
            say = text.strip() or _fallback(calls)
            break
        name, args = got[0]
        bad = ("bad_call" if args is None else validate(name, args)) or (
            "call_after_failure" if calls and not calls[-1][2]["ok"] else
            "too_many_calls" if len(calls) >= MAX_CALLS else
            "repeated_call" if any(name == c[0] for c in calls) else None)
        if bad:
            step["rejected"] = bad
            say = _fallback(calls)
            break
        try:
            reason = execute(name, args)
        except Exception as e:                       # 장치 쪽 예외로 턴이 끊기면 state가 어긋난다 → 실패로 본다
            reason = f"exception: {e!r}"
        res, state = tool_result(name, args, state, error=reason and FAIL.get(name, "failed"),
                                 timer_default_sec=timer_default_sec)
        step.update(call=[name, args], reason=reason, result=res)
        calls.append((name, args, res))
        if name == "start_timer" and "seconds" in args:
            # 몇 초짜리 타이머는 추가 추론 없이 보고하고 루프에 복귀해야 제때 울린다.
            say = report(ctx, None, [(name, args)], [res])
            break
        msgs += [{"role": "assistant", "content": "",
                  "tool_calls": [{"type": "function", "function": {"name": name, "arguments": args}}]},
                 {"role": "tool", "name": name, "content": json.dumps(res, ensure_ascii=False)}]
    return {"say": say, "calls": calls, "state": state, "steps": steps,
            "ms": round((time.perf_counter() - t0) * 1000, 1)}
