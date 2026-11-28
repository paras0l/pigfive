"""Check the study history and saved evaluation artifacts using only local files."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
VAULT = HERE / "许言的英语二手记"
RECORDS = HERE / "测试记录"
WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+(?:['\u2019-][A-Za-zÀ-ÖØ-öø-ÿ]+)*")


def load(path):
    return json.loads(path.read_text())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sections(text):
    matches = list(re.finditer(r"^## (.+)$", text, re.M))
    return {
        match[1]: text[
            match.end() : matches[i + 1].start() if i + 1 < len(matches) else None
        ].strip()
        for i, match in enumerate(matches)
    }


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def verify_vault():
    by_title = {p.stem: p for p in VAULT.rglob("*.md")}
    articles, inventory = {}, {}
    lengths, grams, words, marks = [], set(), set(), []
    ids, kinds = set(), Counter()
    for name, path in sorted(by_title.items()):
        text = path.read_text()
        for link in re.findall(r"\[\[(.*?)\]\]", text):
            target = link.replace("\\|", "|").split("|")[0]
            title, _, heading = target.partition("#")
            dest = by_title.get(title)
            require(dest is not None, f"Unresolved link {link} in {name}")
            if heading:
                require(heading in sections(dest.read_text()), f"Missing heading in {link}")
        if not path.is_relative_to(VAULT / "BinnAgentX"):
            continue
        _, head, _ = text.split("---\n", 2)
        meta = yaml.safe_load(head)
        require(meta["binnagent_document_id"] not in ids and meta["binnagent_study_full"], name)
        require(
            meta["status"] == "studied" and meta["binnagent_schema"] == "learning-context/v1", name
        )
        ids.add(meta["binnagent_document_id"])
        kinds[meta["binnagent_kind"]] += 1
        inventory[path.relative_to(VAULT).as_posix()] = digest(text)
        if meta["binnagent_kind"] == "reading_skill":
            s = sections(text)
            paragraphs = s["英文原文"].split("\n\n")
            require(len(paragraphs) == 4, name)
            lengths.append(len(WORD.findall(s["英文原文"])))
            quiz = re.search(r"首答 ([A-D]) · 核对答案 ([A-D])", s["作答与复盘"])
            require(
                quiz and re.findall(r"^- ([A-D])\. ", s["限时自测"], re.M) == list("ABCD"), name
            )
            quote = re.search(r"^> (.+)$", s["作答与复盘"], re.M)[1]
            require(quote in s["英文原文"], f"Unsupported reading answer in {name}")
            marks.append(quiz[1] == quiz[2])
            articles[name] = s["英文原文"]
    require(kinds == {"grammar": 30, "vocabulary": 20, "reading_skill": 20}, str(kinds))
    require(len(set(articles.values())) == 20, "Duplicate article")
    for name, path in sorted(by_title.items()):
        if not re.match(r"^[VG]\d{2} ", name):
            continue
        text = path.read_text()
        article_name = re.search(r"\[\[(R\d+ [^|\]]+)", text)[1]
        original = articles[article_name]
        s = sections(text)
        if name.startswith("V"):
            require(len(s) == 15, name)
            for term, body in s.items():
                require(re.fullmatch("[a-z]+", term) and term not in words, term)
                words.add(term)
                lines = body.splitlines()
                quote = next(line[2:] for line in lines if line.startswith("> "))
                form = re.search(r"原文词形　([a-z]+)", body)
                form = form[1] if form else term
                require(quote in original and re.search(r"\b" + form + r"\b", quote, re.I), term)
                require("搭配　" in body and re.search(r"[\u4e00-\u9fff]", lines[0]), term)
        else:
            label = name.split(" ", 1)[1]
            require(label not in grams, label)
            grams.add(label)
            require(all(s.get(key) for key in ["规则", "原句拆解", "换句自测", "核对与复习"]), name)
            quote = re.search(r"^> (.+)$", s["原句拆解"], re.M)[1]
            require(quote in original, f"Unsupported grammar example in {name}")
    require(len(words) == 300 and len(grams) == 30, "Incorrect study totals")
    return {
        "unique_words": len(words),
        "grammar_points": len(grams),
        "original_articles": len(articles),
        "article_word_counts": lengths,
        "reading_first_answers_correct": sum(marks),
        "linked_examples_verified": len(words) + len(grams),
        "sync_note_count": len(inventory),
        "corpus_sha256": digest(json.dumps(inventory, ensure_ascii=False, sort_keys=True)),
    }, inventory


def material_check(trace, request, inventory):
    m, sources = trace["material"], trace["sources"]
    mid = m["material_id"]
    require(request["status"] == 202 and mid == request["material"]["material_id"], mid)
    require(
        m["request_origin"] == "learner_generated" and m["source_kind"] == "agent_generated", mid
    )
    require(request["request"] == {"goal": m["requested_goal"], "kinds": m["requested_kinds"]}, mid)
    require(set(m["source_context_ids"]) == {s["passage_id"] for s in sources}, mid)
    if m["requested_kinds"]:
        require(sources, "Scoped request selected no learner evidence: " + mid)
    for s in sources:
        require(s["source_key"] in inventory, s["source_key"])
        raw = (VAULT / s["source_key"]).read_text()
        kind = yaml.safe_load(raw.split("---\n", 2)[1])["binnagent_kind"]
        off, quote = s["start_offset"], s["quote"]
        require(
            (not m["requested_kinds"] or kind in m["requested_kinds"])
            and raw[off : off + len(quote)] == quote,
            mid,
        )
    events = [e["event_type"] for e in trace["events"]]
    states = [c["state"] for c in trace["checkpoints"] if c["state"]]
    ready = m["status"] in {"ready", "completed", "in_progress"}
    require(
        ready or m["status"] in {"rejected", "generation_failed", "awaiting_review"},
        f"Material still running: {mid}",
    )
    require(trace["view"]["status"] == m["status"], mid)
    if m["status"] == "rejected":
        require(
            states and states[-1] == "rejected" and events.count("semantic_review_rejected") == 1,
            f"Missing rejection checkpoint or event: {mid}",
        )
    if ready:
        require(m["quality_status"] == "semantic_reviewed" and states[-1] == "completed", mid)
        require(events.count("semantic_review_approved") == 1, mid)
        require(
            len(m["paragraphs"]) >= 3 and len(m["question_bank"]) >= 3 and m["grammar_annotations"],
            mid,
        )
        paragraphs = {f"personalized_p_{i:02}": p for i, p in enumerate(m["paragraphs"], 1)}
        for q in m["question_bank"]:
            require(q["reading_artifact_id"] == mid + "_article", mid)
            ev = q["minimum_evidence"]
            require(
                0 <= ev["start"] < ev["end"] <= len(paragraphs[ev["paragraph_id"]])
                and paragraphs[ev["paragraph_id"]][ev["start"] : ev["end"]] == ev["text_quote"]
                and digest(ev["text_quote"]) == ev["text_hash"],
                q["question_id"],
            )
            require(
                sum(o["option_id"] == q["correct_answer"] for o in q["options"]) == 1,
                q["question_id"],
            )
        for g in m["grammar_annotations"]:
            ev = g["analysis"]["span"]
            para = paragraphs[g["paragraph_id"]]
            require(
                g["analysis"]["status"] == "resolved"
                and g["correct_text"] in ev["text_quote"]
                and para[ev["start"] : ev["end"]] == ev["text_quote"],
                mid,
            )
    else:
        require(
            "semantic_review_approved" not in events and not trace["view"]["training_eligible"], mid
        )
    candidate = trace.get("graph_article", {})

    def sentences(text):
        return [
            " ".join(sentence.casefold().split())
            for sentence in re.split(r"(?<=[.!?])\s+", text)
            if sentence.strip()
        ]

    learned_titles, learned_sentences = set(), set()
    for file in (VAULT / "BinnAgentX/03-Reading").glob("*.md"):
        learned_titles.add(file.stem.split(" ", 1)[1].casefold())
        learned_sentences.update(sentences(sections(file.read_text())["英文原文"]))
    candidate_text = " ".join(candidate.get("paragraphs") or [])
    repeated = [sentence for sentence in sentences(candidate_text) if sentence in learned_sentences]
    return dict(
        status=m["status"],
        quality=m["quality_status"],
        source_passages=len(sources),
        source_notes=len({s["source_key"] for s in sources}),
        worker_attempts=m["generation_attempt_count"],
        repair_rounds=max([c["repairs"] or 0 for c in trace["checkpoints"]] or [0]),
        candidate_retries=events.count("reading_candidate_retried"),
        queue_retries=events.count("generation_retry_scheduled"),
        assessment_fallbacks=events.count("assessment_deterministic_fallback"),
        review_reason_codes=[
            e["detail"]["reason_code"]
            for e in trace["events"]
            if e["event_type"] == "semantic_review_rejected" and e["detail"].get("reason_code")
        ],
        repair_scopes=[
            e["detail"].get("scope")
            for e in trace["events"]
            if e["event_type"] == "semantic_repair_requested"
        ],
        article_words=len(WORD.findall(" ".join(m["paragraphs"]))),
        candidate_words=len(WORD.findall(candidate_text)),
        candidate_reuses_studied_title=candidate.get("title", "").casefold() in learned_titles,
        verbatim_studied_sentences=repeated,
        declared_source_titles=candidate.get("source_titles", []),
        questions=len(m["question_bank"]),
        grammar=len(m["grammar_annotations"]),
        elapsed_ms=trace["view"]["generation_elapsed_ms"],
        trace_states=states,
    )


def verify_batch(folder, inventory):
    sync = load(folder / "同步.json")
    require(sync["sha256_by_path"] == inventory and sync["notes"] == len(inventory), str(folder))
    require(sync["searchable_passages"] >= sync["notes"], "Incomplete search index")
    environment = load(folder / "环境.json")
    adapter = environment["model_adapter"]
    expected = {"A1"} if adapter == "deterministic_fixture" else {"A1", "A2", "A3", "B", "C"}
    if environment.get("scenario") == "default":
        expected = {"D"}
    results = {}
    submissions = {}
    for file in sorted(folder.glob("*-轨迹.json")):
        name = file.name.split("-")[0]
        submissions[name] = load(folder / (name + "-请求.json"))
        results[name] = material_check(load(file), submissions[name], inventory)
    require(set(results) == expected, f"Incomplete batch {folder.name}: {sorted(results)}")
    if {"A1", "A2", "A3"} <= set(results):
        require(
            submissions["A1"]["request"]
            == submissions["A2"]["request"]
            == submissions["A3"]["request"],
            "Inputs differ",
        )
    ids = [r["material"]["material_id"] for r in submissions.values()]
    require(len(set(ids)) == len(ids), "A material was counted twice")
    observation = folder / "运行观察.jsonl"
    if observation.exists():
        final = json.loads(observation.read_text().splitlines()[-1])
        observed_ids = {row["material_id"] for row in final["materials"]}
        require(observed_ids == set(ids), "Queue inventory differs from browser submissions")
    blocked = {
        submissions[name]["material"]["material_id"]
        for name, result in results.items()
        if result["status"] in {"rejected", "generation_failed", "awaiting_review"}
    }
    if blocked:
        gate = load(folder / "拒绝材料开训.json")
        require(
            gate["material_id"] in blocked
            and gate["status"] == 422
            and gate["response"].get("code") == "CONTENT_NOT_ELIGIBLE",
            "Unexpected training gate response",
        )
    ws = folder / "开始训练.json"
    require(
        ws.exists()
        == any(v["status"] in {"ready", "in_progress", "completed"} for v in results.values()),
        str(ws),
    )
    if ws.exists():
        saved = load(ws)
        require(
            saved["status"] == 201
            and saved["workspace_http"] == 200
            and saved["same_workspace"]
            and saved["task_id"],
            str(ws),
        )
        require(saved["material"]["content_version_id"] == saved["material_id"], str(ws))
        answer = saved["trial_answer"]
        require(
            answer["http"] == 200
            and answer["persisted"]
            and answer["question_id"] == saved["material"]["question"]["question_id"],
            str(ws),
        )
        mat = next(
            load(folder / (label + "-轨迹.json"))["material"]
            for label in results
            if submissions[label]["material"]["material_id"] == saved["material_id"]
        )
        require([p["text"] for p in saved["material"]["paragraphs"]] == mat["paragraphs"], str(ws))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", nargs="*")
    args = parser.parse_args()
    corpus, paths = verify_vault()
    print(
        json.dumps(
            {
                "corpus": corpus,
                "batches": {b: verify_batch(RECORDS / b, paths) for b in args.batches},
            },
            ensure_ascii=False,
            indent=2,
        )
    )
