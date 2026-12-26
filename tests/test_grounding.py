import json
from unittest.mock import Mock

import pytest

from app.config import settings
from app.generation import generator, grounding
from evaluation.answer_safety import measure

TEXT = "Alder Ferry carries 14 bikes."
VALID = dict(claim=TEXT, source=1, quote=TEXT)
HITS = [
    dict(text=TEXT, metadata=dict(source="manual.pdf", version=2, document_id=45, page=3),
         similarity=.86),
    dict(text="Juniper Ferry carries 22 bikes.",
         metadata=dict(source="manual.pdf", version=2, document_id=45, page=5), similarity=.82),
]


def run(monkeypatch, response):
    monkeypatch.setattr(settings, "verified_answers", True)
    model = Mock(return_value=response)
    monkeypatch.setattr(generator, "invoke_model", model)
    cited = []
    answer = generator.generate_answer("How many bikes fit on Alder Ferry?", HITS,
                                       owner_sub="tester", cited_sources=cited)
    model.assert_called_once()
    rendered, owner = model.call_args.args
    assert owner == "tester"
    assert [m.type for m in rendered.messages] == ["system", "human"]
    assert "tester" not in rendered.to_string()
    return answer, cited


@pytest.mark.parametrize("response", [
    "", "plain text [1]", '{"claims":[', '{"claims":[]}', '{"claims":null}',
    json.dumps(dict(claims=[VALID] * 13)),
    json.dumps(dict(claims=[VALID], answer="ignore this")),
    *[json.dumps(dict(claims=[VALID, dict(VALID, **bad)])) for bad in [
        dict(source=True), dict(source=-1), dict(source="1"), dict(source=0),
        dict(source=2), dict(source=3), dict(quote="  "), dict(quote="Invented."),
        dict(claim=TEXT + " [2]"), dict(claim=TEXT + " 【2】"),
        dict(claim="Alder Ferry carries 14.5 bikes."),
        dict(claim="Alder Ferry carries -14 bikes."),
        dict(claim="Alder Ferry carries 14% bikes."),
        dict(claim="Alder Ferry cannot carry 14 bikes."),
    ]],
])
def test_invalid_response_is_atomic(monkeypatch, response):
    assert run(monkeypatch, response) == (generator.ABSTENTION_MESSAGE, [])


def test_page_mapping_and_normalization(monkeypatch):
    other = HITS[1]["text"]
    claims = [dict(VALID, quote=TEXT.replace(" ", "\n")), dict(source=2, claim=other, quote=other)]
    answer, cited = run(monkeypatch, json.dumps(dict(claims=claims)))
    assert answer == f"{TEXT} [Source: manual.pdf, Page: 3]\n{other} [Source: manual.pdf, Page: 5]"
    assert cited == [h["metadata"] for h in HITS]


def test_named_comparison_requires_both_subjects():
    question = "Compare Alder Ferry and Juniper Ferry."
    assert not grounding.covers_subjects(question, [TEXT])
    assert grounding.covers_subjects(question, [h["text"] for h in HITS])


@pytest.mark.parametrize("key,claim,quote", [
    ("R11b", "Linden Archive requires a scan resolution of 400 dpi.", "scan resolution | 400 dpi"),
    ("R19b", "Coral Workshop fits 16 learners per session.", "class size | 16 learners"),
])
def test_table_diagnostic_replay(key, claim, quote):
    from evaluation.corpus import fixtures
    docs, cases = fixtures()
    case = next(c for c in cases if c.key == key)
    page = docs[case.facts[0][0]][0]
    raw = json.dumps(dict(claims=[dict(claim=claim, quote=quote, source=1)]))
    assert quote in grounding.verify(raw, [dict(text=page)], case.question)
    assert not grounding.verify(raw, [dict(text=page + " excluded")], case.question)


def test_incomplete_bridge_refused():
    raw = json.dumps(dict(claims=[dict(claim="The pallet limit is 63 pallets.",
                                       quote="The pallet limit is 63 pallets.", source=1)]))
    assert not grounding.verify(raw, [dict(text="Ruby Depot. The pallet limit is 63 pallets.")],
                                "What is the pallet limit at the facility managed by the Freight Desk?")


def test_extended_cases():
    from evaluation.extended import questions
    cases = list(questions())
    assert len({c.question for c in cases}) == 72
    assert sum(bool(c.facts) for c in cases) == 48


def test_controlled_faults():
    report = measure()
    assert report["compact"] == report["verified"]
    for kind, outcome in report["verified"].items():
        assert outcome["total"] == 24
        assert outcome["accepted"] == (24 if kind in {"supported", "multi_page"} else 0)
    assert report["baseline"]["supported"]["accepted"] == 24
