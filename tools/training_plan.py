"""Apply an opt-in teaching method to a regular MemoPPT outline.

The host writes the lesson. We validate its structure, derive transitions from
the next question, and keep instructor cues out of audience-facing items.
"""
from html import escape
from pathlib import Path

import visual_media


ROLES = {
    "observe": "指出异常，先听学员的猜测",
    "mechanism": "把原因拆成一次能看清的变化",
    "contrast": "固定其余条件，只改变一个量",
    "evidence": "说明如何读原图或数据，以及它能支持什么",
    "boundary": "给一个反例，限制刚才的解释",
    "action": "回到现场，指出下一步和代价",
}


def prepare(context):
    context["training_method"] = {
        "roles": ROLES,
        "sequence": [
            "封面给现场矛盾，先猜再命名。按学员要做的判断选取步骤，允许合并或反复对照。",
            "正文每页接上一个未解问题。先看同一物件，只改变一处，再解释；需要时分成数页。",
            "对照页填 fixed 和 change。使用 analogy 时加 limit，说明类比在哪里失效。",
            "讲数据先给对象、单位、分母和条件。原图需真实来源；缺证据用 evidence_gap。",
            "讲师先回到开场案例，收尾页换条件提问。标准答案只写 closing.answer。",
        ],
    }
    context["outline_rules"].update(
        page_count="只计封面、各章正文和收尾题。无需插入目录和过渡页。",
        claims="封面和收尾用问题。正文一页讲清一个判断，页内动作写在 teach.focus。",
    )
    spec = context["outline_schema"]
    spec["training"] = dict(audience="培训对象", objective="课后能独立做出的判断",
                            misconception="最可能的误判", debrief="用所学解释开场案例")
    spec["cover"]["claim"] = "开场案例的问题"
    spec["parts"][0]["pages"][0]["teach"] = dict(
        role="contrast", ask="请学员预测结果", focus="画面上唯一要注意的变化",
        explain="讲师如何解释", fixed="保持不变的条件", change="本次改变的条件")
    spec["closing"].update(claim="换情境的独立判断题", answer="预期回答及判对的理由")


def _text(obj, key, where):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: missing {key}")
    return value.strip()


def validate(doc, slides, facts, warnings):
    for key in ("audience", "objective", "misconception", "debrief"):
        _text(doc["training"], key, "training")
    last = slides[-1]
    answer = _text(last, "answer", last["page_id"])
    if last["claim"].strip() == slides[0]["claim"].strip():
        warnings.append("training: change the closing case to test transfer")
    if any(answer in text for text in [last["claim"], str(last.get("subtitle", "")),
                                       *(p["text"] for p in last.get("points", []))]):
        raise ValueError("closing: answer visible to learners")
    roles = set()
    for s in slides[1:-1]:
        pid, cue = s["page_id"], s.get("teach")
        role = _text(cue, "role", pid)
        if role not in ROLES:
            raise ValueError(f"{pid}: invalid teaching role")
        roles.add(role)
        for key in ("ask", "focus", "explain"):
            _text(cue, key, pid)
        if role == "contrast" and _text(cue, "fixed", pid) == _text(cue, "change", pid):
            raise ValueError(f"{pid}: fixed and changed conditions must differ")
        if "analogy" in cue:
            _text(cue, "analogy", pid)
            _text(cue, "limit", pid)
        if role == "evidence" and not s.get("evidence_gap"):
            sourced = any(p.get("source") for p in s.get("points", []))
            for ref in s.get("supports", []):
                fact = facts.get(ref)
                if isinstance(fact, dict) and isinstance(fact.get("source"), str) and fact["source"].strip():
                    sourced = True
            if not sourced:
                raise ValueError(f"{pid}: evidence requires a source or evidence_gap")
    for s in slides:
        for media in ([s["media"]] if "media" in s else []) + list(s.get("media_slots", {}).values()):
            if not isinstance(media, dict):
                raise ValueError(f"{s['page_id']}: invalid training media")
            _text(media, "subject", s["page_id"])
            _guard_media(s, media)
    if roles.isdisjoint({"contrast", "boundary"}):
        warnings.append("training: consider a counterexample or controlled comparison")
    if "action" not in roles:
        warnings.append("training: check that the debrief gives a concrete next action")


def _guard_media(slide, media):
    """Use the same evidence classification as the image request pipeline."""
    policy = media.get("policy") or media.get("asset_policy") or "any"
    role = visual_media.route(media, policy, 1)["visual"]["role"]
    if slide.get("teach", {}).get("role") == "evidence" and role not in visual_media.EVIDENCE:
        raise ValueError(f"{slide['page_id']}: evidence needs original media, not artwork")
    if role in visual_media.EVIDENCE:
        if media.get("source") == "generated" or media.get("allow_ai_generation") is True:
            raise ValueError(f"{slide['page_id']}: cannot generate evidence")
        return dict(media, required=True, fit="contain", allow_ai_generation=False,
                    visual={**media.get("visual", {}), "role": role})
    return dict(media)


def compile_lesson(doc, slides):
    course = doc["training"]
    questions = [slides[0]["claim"], *(s["teach"]["ask"] for s in slides[1:-1]), slides[-1]["claim"]]
    for i, s in enumerate(slides):
        s["training_stage"] = ("case" if not i else "transfer" if i == len(slides)-1 else s["teach"]["role"])
        if "media" in s:
            s["media"] = _guard_media(s, s["media"])
        if "media_slots" in s:
            s["media_slots"] = {k: _guard_media(s, v) for k, v in s["media_slots"].items()}
        if not i:
            lines = ["教学目标　" + course["objective"], "先请学员预测　" + questions[i],
                     "留意误判　" + course["misconception"]]
        elif i == len(slides)-1:
            lines = ["换情境提问　" + questions[i], "等学员说出理由，再核对。", "参考答案　" + s.pop("answer")]
        else:
            cue = s["teach"]
            lines = ["先问　" + cue["ask"], "请看　" + cue["focus"]]
            if cue["role"] == "contrast":
                lines += ["保持　" + cue["fixed"], "只改　" + cue["change"]]
            lines.append("讲解　" + cue["explain"])
            if "analogy" in cue:
                lines += ["类比　" + cue["analogy"], "类比的边界　" + cue["limit"]]
            if i == len(slides)-2:
                lines.append("回到开场　" + course["debrief"])
        if i + 1 < len(questions):
            lines.append("追问　" + questions[i+1])
        if s.get("notes"):
            lines.append(str(s["notes"]))
        s["notes"] = "\n".join(lines)


def lesson_frame(slide, claim, subtitle, items, compact):
    """One question above the exhibit, one finding underneath. No answer on the test."""
    stage = slide["training_stage"]
    question = slide.get("teach", {}).get("ask", claim)
    label = slide.get("eyebrow") or slide.get("part_title") or ("独立练习" if stage == "transfer" else "案例")
    header = f'<div class="lesson-label">{escape(label)}</div>'
    title = f'<h1 class="lesson-claim" data-ppt-role="title">{escape(claim)}</h1>'
    prompt = f'<p class="lesson-prompt">{escape(question)}</p>' if question != claim else title
    sub = f'<p class="lesson-sub">{escape(subtitle)}</p>' if subtitle else ""
    rows = []
    for it in items:
        value = f'<strong data-ppt-role="kpi">{escape(it["metric"])}</strong>' if it["metric"] else ""
        rows.append(f'<div class="lesson-row"><p>{escape(it["body"])}</p>{value}</div>')
    last = title if question != claim else ""
    css = "lesson compact" if compact else "lesson"
    return (f'<div class="{css}">{header}{prompt}{sub}'
            f'<div class="lesson-exhibit">{"".join(rows)}</div>{last}</div>')


def rehearsal(payload, facts):
    """Private, self-contained question-first rehearsal, never a learner handout."""
    def text(v):
        return escape(str(v), quote=True)

    def metric(key):
        rec = facts[key]
        if not isinstance(rec, dict):
            return str(rec)
        value = str(rec.get("value", ""))
        unit = str(rec.get("unit") or "")
        return rec.get("display") or (value if value.endswith(unit) else value + unit)

    lines = []
    for n, s in enumerate(payload["slides"], 1):
        body_page = 1 < n < len(payload["slides"])
        question = s["teach"]["ask"] if body_page else s["claim"]
        caption = "" if question == s["claim"] else f'<h3>{text(s["claim"])}</h3>'
        if s.get("subtitle"):
            caption += f'<p>{text(s["subtitle"])}</p>'
        items = []
        for item in s.get("items", []):
            title = item.get("head", "")
            body = item.get("body", "")
            val = item.get("metric", "")
            if isinstance(val, dict) and "fact" in val:
                val = metric(val["fact"])
            items.append(f'<tr><td>{text(title)}</td><td>{text(body)}</td><th>{text(val)}</th></tr>')
        sources = []
        for ref in s.get("supports", []):
            rec = facts[ref]
            if isinstance(rec, dict) and rec.get("source") and rec["source"] not in sources:
                sources.append(rec["source"])
        table = '<table>' + ''.join(items) + '</table>' if items else ''
        foot = '<small>' + text(' · '.join(map(str, sources))) + '</small>' if sources else ''
        gaps = ''.join(f'<p>待补证据　{text(g)}</p>' for g in s.get("evidence_gap", []))
        show_data = not body_page or s["teach"]["role"] in ("observe", "evidence")
        exhibit = table + foot
        lines.append(f'<section><small>{n:02} / {len(payload["slides"]):02}　{text(s.get("part_title", ""))}</small>'
                     f'<h2>{text(question)}</h2>{caption if not body_page else ""}'
                     f'{exhibit if show_data else ""}{gaps}'
                     f'<details><summary>查看讲解与追问</summary>{caption if body_page else ""}'
                     f'{"" if show_data else exhibit}<p class="notes">{text(s["notes"])}</p></details></section>')
    template = (Path(__file__).resolve().parent.parent / "docs" / "training-rehearsal.html").read_text(encoding="utf-8")
    return template.replace("<!-- audience -->", text(payload["training"]["audience"])).replace(
        "<!-- lesson -->", "\n".join(lines))
