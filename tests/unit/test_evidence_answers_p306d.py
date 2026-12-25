"""Evidence must answer the question: a statement of the form plus an example of it (P3-06D).

``pep_0695_reconstructed.html`` was written offline, because the rendered PEP named in the work
order was not in the repository. One of its passages matches, byte for byte, an excerpt digest
recorded by the failed live run. If ``pep_0695_rendered.html`` is added, the same tests use it too.
"""

from hashlib import sha256
from pathlib import Path

import pytest
from evidence_subjects_p306d import SUBJECTS, Subject
from test_evidence_selection_p306 import (
    ITEM_B_QUERY,
    ITEM_B_QUESTION,
    PEP_TITLE,
    pages,
    retrieve,
    select,
    texts,
)

from ai_assistant.retrieval.network import extract_html_document
from ai_assistant.retrieval.search import chunk_document

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
URL = "https://peps.python.org/pep-0695/"
STATEMENT = "in square brackets after"
EXAMPLE = "class ClassA[T: str]:\n    def method1(self) -> T:"
MOTIVATION = ("Motivation", "Points of Confusion", "source of confusion", "This is a source of")


@pytest.fixture(params=["reconstructed", "rendered"])
def pep(request: pytest.FixtureRequest) -> str:
    path = FIXTURES / f"pep_0695_{request.param}.html"
    if not path.is_file():
        pytest.skip(f"{path.name} is not in the repository")
    return extract_html_document(path.read_text("utf-8"), base_url=URL).text


def test_the_stand_in_reproduces_a_recorded_live_excerpt() -> None:
    page = (FIXTURES / "pep_0695_reconstructed.html").read_text("utf-8")
    text = extract_html_document(page, base_url=URL).text
    start = text.index("confusion by declaring type parameters at a natural place")
    end = text.index("proposes to add new syntax") + len("proposes to add new syntax that makes")
    end = text.index("\n", text.index("clear.", end))
    assert sha256(text[start:end].encode()).hexdigest() == (
        "e74830059f1108f618f5071aedabb63eb80166663299f335845ef60eea06ce15"
    )


def test_syntax_question_selects_the_statement_and_a_new_example(pep: str) -> None:
    bundle = retrieve(ITEM_B_QUERY, pages((URL, PEP_TITLE, pep)))
    chosen, size = select(bundle, ITEM_B_QUERY, ITEM_B_QUESTION)
    joined = "\n".join(chosen)
    assert STATEMENT in joined and EXAMPLE in joined, chosen
    assert size <= 1792
    for wrong in (*MOTIVATION, "Syntax Error", "checker error", "Generic[_T_co]", "using S, T"):
        assert wrong not in joined


def test_why_question_still_selects_motivation(pep: str) -> None:
    question = "Why was PEP 695 type parameter syntax introduced?"
    bundle = retrieve(question, pages((URL, PEP_TITLE, pep)))
    chosen, _ = select(bundle, question, question)
    reasons = pep[pep.rindex("\nMotivation\n") : pep.rindex("\nSummary Examples\n")]
    assert chosen and all(text in reasons for text in chosen), chosen


@pytest.mark.parametrize("name", SUBJECTS)
def test_other_subjects_select_the_statement_and_the_example(name: str) -> None:
    subject: Subject = SUBJECTS[name]
    page = ("https://example.org/doc", subject.title, subject.page)
    bundle = retrieve(subject.question, pages(page))
    chosen, _ = select(bundle, subject.question, subject.question)
    joined = "\n".join(chosen)
    assert subject.statement in " ".join(joined.split()), texts(bundle)
    assert subject.example in joined, texts(bundle)
    for wrong in subject.distractors:
        assert wrong not in joined, wrong


@pytest.mark.parametrize("limit", [240, 450, 600])
def test_chunks_are_verbatim_and_never_cross_a_heading(pep: str, limit: int) -> None:
    text = f"{PEP_TITLE}\n{pep}"
    lines = text.splitlines()
    for location, body in chunk_document(text, max_excerpt_chars=limit):
        assert len(body) <= limit
        assert text[location.start_char : location.end_char].strip() == body
        assert body.splitlines()[0].strip() in lines[location.start_line - 1]
        assert body.splitlines()[-1].strip() in lines[location.end_line - 1]
        # The contents list names every heading, so use where each section really begins.
        for heading in ("Motivation", "Summary Examples", "Specification", "Rejected Ideas"):
            begins = text.rindex(f"\n{heading}\n") + 1
            assert not location.start_char < begins < location.end_char, heading


def test_code_stays_with_the_sentence_that_introduces_it(pep: str) -> None:
    bodies = [body for _, body in chunk_document(pep, max_excerpt_chars=450)]
    assert any("With the new syntax, it looks like this." in b and EXAMPLE in b for b in bodies)
    assert any("Defining a generic class prior" in b and "_T_co = TypeVar" in b for b in bodies)
