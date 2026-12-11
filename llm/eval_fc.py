"""함수 호출 채점 (방향성 문서 5.3). test.jsonl 160 상황을 llama-server에 단계별로 물어 정답과 비교한다.

채점 절차: 정답 대화의 앞부분(앞 호출과 그 도구 결과)을 넣고 다음 assistant 메시지 하나를 예측 → 모든 단계가 맞으면 그 상황 정답.
    호출 단계: 함수 이름과 인자가 정답과 같아야 맞음
    말 단계(호출 없는 상황의 답, 호출 뒤 보고): 함수를 부르지 않아야 맞음. 보고 문장 사실 일치는 사람이 채점(report_sheet.csv)
호출마다 [system, user, (그 상황의 앞 단계)]만 보낸다. 다른 상황의 대화는 넣지 않는다 (4.4-A P3).

프롬프트는 서버의 chat 기능에 맡기지 않고 여기서 만든다: 모델 GGUF에 든 템플릿을 학습 노트북(HF apply_chat_template)과
같은 방식으로 그려서 /completion에 글자 그대로 보낸다. llama-server의 chat 기능은 FunctionGemma의 앞 호출 인자를
학습 때와 다른 모양으로 그리기 때문이다 (덩어리 3 검수). 출력 해석도 여기서 한다 (깨진 호출을 bad_json으로 세려고).

사용 예 (서버를 먼저 띄운다. 모델 하나에 프롬프트 조건 2개):
    python eval_fc.py --tag qwen3-0.6b --prompt short
    python eval_fc.py --tag qwen3-0.6b --prompt rules
    python eval_fc.py --tag qwen3-0.6b --prompt short --resume     # 중간에 끊긴 측정 이어 하기
    python eval_fc.py --selftest                                   # 서버 없이 정답을 정답으로 채점해 100%인지 확인
결과: results/<tag>_<prompt>.json(요약+전체), .items.jsonl(상황마다 바로 저장), _report_sheet.csv(사람 채점표)
필요 패키지: requests, jinja2
"""
import argparse
import csv
import hashlib
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

import requests
from jinja2.ext import loopcontrols
from jinja2.sandbox import ImmutableSandboxedEnvironment

from cube_tools import SYSTEM_PROMPT, SYSTEM_PROMPT_RULES, TOOLS

TYPES = ["gesture", "command", "nocall", "multi", "remap"]
QWEN_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
FG_CALL = re.compile(r"<start_function_call>call:(\w+)\{(.*?)\}(?:<end_function_call>|$)", re.S)   # 14주차 fc_b와 같은 해석
FG_ARG = re.compile(r"(\w+):(?:<escape>(.*?)<escape>|([^,}]*))", re.S)
CALL_MARKS = ("<tool_call>", "<start_function_call>")
INT = re.compile(r"-?[0-9]+")
VERDICTS = ("no_call", "wrong_tool", "wrong_args", "bad_json", "unwanted_call", "multi_call", "error")


# ---------------- 프롬프트: HF apply_chat_template과 같은 jinja 환경 ----------------
def _env():
    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols])
    env.filters["tojson"] = lambda x, ensure_ascii=False, indent=None, separators=None, sort_keys=False: json.dumps(
        x, ensure_ascii=ensure_ascii, indent=indent, separators=separators, sort_keys=sort_keys)
    env.globals["raise_exception"] = lambda msg: (_ for _ in ()).throw(ValueError(msg))
    env.globals["strftime_now"] = lambda fmt: datetime.now().strftime(fmt)
    return env


def renderer(template):
    """messages(호출 인자는 dict, 학습 데이터 모양) → 프롬프트 글자. BOS는 서버가 붙이므로 빈 문자열."""
    tpl = _env().from_string(template)
    return lambda messages, tools=TOOLS: tpl.render(messages=messages, tools=tools, add_generation_prompt=True,
                                       enable_thinking=False, bos_token="", eos_token="")


def ask(url, prompt, max_tokens=128):
    """(모델 출력 글자, 서버 timings + 프롬프트 토큰 수). 프롬프트가 컨텍스트보다 길어 잘렸으면 ValueError."""
    body = {"prompt": prompt, "temperature": 0, "n_predict": max_tokens,
            "cache_prompt": False,                       # 캐시를 쓰면 서버가 앞서 본 프롬프트에 따라 출력이 달라짐 (재현성)
            "stop": ["<end_function_call>"]}           # FunctionGemma가 호출 뒤 안 멈추는 경우
    r = requests.post(f"{url}/completion", json=body, timeout=300)
    r.raise_for_status()
    d = r.json()
    if d.get("truncated"):
        raise ValueError(f"프롬프트가 잘림 ({d.get('tokens_evaluated')}토큰) — 서버 컨텍스트(-c, -np)를 확인")
    return d.get("content") or "", {**(d.get("timings") or {}), "prompt_tokens": d.get("tokens_evaluated")}


# ---------------- 출력 해석과 판정 ----------------
def parse(text):
    """모델 출력 글자 → [(함수 이름, 인자 dict)]. 인자를 못 읽으면 None, 호출 표시가 있는데 못 읽으면 ('?', None)."""
    calls = []
    for body in QWEN_CALL.findall(text):
        try:
            d = json.loads(body)
            args = d.get("arguments", {})                  # 인자가 없으면 빈 객체, null·[]·""는 깨진 호출
            args = json.loads(args) if isinstance(args, str) else args
            calls.append((d["name"], args if isinstance(args, dict) else None))
        except (ValueError, KeyError, TypeError, AttributeError):
            calls.append(("?", None))
    for m in FG_CALL.finditer(text):
        args, body = {}, m.group(2)
        for k, s, raw in FG_ARG.findall(body):
            v = s if s else raw.strip()
            if k in args or "<escape>" in v:               # 같은 인자 두 번(14주차와 같은 기준)·안 닫힌 escape는 깨진 호출
                args = None
                break
            args[k] = int(v) if INT.fullmatch(v) else v
        if args is not None and FG_ARG.sub("", body).replace(",", "").strip():
            args = None                                    # 인자 글자를 다 읽지 못함 (예: start_timer{25})
        calls.append((m.group(1), args))
    if sum(text.count(mark) for mark in CALL_MARKS) > len(calls):
        calls.append(("?", None))                          # 잘리거나 깨진 호출 표시가 더 있음
    return calls


def gold_calls(m):
    return [(c["function"]["name"], c["function"]["arguments"]) for c in m.get("tool_calls") or []]


def norm(args):
    """'45'와 45, 'ON'과 'on'을 같은 값으로 본다 (14주차 fc_eval과 같은 기준)."""
    out = {}
    for k, v in (args or {}).items():
        if isinstance(v, bool):
            v = str(v).lower()                             # true/false를 1/0으로 보지 않음 (validate도 거부)
        elif isinstance(v, str) and INT.fullmatch(v.strip()):
            v = int(v)
        elif isinstance(v, float) and v.is_integer():
            v = int(v)
        elif isinstance(v, str):
            v = v.strip().lower()
        out[k] = v
    return out


def grade(want, got):
    """한 단계 판정. 'ok' 또는 VERDICTS 중 하나."""
    if not want:
        return "ok" if not got else "unwanted_call"
    if not got:
        return "no_call"
    if any(a is None for _, a in got):
        return "bad_json"
    if len(got) > 1:
        return "multi_call"
    (wn, wa), (gn, ga) = want[0], got[0]
    if gn != wn:
        return "wrong_tool"
    return "ok" if norm(ga) == norm(wa) else "wrong_args"


def gold_text(m):
    """selftest용: 정답 메시지를 Qwen 형식 출력 글자로."""
    if m.get("tool_calls"):
        return "".join(f'<tool_call>\n{json.dumps({"name": n, "arguments": a}, ensure_ascii=False)}\n</tool_call>'
                       for n, a in gold_calls(m))
    return m["content"]


# ---------------- 실행과 집계 ----------------
def run_item(s, system, render, predict):
    msgs = [{"role": "system", "content": system}] + s["messages"][1:]
    steps = []
    for i, gold in enumerate(msgs):
        if gold["role"] != "assistant" or i < 2:
            continue
        want = gold_calls(gold)
        t0 = time.time()
        try:
            text, tm = predict(render(msgs[:i]) if render else None, gold)
            got = parse(text)
            verdict = grade(want, got)
        except (requests.RequestException, KeyError, ValueError, TypeError) as e:
            text, tm, got, verdict = f"(요청 실패: {e})", {}, [], "error"
        steps.append({"step": len(steps) + 1, "verdict": verdict, "sec": round(time.time() - t0, 3),
                      "server_ms": round(tm.get("prompt_ms", 0) + tm.get("predicted_ms", 0), 1),
                      "tps": tm.get("predicted_per_second", 0), "prompt_tokens": tm.get("prompt_tokens"),
                      "gold": want or gold["content"], "got": got, "text": text})
    return {"id": s["id"], "type": s["type"], "remap_kind": ("명령" if s["intent"] else "동작") if s["type"] == "remap" else None,
            "ok": all(st["verdict"] == "ok" for st in steps), "steps": steps}


def summarize(results):
    pct = lambda a, b: round(a / b * 100, 1) if b else None
    steps = [st for r in results for st in r["steps"]]
    timed = [st for st in steps if st["verdict"] != "error"] or steps     # 속도 평균은 실패한 요청을 빼고
    call_steps = [st for st in steps if isinstance(st["gold"], list)]
    say_steps = [st for st in steps if not isinstance(st["gold"], list)]
    emitted = [st for st in steps if st["got"]]
    nocall = [r for r in results if r["type"] == "nocall"]
    remap = lambda k: [r for r in results if r["remap_kind"] == k]
    ok = lambda rs: f"{pct(sum(r['ok'] for r in rs), len(rs))} ({sum(r['ok'] for r in rs)}/{len(rs)})"
    return {
        "상황 정확도(%)": pct(sum(r["ok"] for r in results), len(results)),
        "함수 이름 정확도(%)": pct(sum(st["verdict"] in ("ok", "wrong_args") for st in call_steps), len(call_steps)),
        "이름+인자 정확도(%)": pct(sum(st["verdict"] == "ok" for st in call_steps), len(call_steps)),
        "불필요 호출 비율 — 호출 불필요 상황(%)": pct(sum(r["steps"][0]["verdict"] == "unwanted_call" for r in nocall), len(nocall)),
        "불필요 호출 비율 — 말해야 할 단계 전체(%)": pct(sum(st["verdict"] == "unwanted_call" for st in say_steps), len(say_steps)),
        "JSON 파싱 성공률(%)": pct(sum(all(a is not None for _, a in st["got"]) for st in emitted), len(emitted)),
        "유형별 상황 정확도(%)": {t: pct(sum(r["ok"] for r in results if r["type"] == t),
                                     sum(r["type"] == t for r in results)) for t in TYPES},
        "매핑 변경 명령 정확도": ok(remap("명령")),
        "매핑 변경 후 동작 정확도": ok(remap("동작")),
        "오류 종류(단계 수)": {v: sum(st["verdict"] == v for st in steps) for v in VERDICTS},
        "단계 수": len(steps),
        "평균 서버 처리 ms": round(sum(st["server_ms"] for st in timed) / len(timed), 1),
        "평균 왕복 초": round(sum(st["sec"] for st in timed) / len(timed), 3),
        "평균 생성 토큰/초": round(sum(st["tps"] for st in timed) / len(timed), 1),
        "최대 프롬프트 토큰": max((st.get("prompt_tokens") or 0 for st in steps), default=0),
    }


def report_sheet(items, results, path, k=40, k_nocall=16):
    """사람 채점표. 보고 문장 사실 일치 40건(5.3) + 호출 불필요 상황의 답 16건.
    자동 채점은 말 단계에서 '호출을 안 했는지'만 보므로 문장 내용은 여기서 사람이 본다. 입력과 도구 결과를 같이 보여 준다."""
    by_id = {r["id"]: r for r in results}
    rng = random.Random(0)
    rep = [s for s in items if s["messages"][-2]["role"] == "tool"]
    noc = [s for s in items if s["type"] == "nocall"]
    pool = rng.sample(rep, min(k, len(rep))) + rng.sample(noc, min(k_nocall, len(noc)))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:          # utf-8-sig: 엑셀에서 한글이 안 깨지게
        w = csv.writer(f)
        w.writerow(["id", "유형", "입력(context·command)", "도구 결과(순서대로)", "정답 보고", "모델 보고", "사실 일치(O/X)"])
        for s in pool:
            last = by_id[s["id"]]["steps"][-1]
            tools = " / ".join(f"{m['name']} → {m['content']}" for m in s["messages"] if m["role"] == "tool")
            w.writerow([s["id"], s["type"], s["messages"][1]["content"], tools, s["messages"][-1]["content"],
                        f"(호출함) {last['got']}" if last["got"] else last["text"].strip(), ""])


def selftest(items):
    res = [run_item(s, SYSTEM_PROMPT, None, lambda p, gold: (gold_text(gold), {})) for s in items]
    summ = summarize(res)
    assert summ["상황 정확도(%)"] == 100.0 and summ["이름+인자 정확도(%)"] == 100.0, summ
    call = lambda n, a: [(n, a)]
    assert grade([], call("set_light", {"level": 0})) == "unwanted_call"
    assert grade(call("set_light", {"level": 0}), call("set_light", {"level": "0"})) == "ok"
    assert grade(call("set_light", {"level": 0}), parse('<tool_call>{"name": "set_light", "argu')) == "bad_json"
    assert grade([], parse('<tool_call>{"name": "set_light", "arguments": {"level": 0}</tool_call>')) == "unwanted_call"
    assert parse("<start_function_call>call:set_blind{state:<escape>open<escape>}") == [("set_blind", {"state": "open"})]
    assert parse("<start_function_call>call:set_light{level:10,level:20}<end_function_call>") == [("set_light", None)]
    assert parse("<start_function_call>call:set_light{level:<escape>0") == [("?", None)]
    assert parse("이미 꺼져 있어요.") == []
    assert grade(call("set_light", {"level": 0}), parse('<tool_call>{"name": "set_light", "arguments": "5"}</tool_call>')) == "bad_json"
    assert grade(call("set_light", {"level": 0}), parse('<tool_call>[1, 2]</tool_call>')) == "bad_json"
    assert grade(call("get_status", {}), parse('<tool_call>{"name": "get_status", "arguments": null}</tool_call>')) == "bad_json"
    assert grade(call("get_status", {}), parse('<tool_call>{"name": "get_status"}</tool_call>')) == "ok"
    assert grade(call("set_light", {"level": 0}), [("set_light", {"level": False})]) == "wrong_args"
    assert grade(call("set_light", {"level": 5}), [("set_light", {"level": "--5"})]) == "wrong_args"
    assert grade(call("start_timer", {}), parse("<start_function_call>call:start_timer{25}")) == "bad_json"
    assert grade(call("set_blind", {"state": "open"}), parse("<start_function_call>call:set_blind{state:<escape>open")) == "bad_json"
    assert grade(call("stop_timer", {}), parse('<tool_call>{"name": "stop_timer", "arguments": {}}</tool_call><tool_call>{"na')) == "bad_json"
    print("selftest 통과:", json.dumps(summ, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")     # localhost는 Windows에서 요청마다 약 2초 늦어짐
    ap.add_argument("--data", default="data/test.jsonl")
    ap.add_argument("--tag", default="model")
    ap.add_argument("--prompt", choices=["short", "rules"], default="short",
                    help="short = 짧은 system 문구(튜닝 후·튜닝 전 ①), rules = 4.4-B 규칙을 넣은 문구(튜닝 전 ②)")
    ap.add_argument("--limit", type=int, default=0, help="앞에서 몇 상황만 (빠른 확인용)")
    ap.add_argument("--resume", action="store_true", help="items.jsonl에 이미 있는 상황은 건너뜀")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    items = [json.loads(l) for l in open(args.data, encoding="utf-8") if l.strip()]
    if args.limit:
        items = items[:args.limit]
    if args.selftest:
        return selftest(items)

    system = SYSTEM_PROMPT_RULES if args.prompt == "rules" else SYSTEM_PROMPT
    props = requests.get(f"{args.url}/props", timeout=30).json()
    render = renderer(props["chat_template"])
    out = Path("results")
    out.mkdir(exist_ok=True)
    name = f"{args.tag}_{args.prompt}"
    log = out / f"{name}.items.jsonl"
    failed = lambda r: any(st["verdict"] == "error" for st in r["steps"])
    done = {}
    if args.resume and log.exists():
        done = {}
        for line in open(log, encoding="utf-8"):                                      # 같은 id는 뒤 줄이 이김
            try:
                r = json.loads(line)
                done[r["id"]] = r
            except (ValueError, KeyError):
                pass                                                                  # 쓰다 끊긴 마지막 줄
        done = {k: r for k, r in done.items() if not failed(r)}                       # 요청 실패가 있던 상황은 다시
    elif log.exists():
        log.unlink()
    t0 = time.time()
    res, streak = [], 0
    for n, s in enumerate(items, 1):
        r = done.get(s["id"]) or run_item(s, system, render, lambda p, gold: ask(args.url, p))
        if s["id"] not in done:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        res.append(r)
        bad = [st for st in r["steps"] if st["verdict"] != "ok"]
        print(f"[{n:3d}/{len(items)}] {'O' if r['ok'] else 'X'} {s['id']}"
              + (f"  단계{bad[0]['step']} {bad[0]['verdict']}: 정답 {bad[0]['gold']} / 출력 {bad[0]['got'] or bad[0]['text'][:60]!r}" if bad else ""))
        streak = streak + 1 if failed(r) else 0
        if streak >= 5:
            raise SystemExit(f"요청 실패가 {streak}상황 연속 — 서버를 확인하고 --resume으로 이어서 돌린다 (지금까지 {log})")
    if any(map(failed, res)):
        print(f"주의: 요청 실패가 있는 상황 {sum(map(failed, res))}개 — --resume으로 다시 돌린다")
    # 줄바꿈을 CRLF로 통일한 뒤 해시: GitHub·젯슨(LF)에서 받은 같은 파일도 튜닝 전 기록(Windows, CRLF)과 같은 값
    sha = lambda p: hashlib.sha256(Path(p).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")).hexdigest()[:16]
    summ = {"tag": args.tag, "prompt": args.prompt, "model": props.get("model_path"), "상황 수": len(items),
            "test_sha256": sha(args.data), "cube_tools_sha256": sha(Path(__file__).with_name("cube_tools.py")),
            **summarize(res), "걸린 분": round((time.time() - t0) / 60, 1)}
    (out / f"{name}.json").write_text(json.dumps({"summary": summ, "items": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    report_sheet(items, res, out / f"{name}_report_sheet.csv")
    print("\n===== 결과 =====")
    print(json.dumps(summ, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
