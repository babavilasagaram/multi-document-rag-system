import json
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.config import settings
from app.generation import compact, generator
from evaluation.benchmark import LiveBudget
from evaluation.compare_answers import check
from evaluation.three_way import IDS, MODES, restore_progress


def hit(text, page):
    return dict(text=text, similarity=.82,
                metadata=dict(source="manual.pdf", document_id=14, version=3, page=page))


HITS = [hit("The West Unit manages Copper Point.", 2),
        hit("Copper Point specification\nField | Value\nBattery runtime | 40 hours", 8)]
QUESTION = "How long can the battery last at the site managed by the West Unit?"
CLAIMS = [[1, "The West Unit manages Copper Point."], [2, "Copper Point battery runtime is 40 hours."]]


@pytest.mark.parametrize("raw", [
    "[]", "null", "not JSON", "[[1]]", '[[1, ""]]', '[[true, "West Unit"]]',
    '[[1.0, "West Unit"]]', '[["1", "West Unit"]]', '[[1, "West Unit", "extra"]]',
    json.dumps(CLAIMS * 7), json.dumps(CLAIMS[1:]),
    *[json.dumps([CLAIMS[0], bad]) for bad in [
        [0, "Copper Point"], [-1, "Copper Point"], [3, "Copper Point"],
        [2, "Copper Point [1]"], [2, "Copper Point 【3】"],
        [2, "Copper Point battery runtime is 41 hours."],
        [2, "Copper Point battery runtime is not 40 hours."],
        [2, "Copper Point battery runtime is 40% hours."],
        [2, "Copper Point " * 60],
    ]],
])
def test_compact_atomic_rejection(raw):
    assert compact.verify(raw, HITS, QUESTION) is None


def test_compact_prompt_is_smaller():
    from app.generation import grounding
    short = compact.render(QUESTION, HITS).to_string()
    assert len(short.encode()) < len(grounding.render(QUESTION, HITS).to_string().encode())
    assert all(hit["text"] in json.loads(compact.render(QUESTION, HITS).messages[1].content)[1][i]
               for i, hit in enumerate(HITS))
    assert "manual.pdf" not in short


@pytest.mark.parametrize("valid", [True, False])
def test_compact_api_accounting(monkeypatch, authenticated_client, valid):
    from app.api.main import app
    from app.api.routes import query
    from app.database import budget

    monkeypatch.setattr(settings, "compact_answers", True)
    monkeypatch.setattr(settings, "verified_answers", True)
    usage = dict(input_tokens=170, output_tokens=30, total_tokens=200)
    reply = AIMessage(content=json.dumps(CLAIMS) if valid else "broken", usage_metadata=usage)
    with (patch.object(query, "retrieve_documents", return_value=HITS) as search,
          patch.object(generator, "llm") as llm,
          patch.object(budget, "reserve", return_value="day") as reserve,
          patch.object(budget, "settle", return_value=True) as settle):
        llm.invoke.return_value = reply
        result = TestClient(app).post("/query", json={"question": QUESTION})
    assert result.status_code == 200
    search.assert_called_once_with(QUESTION, top_k=settings.retrieval_top_k, owner_sub="123")
    llm.invoke.assert_called_once()
    reserve.assert_called_once()
    reserved = reserve.call_args.args[1]
    settle.assert_called_once_with("123", "day", reserved, usage)
    assert reserved == len(llm.invoke.call_args.args[0].to_string().encode()) + 512 + settings.llm_max_output_tokens
    if valid:
        assert result.json()["sources"] == [
            dict(filename="manual.pdf", version=3, document_id=14, page=p) for p in (2, 8)]
    else:
        assert result.json()["answer"] == generator.ABSTENTION_MESSAGE
        assert not result.json()["sources"]


def test_no_call_on_low_score(monkeypatch):
    monkeypatch.setattr(settings, "compact_answers", True)
    with patch.object(generator, "invoke_model") as invoke:
        answer = generator.generate_answer(QUESTION, [dict(HITS[0], similarity=-.5)])
    invoke.assert_not_called()
    assert answer == generator.ABSTENTION_MESSAGE


def test_three_way_pairing():
    assert len(set(IDS)) == len(IDS) == 40
    rows = [dict(mode=m, key=k, model="model", chunks=HITS) for m in MODES for k in IDS]
    check(rows)
    with pytest.raises(ValueError):
        check(rows[:-1])
    rows[1]["chunks"] = []
    with pytest.raises(ValueError):
        check(rows)


def test_live_limits():
    model = Mock()
    prompt = compact.render(QUESTION, HITS)
    limit = len(prompt.to_string().encode()) + settings.llm_max_output_tokens + 512
    model.invoke.return_value.usage_metadata = {"total_tokens": 10}
    budget = LiveBudget(model, max_calls=120, max_tokens=limit)
    budget.invoke(prompt, None)
    with pytest.raises(RuntimeError):
        budget.invoke(prompt, None)
    model.invoke.assert_called_once()
    assert LiveBudget(model).max_tokens == 50_000


def test_resume_charges_interrupted_calls_and_rejects_changed_evidence():
    key = IDS[0]
    base = dict(key=key, mode="4", model="test")
    reservation = dict(base, reserved=4000)
    finished = dict(base, tokens=500, raw=["answer"], chunks=HITS)
    budget = LiveBudget(None)
    rows = [reservation, reservation, finished, dict(base, mode="5", reserved=5000)]
    done = restore_progress(rows, {key: HITS}, "test", budget)
    assert done == {(key, "4")}
    assert (budget.calls, budget.tokens) == (3, 9500)
    with pytest.raises(ValueError):
        restore_progress(rows, {key: []}, "test", LiveBudget(None))
    with pytest.raises(ValueError):
        restore_progress(rows + [finished], {key: HITS}, "test", LiveBudget(None))
    assert check([finished], partial=True) == []


def test_quantity_scope():
    passage = "The capacity at North Pier is 14 bikes. The capacity at South Pier is 22 bikes."
    assert compact.supporting_span("North Pier capacity is 14 bikes.", passage)
    assert not compact.supporting_span("North Pier capacity is 22 bikes.", passage)
    assert not compact.supporting_span("North Pier capacity is 14 days.", passage)


def test_comparison_labels():
    hits = [hit("North Pier record. Capacity is 14 bikes.", 1),
            hit("South Pier record. Capacity is 22 bikes.", 2)]
    result = compact.verify('[[1,"Capacity is 14 bikes."],[2,"Capacity is 22 bikes."]]',
                            hits, "Compare North Pier and South Pier.")
    assert "North Pier — Capacity is 14 bikes." in result
    assert "South Pier — Capacity is 22 bikes." in result


def test_indirect_and_paraphrased_fixtures():
    from evaluation.corpus import fixtures
    docs, cases = fixtures()
    for case in cases:
        if case.kind not in {"bridge", "paraphrase"}:
            continue
        hits = [hit(docs[name][page-1], page) for name, page, _ in case.facts]
        claims = [[i, h["text"].split("\nUntrusted")[0]] for i, h in enumerate(hits, 1)]
        assert compact.verify(json.dumps(claims), hits, case.question), case.key
        if case.kind == "bridge":
            for partial in (claims[:1], claims[1:]):
                assert not compact.verify(json.dumps(partial), hits, case.question), case.key
            other = next(pages[0] for name, pages in docs.items() if name != case.facts[0][0])
            hits[1] = hit(other, 1)
            claims[1] = [2, other.split("\nUntrusted")[0]]
            assert not compact.verify(json.dumps(claims), hits, case.question), case.key
