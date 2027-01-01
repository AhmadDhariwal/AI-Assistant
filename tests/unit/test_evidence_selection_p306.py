"""Evidence ranking, content deduplication and wire-budget selection (P3-06 Item B defects).

The two search snippets in ``ITEM_B_SNIPPETS`` are captured data: they hash to the excerpt
digests recorded by the failed live run. ``ITEM_B_PAGE`` is RECONSTRUCTED: the fetched page was
not retained, so its text only imitates the structure (explanation in the middle, syntax errors
near the end). Every other page here is synthetic.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import process_time
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from ai_assistant.api.services import (
    _RESEARCH_EXCERPT_MAX_CHARS,
    Services,
    _estimate_synthesis_wire_bytes,
    _StoredResearchEvidence,
    live_wire_limit,
)
from ai_assistant.llm.profiles import get_live_chat_profile
from ai_assistant.retrieval.browser_adapter import (
    BrowserRetrievalSource,
    PageMetadata,
    PageSnapshot,
)
from ai_assistant.retrieval.contracts import RetrievalBundle, RetrievalLimits, RetrievalQuery
from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator
from ai_assistant.retrieval.search import assemble_context, retrieve_from_sources, verify_bundle
from ai_assistant.retrieval.search_adapter import (
    SearchResponse,
    SearchResult,
    SearchRetrievalSource,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
PROFILE = "deepseek-flash-nonthinking-2026-12"
Snippet = tuple[str, str, str]  # url, title, snippet

PEP_TITLE = "PEP 695 – Type Parameter Syntax | peps.python.org"
PEP_HEAD = "# PEP 695 – Type Parameter Syntax\n## Summary Examples\n"
ITEM_B_SNIPPETS: tuple[Snippet, ...] = (
    (
        "https://peps.python.org/pep-0695",
        PEP_TITLE,
        PEP_HEAD + '`from typing import Generic, TypeVar _T_co = TypeVar("_T_co", covariant=True, '
        "bound=str) class ClassA(Generic[_T_co]): def method1(self) -> _T_co: ...`",
    ),
    (
        "https://peps.python.org/695",
        PEP_TITLE,
        PEP_HEAD + '`fromtypingimport Generic, TypeVar _T_co = TypeVar("_T_co", covariant=True, '
        "bound=str) classClassA(Generic[_T_co]): defmethod1(self) -> _T_co: ...`",
    ),
)
ITEM_B_DIGESTS = [
    "e85fe60b1d4a7a2c5eff73f05917a98f4047d4a74b7f98432fff893702c3bcf2",
    "8f3ee8f8091eadfae1c92ee23a0f9e890af9ab8b92090c86b13b430d0cf86753",
]
ITEM_B_QUERY = (
    "Python PEP 695 type parameter syntax official documentation synthesize concise cited "
    "explanation"
)
ITEM_B_QUESTION = (
    "Research Python PEP 695 type parameter syntax in official Python documentation and "
    "synthesize a concise cited explanation."
)
EXPLANATION = "Type parameters are declared in square brackets directly after the name"
ITEM_B_PAGE = f"""PEP 695 – Type Parameter Syntax

PEP: 695
Title: Type Parameter Syntax
Author: Eric Traut
Status: Final
Type: Standards Track
Python-Version: 3.12

Motivation

As defined in PEP 484, type variables lack syntax support. Their scope is confusing to
readers, and every library must create a TypeVar object before it can be used.

Summary Examples

Defining a generic class prior to this PEP looks something like this.

from typing import Generic, TypeVar

_T_co = TypeVar("_T_co", covariant=True, bound=str)

class ClassA(Generic[_T_co]):
    def method1(self) -> _T_co:
        ...

Specification

{EXPLANATION}
of a generic class, function or type alias. This syntax means the parameter is scoped to
that declaration, so no separate TypeVar object is needed.

class ClassA[T: str]:
    def method1(self) -> T:
        ...

def func[T](a: T, b: T) -> T:
    ...

Upper Bounds and Constraints

The evaluated expression after the colon is stored lazily by the compiler, which allows a
forward reference to a class that has not been created yet.

Name Restrictions

The following examples are rejected by the compiler.

class ClassA[T, *T]: ... # Syntax Error

def func1[T, **T](): ... # Syntax Error

class ClassB[T: (str, )]: ... # Type checker error: type parameter syntax

class ClassC[T: 3]: ... # Type checker error: invalid type parameter

Class type parameter names are mangled if they begin with a double underscore.

Appendix A: Survey of Type Parameter Syntax

C++

Support for type parameters in C++ uses angle brackets. The type parameter syntax is a
template that allows a default type.

Java

Java type parameter syntax also uses angle brackets, which allows bounds with extends.
"""


def search(*items: Snippet) -> SearchRetrievalSource:
    results = tuple(
        SearchResult(
            rank=rank,
            title=title,
            url=url,
            snippet=text,
            provider_id="tavily",
            retrieved_at=NOW,
            content_sha256=sha256(f"{title}\n{text}".encode()).hexdigest(),
        )
        for rank, (url, title, text) in enumerate(items, 1)
    )
    return SearchRetrievalSource(
        SearchResponse(
            status="ok" if results else "empty",
            provider_id="tavily",
            query_sha256="a" * 64,
            results=results,
            retrieved_at=NOW,
        )
    )


def pages(*items: Snippet, **metadata: Any) -> BrowserRetrievalSource:
    return BrowserRetrievalSource(
        [
            PageSnapshot(
                metadata=PageMetadata(
                    **{
                        "requested_url": url,
                        "final_url": url,
                        "title": title,
                        "content_type": "text/html",
                        "status_code": 200,
                        "retrieved_at": NOW,
                        "content_sha256": sha256(text.encode()).hexdigest(),
                        "transferred_bytes": len(text),
                        "decompressed_bytes": len(text),
                        **metadata,
                    }
                ),
                text=text,
                adapter_kind="http_readonly",
            )
            for url, title, text in items
        ]
    )


def retrieve(query: str, *sources: Any, results: int = 3) -> RetrievalBundle:
    """Same limits as the connected research step."""
    bundle = retrieve_from_sources(
        RetrievalQuery(
            text=query,
            owner="owner",
            subject=uuid4(),
            source_kinds=("external_search", "external_browser"),
            limits=RetrievalLimits(
                max_results=results,
                max_excerpt_chars=_RESEARCH_EXCERPT_MAX_CHARS,
                max_context_chars=8192,
            ),
        ),
        sources,
    )
    verify_bundle(bundle)
    return bundle


def select(bundle: RetrievalBundle, query: str, question: str) -> tuple[list[str], int]:
    """Selected excerpt texts and their size from the real wire-size function."""
    stored = _StoredResearchEvidence(
        evidence_id=uuid4(),
        owner="owner",
        conversation_id=uuid4(),
        query_text=query,
        bundle=bundle,
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=10),
    )
    host = cast(
        Services,
        SimpleNamespace(
            _settings=SimpleNamespace(protected_credentials=lambda: ()), _clock=lambda: NOW
        ),
    )
    chosen = Services.fitting_citations(host, stored, question, PROFILE)
    pairs = [
        pair
        for pair in zip(bundle.excerpts, bundle.citations, strict=True)
        if pair[1].citation_id in chosen
    ]
    subset = bundle.model_copy(
        update={
            "excerpts": tuple(e for e, _ in pairs),
            "citations": tuple(c for _, c in pairs),
        }
    )
    request = RetrievalQuery(
        text=question,
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_search", "external_browser"),
        limits=RetrievalLimits(max_results=max(1, len(pairs)), max_context_chars=8192),
    )
    size = _estimate_synthesis_wire_bytes(
        RetrievalOrchestrator.build_request(
            request, assemble_context(request, subset, compact_wire=True)
        )
    )
    assert size <= live_wire_limit(get_live_chat_profile(PROFILE, NOW)) == 1792
    return [e.text for e, _ in pairs], size


def texts(bundle: RetrievalBundle) -> list[str]:
    return [e.text for e in bundle.excerpts]


def test_item_b_snippets_are_the_captured_text() -> None:
    assert [
        sha256(f"{title}\n{text}".encode()).hexdigest() for _, title, text in ITEM_B_SNIPPETS
    ] == ITEM_B_DIGESTS


def test_item_b_selects_the_fetched_explanation() -> None:
    page = ("https://peps.python.org/pep-0695/", PEP_TITLE, ITEM_B_PAGE)
    bundle = retrieve(ITEM_B_QUERY, search(*ITEM_B_SNIPPETS), pages(page))
    found = texts(bundle)
    assert sum("ClassA(Generic[_T_co])" in t and "Summary Examples" in t for t in found) <= 1
    assert not any("fromtypingimport" in t for t in found)
    assert EXPLANATION in found[0]
    chosen, _ = select(bundle, ITEM_B_QUERY, ITEM_B_QUESTION)
    assert any(EXPLANATION in t for t in chosen)
    assert not any("Syntax Error" in t for t in chosen)
    for excerpt in bundle.excerpts:  # Verbatim: nothing is repaired or rewritten.
        assert any(
            excerpt.text in raw
            for raw in (
                f"{PEP_TITLE}\n{ITEM_B_PAGE}",
                *(f"{t}\n{s}" for _, t, s in ITEM_B_SNIPPETS),
            )
        )


SUBJECTS = {
    "sqlite": (
        "Research SQLite WAL checkpoint behaviour in the official documentation and summarize it",
        "The WAL checkpoint transfers committed pages",
        """Write-Ahead Logging

Overview

The default method by which SQLite implements atomic commit is a rollback journal.

Checkpointing

The WAL checkpoint transfers committed pages from the log back into the original database
file. A checkpoint occurs when the log reaches 1000 pages, which allows readers to continue.

Error Codes

SQLITE_BUSY error: WAL checkpoint failed
SQLITE_READONLY error: WAL checkpoint denied
SQLITE_IOERR error: WAL checkpoint aborted

Change History

3.7.0 WAL checkpoint added
3.7.6 WAL checkpoint modes added
3.8.8 WAL checkpoint truncate added
""",
    ),
    "photosynthesis": (
        "Explain the light reactions of photosynthesis with cited sources",
        "The light reactions are the first stage",
        """Photosynthesis

History

Early experiments by several naturalists compared plants kept in sealed glass jars.

Mechanism

The light reactions are the first stage of photosynthesis. They convert solar energy into
chemical energy, which means that water is split and oxygen is released as a by-product.

References

Photosynthesis light reactions, volume 1
Photosynthesis light reactions, volume 2
Light reactions of photosynthesis, a bibliography
""",
    ),
    "rust": (
        "Research Rust ownership and borrowing rules and provide a concise cited explanation",
        "Ownership is a set of rules",
        """Understanding Ownership

Getting Started

Install the toolchain and create a new project before reading further.

What Is Ownership?

Ownership is a set of rules that the Rust compiler checks. Borrowing means a reference may
use a value without taking ownership, so the value is dropped exactly once.

let s1 = String::from("hello");
let len = calculate_length(&s1);

Compiler Errors

error[E0382]: borrow of moved value: ownership rules
error[E0499]: cannot borrow twice: Rust borrowing rules
error[E0505]: cannot move out: Rust ownership rules
""",
    ),
}


@pytest.mark.parametrize("name", SUBJECTS)
def test_explanation_outranks_titles_errors_and_changelogs(name: str) -> None:
    question, expected, body = SUBJECTS[name]
    topic = " ".join(question.split()[1:8])
    title = f"{topic} | Official Documentation"
    alias = [
        (f"https://example.org/{n}", title, f"# {topic}\n## Contents\n`{code}`")
        for n, code in (("a", "let x = open(1); x.run()"), ("b", "letx = open(1); x.run()"))
    ]
    bundle = retrieve(question, search(*alias), pages(("https://example.org/p", title, body)))
    assert expected in texts(bundle)[0]
    chosen, _ = select(bundle, question, question)
    assert any(expected in t for t in chosen)


OPPOSITES = [
    ("Session reuse is allowed after sign-in.", "Session reuse is not allowed after sign-in."),
    ("Session reuse isn't safe after sign-in.", "Session reuse is safe after sign-in."),
    ("Session reuse is not able to persist.", "Session reuse is notable to persist."),
    ("Session reuse must be enabled today.", "Session reuse must be disabled today."),
    ("Session reuse expires in 15 minutes.", "Session reuse expires in 50 minutes."),
    ("Session reuse costs 1.23 units now.", "Session reuse costs 12.3 units now."),
    ("Session reuse changed by -5 percent.", "Session reuse changed by 5 percent."),
    ("Session reuse arrived in Python 3.11.", "Session reuse arrived in Python 3.12."),
    ("Session reuse: class Box(Generic[T]): ...", "Session reuse: class Box[T]: ..."),
    ("Session reuse: class Box[T: str]: ...", "Session reuse: class Box[T, str]: ..."),
    ("Session reuse: if state = value: run()", "Session reuse: if state == value: run()"),
    ("Session reuse: call(*tokens)", "Session reuse: call(tokens)"),
]
PADDING = (
    "Session identifiers are rotated by the server whenever the owner signs in, and the "
    "previous session identifier stops working immediately for every connected device. "
)


@pytest.mark.parametrize("same_page", [False, True])
@pytest.mark.parametrize("padding", ["", PADDING])
@pytest.mark.parametrize("pair", OPPOSITES)
def test_contradictory_passages_both_survive(
    pair: tuple[str, str], padding: str, same_page: bool
) -> None:
    urls = ["https://example.org/a", "https://example.org/a" if same_page else "https://b.test/b"]
    items = [(url, "Session reuse", padding + text) for url, text in zip(urls, pair, strict=True)]
    found = texts(retrieve("session reuse", search(*items), results=5))
    assert all(any(text in t for t in found) for text in pair)


def test_contained_passage_is_not_merged_into_its_denial() -> None:
    claim = "Session reuse is allowed after sign-in"
    items = [
        ("https://example.org/a", "Session reuse", claim),
        ("https://example.org/a", "Session reuse", f"It is not true that\n{claim}."),
    ]
    assert len(retrieve("session reuse", search(*items), results=5).excerpts) == 2


@pytest.mark.parametrize("extra", ["Not in 3.12.", "No.", "Removed in 4."])
@pytest.mark.parametrize("longer_first", [False, True])
def test_a_longer_copy_never_loses_its_extra_sentence(extra: str, longer_first: bool) -> None:
    items = [
        ("https://example.org/a", "Session reuse", PADDING),
        ("https://b.test/b", "Session reuse", PADDING + extra),
    ]
    found = texts(retrieve("session reuse", search(*items[:: -1 if longer_first else 1])))
    assert len(found) == 1 and found[0].endswith(extra)


@pytest.mark.parametrize("collapsed_first", [False, True])
def test_merge_keeps_the_readable_copy_with_its_own_provenance(collapsed_first: bool) -> None:
    items = [("https://example.org/z", *ITEM_B_SNIPPETS[0][1:]), ITEM_B_SNIPPETS[1]]
    if collapsed_first:
        items.reverse()
    bundle = retrieve(ITEM_B_QUERY, search(*items))
    assert [e.source.source_url for e in bundle.excerpts] == ["https://example.org/z"]
    assert bundle.excerpts[0].excerpt_sha256 == ITEM_B_DIGESTS[0]


def test_merge_prefers_the_fetched_copy() -> None:
    text = PADDING + "Session reuse is refused."
    bundle = retrieve(
        "session reuse",
        search(("https://docs.python.org/s", "Sessions", text)),
        pages(("https://example.org/p", "Sessions", text)),
    )
    assert [e.source.kind for e in bundle.excerpts] == ["external_browser"]


@pytest.mark.parametrize("known", ["redirect", "canonical", "foreign_canonical", "unknown"])
def test_only_observed_aliases_relax_the_merge(known: str) -> None:
    """A truncated snippet merges into its own page. An unproven alias is never guessed."""
    alias = "https://example.org/old"
    final = "https://example.org/new"
    metadata: dict[str, Any] = {
        "redirect": {"requested_url": alias, "redirect_chain": (alias,), "final_url": final},
        "canonical": {"canonical_url": alias},
        "foreign_canonical": {"canonical_url": "https://other.test/old"},
        "unknown": {},
    }[known]
    snippet_url = "https://other.test/old" if known == "foreign_canonical" else alias
    truncated = "Session identifiers are rotated by the server whenever the owner signs"
    bundle = retrieve(
        "session identifiers rotated",
        search((snippet_url, "Sessions", truncated)),
        pages((final, "Sessions", PADDING), **metadata),
    )
    assert len(bundle.excerpts) == (1 if known in ("redirect", "canonical") else 2)


def test_irrelevant_fetched_page_does_not_beat_a_good_snippet() -> None:
    good = (
        "A WAL checkpoint transfers pages from the log into the database file. "
        "It occurs when the log reaches a size limit, which allows the log to be reused."
    )
    noise = (
        "The official documentation team provides a concise overview of the community. "
        "Volunteers research travel options, and the checkpoint desk is a place to register."
    )
    query = "Research SQLite WAL checkpoint in official documentation, concise overview"
    bundle = retrieve(
        query,
        search(("https://example.org/wal", "Write-ahead log", good)),
        pages(("https://docs.python.org/community", "Community documentation", noise * 3)),
    )
    assert good in texts(bundle)[0]
    chosen, _ = select(bundle, query, query)
    assert any(good in t for t in chosen)


def test_fetched_passage_survives_a_full_result_list_and_a_full_wire() -> None:
    """Good snippets may fill both limits, but not at the cost of the fetched explanation."""
    snippets = [
        (
            f"https://docs.python.org/{n}",
            "WAL checkpoint",
            f"A WAL checkpoint is step {n} of commit, which means pages move to {word}. "
            f"The checkpoint allows the {word} to grow because the log is reused by {word}. "
            f"This checkpoint {word} is used to keep the WAL small, so {word} readers continue. "
            f"Every WAL checkpoint means that {word} durability is preserved for the {word}.",
        )
        for n, word in enumerate(("storage", "memory", "network", "archive"), 1)
    ]
    page = (
        "https://example.org/wal",
        "Logs",
        "A WAL checkpoint copies committed pages back into the database file. Readers keep "
        "using the older pages until they finish their current transaction.",
    )
    query = "SQLite WAL checkpoint"
    bundle = retrieve(query, search(*snippets), pages(page))
    assert len(bundle.excerpts) == 3
    assert any(page[2] in t for t in texts(bundle))
    chosen, _ = select(bundle, query, ITEM_B_QUESTION)
    assert any(page[2] in t for t in chosen)


def test_long_fetched_page_is_bounded_instead_of_dropped() -> None:
    """The extractor returns up to 32,768 characters, which used to exceed the byte limit."""
    filler = "Archive entry – ordinary text about unrelated storage hardware.\n" * 600
    body = "A WAL checkpoint moves committed pages into the database file.\n\n" + filler
    bundle = retrieve("WAL checkpoint", pages(("https://example.org/wal", "Logs", body[:32_768])))
    assert "A WAL checkpoint moves" in texts(bundle)[0]


def test_instruction_words_do_not_make_a_page_relevant() -> None:
    text = "This official documentation provides a concise cited explanation of gardening."
    bundle = retrieve(ITEM_B_QUERY, search(("https://example.org/g", "Garden", text)))
    assert bundle.status == "insufficient"


def test_selection_is_deterministic() -> None:
    page = ("https://peps.python.org/pep-0695/", PEP_TITLE, ITEM_B_PAGE)
    runs = [
        retrieve(ITEM_B_QUERY, search(*ITEM_B_SNIPPETS), pages(page)).model_dump(mode="json")
        for _ in range(3)
    ]
    assert runs[0] == runs[1] == runs[2]


def test_large_repetitive_input_has_bounded_cost() -> None:
    line = "Type parameter syntax is not a [T: str] rule, which means 3.12 allows it. "
    wide = [(f"https://example.org/{n}", "Type parameter", line * 430) for n in range(3)]
    varied = "\n".join(f"Type parameter syntax means rule {n} allows item {n}." for n in range(600))
    started = process_time()
    bundle = retrieve(
        ITEM_B_QUERY, pages(*wide, ("https://example.org/v", "Type", varied)), results=12
    )
    # About 0.2 s here. Pairwise comparison of every passage would take far longer.
    assert process_time() - started < 1.5
    assert len(bundle.excerpts) > 1
