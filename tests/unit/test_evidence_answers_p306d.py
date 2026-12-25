"""Evidence must answer the question: a statement of the form plus an example of it (P3-06D).

``pep_0695_live.html`` is the one real page: the exact response, fetched once by the app's guarded
fetcher (see the JSON beside it). ``pep_0695_reconstructed.html`` is a stand-in written before
that. One of its passages matches, byte for byte, an excerpt digest recorded by the failed live run.
"""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from evidence_subjects_p306d import SUBJECTS, Subject
from test_evidence_selection_p306 import (
    ITEM_B_QUERY,
    ITEM_B_QUESTION,
    ITEM_B_SNIPPETS,
    PEP_TITLE,
    pages,
    retrieve,
    search,
    select,
    texts,
)

from ai_assistant.retrieval.network import extract_html_document
from ai_assistant.retrieval.passages import heading_lines
from ai_assistant.retrieval.search import _back_matter_spans, _topic_bonus, chunk_document

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
URL = "https://peps.python.org/pep-0695/"
STATEMENT = "in square brackets after"
EXAMPLE = "class ClassA[T: str]:\n    def method1(self) -> T:"
MOTIVATION = ("Motivation", "Points of Confusion", "source of confusion", "This is a source of")


@pytest.fixture(params=["reconstructed", "live"])
def pep(request: pytest.FixtureRequest) -> str:
    html = (FIXTURES / f"pep_0695_{request.param}.html").read_text("utf-8")
    return extract_html_document(html, base_url=URL).text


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


def test_the_fetched_page_is_the_one_recorded() -> None:
    record = json.loads((FIXTURES / "pep_0695_live.json").read_text("utf-8"))
    assert sha256((FIXTURES / "pep_0695_live.html").read_bytes()).hexdigest() == record["sha256"]


def test_search_snippets_do_not_displace_the_answer(pep: str) -> None:
    """The connected step ranks search snippets together with the fetched page."""
    bundle = retrieve(ITEM_B_QUERY, search(*ITEM_B_SNIPPETS), pages((URL, PEP_TITLE, pep)))
    chosen, size = select(bundle, ITEM_B_QUERY, ITEM_B_QUESTION)
    assert STATEMENT in "\n".join(chosen) and EXAMPLE in "\n".join(chosen), chosen
    assert size <= 1792


@pytest.mark.parametrize("prefix", ["", "PEP 695 "])
@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("scoping rules", "When the new syntax is used, a new lexical scope is introduced"),
        ("upper bound syntax example", "is assumed to be object.\n\nclass ClassA[T: str]: ..."),
    ],
)
def test_a_narrow_question_finds_its_own_section(prefix: str, question: str, answer: str) -> None:
    html = (FIXTURES / "pep_0695_live.html").read_text("utf-8")
    text = extract_html_document(html, base_url=URL).text
    bundle = retrieve(prefix + question, pages((URL, PEP_TITLE, text)))
    chosen, _ = select(bundle, prefix + question, prefix + question)
    assert answer in "\n".join(chosen), chosen


def test_a_heading_that_names_the_topic_wins_over_repeated_words() -> None:
    page = """Backups

The backup tool stores files. A backup is scheduled by the backup service, and every backup file
is kept until the backup service removes the file from the backup store.

Encrypting

A file can be protected with a key, which is defined in the vault before the first run.
"""
    assert _topic_bonus("Encrypting", "Backups", ("encrypts",)) == 20
    assert _topic_bonus("Backups", "Backups", ("backup", "encrypts")) == 0
    contents = "Contents\nEncrypting\nStorage\nLimits"
    assert _topic_bonus(contents, "Backups", ("encrypts",)) == 0
    bundle = retrieve("backup file encrypting rules", pages((URL, "Backups", page)))
    assert bundle.excerpts[0].text.startswith("Encrypting")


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
            if text.count(f"\n{heading}\n") < 2:
                continue  # Only the contents entry is left: the app keeps the first 32,768 chars.
            begins = text.rindex(f"\n{heading}\n") + 1
            assert not location.start_char < begins < location.end_char, heading


def test_a_contents_entry_is_not_the_section_even_when_the_page_is_cut(pep: str) -> None:
    """The fetched PEP ends before "Rejected Ideas". Its contents entry demoted the whole page."""
    spans = _back_matter_spans(pep)
    specification = pep.rindex("\nSpecification\n")
    assert not any(start <= specification < end for start, end in spans)

    names = ["Overview", "Usage", "Options", "Rejected Ideas", "Appendix", "Copyright"]
    body = [f"{name}\n\nThis section is about {name.lower()}." for name in names]
    contents = "\n\n".join(names)
    cut = "\n\n".join([contents, *body[:3]])
    whole = "\n\n".join([contents, *body])
    assert _back_matter_spans(cut) == []
    assert _back_matter_spans(whole) == [(whole.rindex("Rejected Ideas\n"), len(whole))]


def test_an_indented_comment_is_not_a_heading() -> None:
    assert heading_lines(["class A:", "    # Refers to the name", "    x(T)"]) == set()


def test_code_stays_with_the_sentence_that_introduces_it(pep: str) -> None:
    bodies = [body for _, body in chunk_document(pep, max_excerpt_chars=450)]
    assert any("With the new syntax, it looks like this." in b and EXAMPLE in b for b in bodies)
    assert any("Defining a generic class prior" in b and "_T_co = TypeVar" in b for b in bodies)
