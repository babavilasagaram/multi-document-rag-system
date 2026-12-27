import json

import pytest

from app.generation import compact, grounding


def verify(module, question, *texts):
    chunks = [{"text": t} for t in texts]
    if module is compact:
        raw = [[i, text] for i, text in enumerate(texts, 1)]
    else:
        raw = dict(claims=[dict(source=i, claim=text, quote=text) for i, text in enumerate(texts, 1)])
    return module.verify(json.dumps(raw), chunks, question)


@pytest.mark.parametrize("module", [compact, grounding])
@pytest.mark.parametrize("prefix", ["At", "In", "For", "From", "By", "On"])
def test_introductory_preposition_preserves_subject(module, prefix):
    q = f"{prefix} Green Ridge, what are the limit and procedure?"
    assert verify(module, q, "Green Ridge allows 25 hikers.", "Green Ridge procedure: book ahead.")
    assert not verify(module, q, "Blue Ridge allows 25 hikers.", "Blue Ridge procedure: book ahead.")
    assert not verify(module, "At Cardiff, what is the limit?", "Bristol allows 25 hikers.")


Q = "Do the coastal and inland reports agree on the Green Ridge limit?"
A = "The coastal report lists the Green Ridge limit as 21 hikers."
B = "The inland report lists the Green Ridge limit as 24 hikers."


@pytest.mark.parametrize("module", [compact, grounding])
def test_agreement_needs_same_metric_and_units(module):
    assert verify(module, Q, A, B).startswith("The reports disagree on this figure.[1][2]")
    assert verify(module, Q, A, B.replace("24", "21.0")).startswith("The reports agree on this figure.")
    for altered in (B.replace("limit", "population"), B.replace("hikers", "groups"),
                    B.replace("inland", "coastal"), B.replace("24", "about 24")):
        result = verify(module, Q, A, altered)
        assert result and not result.startswith("The reports")
    assert not verify(module, "Compare Green Ridge.", A, B).startswith("The reports")
    assert not verify(module, Q, A).startswith("The reports")


def test_frequency_filter_retains_qualifications():
    interval = "Green Ridge sampling interval is 15 minutes."
    procedure = "Green Ridge procedure: store logs securely."
    q = "How often are samples taken at Green Ridge?"
    assert verify(compact, q, procedure, interval) == interval + "[2]"
    assert procedure in verify(compact, q.replace("?", " and what is the procedure?"), procedure, interval)
    for suffix in ("only during summer.", "check twice daily.", "wait 30 minutes."):
        extra = "Green Ridge procedure: " + suffix
        assert extra in verify(compact, q, interval, extra)


def test_previous_subject_does_not_pollute_followup(monkeypatch):
    from app.api.routes.research import stream_answer
    from app.config import settings
    from app.generation import generator
    monkeypatch.setattr(settings, "compact_answers", True)
    monkeypatch.setattr(generator, "invoke_model", lambda *_: json.dumps([[1, A], [2, B]]))
    hits = [dict(text=t, similarity=.9, metadata=dict(source=f"{i}.pdf", page=1))
            for i, t in enumerate((A, B))]
    cited = []
    stream = stream_answer("Previously discussed Blue Ridge.\nCurrent question: " + Q, hits,
                           "tester", cited, current_question=Q)
    with pytest.raises(StopIteration) as response:
        next(stream)
    assert "reports disagree" in response.value.value
    assert {s["source"] for s in cited} == {"0.pdf", "1.pdf"}
