"""Offline evidence-quality verification for P3-06 Section 4.

Tests HTML boilerplate removal, preservation of article-bearing <header> elements,
code-block indentation/newline preservation, PEP metadata demotion, technical prose
and code boosting, official documentation preference, exact/substring/near-duplicate
removal, honest insufficient-evidence reporting, and wire-budget citation selection.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import process_time
from typing import Literal
from uuid import uuid4

import pytest

from ai_assistant.api.services import _estimate_synthesis_wire_bytes, live_wire_limit
from ai_assistant.llm.contracts import Classification
from ai_assistant.llm.profiles import get_live_chat_profile
from ai_assistant.retrieval.contracts import (
    RetrievalLimits,
    RetrievalQuery,
    SourceIdentity,
    TrustLabel,
)
from ai_assistant.retrieval.network import extract_html_document
from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator
from ai_assistant.retrieval.search import (
    _is_metadata_block,
    assemble_context,
    chunk_document,
    retrieve_from_sources,
    score_chunk,
)
from ai_assistant.retrieval.sources import LoadedDocument


class _StaticSource:
    def __init__(
        self,
        kind: Literal["external_browser", "external_search"],
        docs: tuple[tuple[str, str, str, str], ...],
    ) -> None:
        self._kind = kind
        self._docs = docs

    @property
    def kind(self) -> Literal["external_browser", "external_search"]:
        return self._kind

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None = None,
        deadline: float,
        configured_secrets: tuple[str, ...] = (),
    ) -> tuple[tuple[LoadedDocument, ...], int, int]:
        trust = (
            TrustLabel.EXTERNAL_PUBLIC_BROWSER
            if self._kind == "external_browser"
            else TrustLabel.EXTERNAL_PUBLIC_SEARCH
        )
        loaded = tuple(
            LoadedDocument(
                source=SourceIdentity(
                    source_id=source_id,
                    kind=self._kind,
                    origin=origin,
                    trust=trust,
                    content_sha256=sha256(text.encode("utf-8")).hexdigest(),
                    source_url=url,
                    retrieved_at=NOW,
                ),
                text=text,
                classes=frozenset({Classification.PUBLIC}),
            )
            for source_id, origin, url, text in self._docs
        )
        return loaded, 0, 0


NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

PEP_695_HTML = """<!doctype html>
<html lang="en">
<head>
  <title>PEP 695 – Type Parameter Syntax | peps.python.org</title>
  <meta name="description" content="PEP 695 introduces type parameter syntax." />
</head>
<body>
  <nav class="site-nav"><a href="/">Home</a><a href="/pep-0001/">PEP Index</a></nav>
  <aside class="sphinxsidebar">
    <div class="toctree-wrapper">Contents: Abstract, Rationale, Specification</div>
  </aside>
  <div class="related" role="navigation">Breadcrumb: PEPs &gt; PEP 695</div>
  <main>
    <section id="pep-content">
      <header>
        <h1>PEP 695 – Type Parameter Syntax</h1>
        <p>PEP 695 adds compact syntax for generic functions, classes, and type aliases.</p>
      </header>
      <dl>
        <dt>PEP:</dt><dd>695</dd>
        <dt>Title:</dt><dd>Type Parameter Syntax</dd>
        <dt>Author:</dt><dd>Eric Traut</dd>
        <dt>Sponsor:</dt><dd>Guido van Rossum</dd>
        <dt>Status:</dt><dd>Final</dd>
        <dt>Type:</dt><dd>Standards Track</dd>
        <dt>Topic:</dt><dd>Typing</dd>
        <dt>Created:</dt><dd>15-Jun-2022</dd>
        <dt>Python-Version:</dt><dd>3.12</dd>
      </dl>
      <h2>Specification</h2>
      <p>Type parameters are declared directly in square brackets after the name of a
      generic function, class, or type alias, eliminating separate TypeVar boilerplate
      and scoping each type parameter tightly to its declaration.</p>
      <pre><code>def max[T](args: Iterable[T]) -&gt; T:
    return sorted(args)[-1]

class ClassA[T: str]:
    def method1(self) -&gt; T:
        ...

type Point[T] = tuple[T, T]</code></pre>
      <p>A type parameter list may also include bounds using a colon or constraints using
      a tuple, while variance is inferred automatically by static type checkers.</p>
    </section>
  </main>
  <footer>Copyright Python Software Foundation. Edit this page.</footer>
</body>
</html>
"""


def test_html_extractor_strips_chrome_keeps_article_header_and_code_blocks() -> None:
    doc = extract_html_document(PEP_695_HTML, base_url="https://peps.python.org/pep-0695/")
    assert doc.title.startswith("PEP 695")
    # Boilerplate nav, sidebar TOC, breadcrumbs, and footer removed.
    assert "PEP Index" not in doc.text
    assert "toctree" not in doc.text.lower()
    assert "Breadcrumb:" not in doc.text
    assert "Copyright Python Software Foundation" not in doc.text
    # Article-bearing <header> content MUST be preserved!
    assert "PEP 695 adds compact syntax for generic functions" in doc.text
    # Code block newlines and indentation preserved.
    assert "def max[T](args: Iterable[T]) -> T:" in doc.text
    assert "    return sorted(args)[-1]" in doc.text
    assert "type Point[T] = tuple[T, T]" in doc.text


def test_header_only_article_is_not_discarded() -> None:
    html = """<!doctype html><html><body>
      <header>
        <h1>Session Fixation Defense</h1>
        <p>Applications must regenerate the session identifier immediately after login.</p>
      </header>
      <nav><a href="/logout">Logout</a></nav>
    </body></html>"""
    doc = extract_html_document(html, base_url="https://docs.python.org/3/library/secrets.html")
    assert "Session Fixation Defense" in doc.text
    assert "regenerate the session identifier immediately after login" in doc.text
    assert "Logout" not in doc.text


def test_pep695_substantive_syntax_outranks_metadata_header_and_fits_wire_limit() -> None:
    parsed = extract_html_document(PEP_695_HTML, base_url="https://peps.python.org/pep-0695/")
    source = _StaticSource(
        "external_browser",
        (
            (
                "browser:pep-695",
                "browser/peps.python.org",
                "https://peps.python.org/pep-0695/",
                parsed.text,
            ),
        ),
    )
    query = RetrievalQuery(
        text="PEP 695 type parameter syntax",
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_browser",),
        limits=RetrievalLimits(max_results=3, max_excerpt_chars=500),
    )
    bundle = retrieve_from_sources(query, (source,))
    assert bundle.status == "matched"
    top = bundle.excerpts[0]
    assert "def max[T]" in top.text or "Type parameters are declared directly" in top.text
    assert "Author:" not in top.text or "def max[T]" in top.text
    assert top.excerpt_sha256 == sha256(top.text.encode("utf-8")).hexdigest()

    # Check DeepSeek Flash 1,792-byte compact wire guard admits substantive [src-1].
    profile = get_live_chat_profile("deepseek-flash-nonthinking-2026-12", NOW)
    limit = live_wire_limit(profile)
    single_bundle = bundle.model_copy(
        update={"excerpts": (bundle.excerpts[0],), "citations": (bundle.citations[0],)}
    )
    ctx = assemble_context(query, single_bundle, compact_wire=True)
    wire = _estimate_synthesis_wire_bytes(RetrievalOrchestrator.build_request(query, ctx))
    assert wire <= limit


def test_metadata_block_demoted_vs_code_and_prose() -> None:
    terms = ("pep", "695", "type", "parameter", "syntax")
    phrase = "pep 695 type parameter syntax"
    meta = (
        "PEP: 695\n"
        "Title: Type Parameter Syntax\n"
        "Author: Eric Traut\n"
        "Sponsor: Guido van Rossum\n"
        "Status: Final\n"
        "Created: 15-Jun-2022\n"
        "Python-Version: 3.12\n"
    )
    technical = (
        "PEP 695 type parameter syntax lets developers declare generic functions and classes "
        "directly with square brackets without manually instantiating TypeVar objects.\n"
        "def max[T](args: Iterable[T]) -> T:\n"
        "    return sorted(args)[-1]\n"
    )
    meta_score, meta_hits = score_chunk(meta, terms, phrase)
    tech_score, tech_hits = score_chunk(technical, terms, phrase)
    assert meta_score > 0 and meta_hits
    assert tech_score > 0 and tech_hits
    assert tech_score >= meta_score * 3
    assert score_chunk("Unrelated gardening advice about soil.", terms, phrase) == (0, ())


def test_duplicate_canonical_urls_and_near_duplicate_excerpts_removed() -> None:
    shared = (
        "PEP 695 type parameter syntax introduces compact square-bracket syntax for generic "
        "functions such as def max[T](args: Iterable[T]) -> T across Python 3.12 modules."
    )
    source = _StaticSource(
        "external_search",
        (
            (
                "search:a",
                "search/peps.python.org",
                "https://peps.python.org/pep-0695/",
                shared,
            ),
            (
                "search:b",
                "search/peps.python.org",
                "https://peps.python.org/pep-0695",
                shared,
            ),
            (
                "search:c",
                "search/docs.python.org",
                "https://docs.python.org/3/whatsnew/3.12.html",
                (
                    "Type aliases in Python 3.12 can use the new type statement: "
                    "type Point[T] = tuple[T, T] for lazy evaluation of forward references."
                ),
            ),
        ),
    )
    query = RetrievalQuery(
        text="PEP 695 type parameter syntax",
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_search",),
        limits=RetrievalLimits(max_results=5, max_excerpt_chars=500),
    )
    bundle = retrieve_from_sources(query, (source,))
    assert bundle.status == "matched"
    assert len(bundle.excerpts) == 2
    assert bundle.excerpts[0].source.source_url in {
        "https://peps.python.org/pep-0695/",
        "https://docs.python.org/3/whatsnew/3.12.html",
    }


def test_section_aware_chunking_preserves_bounds_and_locations() -> None:
    text = (
        "# Overview\n"
        + ("A" * 160)
        + "\n\n"
        + "# Code Example\n"
        + "def identity[T](value: T) -> T:\n"
        + "    return value\n"
    )
    chunks = chunk_document(text, max_excerpt_chars=240)
    assert len(chunks) >= 2
    for loc, body in chunks:
        assert len(body) <= 240
        assert loc.start_line >= 1
        assert loc.end_line >= loc.start_line
        assert text[loc.start_char : loc.end_char].strip() == body


def test_official_docs_and_substantive_browser_preference_skip_metadata() -> None:
    browser_src = _StaticSource(
        "external_browser",
        (
            (
                "browser:meta",
                "browser/peps.python.org",
                "https://peps.python.org/pep-0695/",
                (
                    "PEP: 695\nTitle: Type Parameter Syntax\nAuthor: Eric Traut\n"
                    "Status: Final\nPython-Version: 3.12\n"
                ),
            ),
        ),
    )
    search_src = _StaticSource(
        "external_search",
        (
            (
                "search:unofficial",
                "search/blog.example.org",
                "https://blog.example.org/pep695",
                (
                    "PEP 695 type parameter syntax allows generic classes to be written cleanly. "
                    "class Box[T]: def get(self) -> T: return self.value"
                ),
            ),
            (
                "search:official",
                "search/docs.python.org",
                "https://docs.python.org/3/reference/compound_stmts.html",
                (
                    "PEP 695 type parameter syntax allows generic classes to be written cleanly. "
                    "class Pair[T, U]: def first(self) -> T: return self.a"
                ),
            ),
        ),
    )
    query = RetrievalQuery(
        text="PEP 695 type parameter syntax",
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_browser", "external_search"),
        limits=RetrievalLimits(max_results=3, max_excerpt_chars=500),
    )
    bundle = retrieve_from_sources(query, (browser_src, search_src))
    assert bundle.status == "matched"
    assert bundle.excerpts[0].source.source_url == (
        "https://docs.python.org/3/reference/compound_stmts.html"
    )
    assert bundle.excerpts[0].source.trust == TrustLabel.EXTERNAL_PUBLIC_SEARCH


def test_insufficient_evidence_reported_honestly() -> None:
    src = _StaticSource(
        "external_browser",
        (
            (
                "browser:empty",
                "browser/docs.python.org",
                "https://docs.python.org/3/whatsnew/index.html",
                "Python release schedule notes covering packaging calendars.",
            ),
        ),
    )
    query = RetrievalQuery(
        text="quantum homomorphic lattice cryptography",
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_browser",),
    )
    bundle = retrieve_from_sources(query, (src,))
    assert bundle.status == "insufficient"
    assert bundle.excerpts == ()
    assert bundle.citations == ()
    assert bundle.insufficient_reason == "NO_MATCHING_SOURCES"


def test_source_identity_trust_boundary_preserved() -> None:
    ident = SourceIdentity(
        source_id="browser:doc",
        kind="external_browser",
        origin="browser/docs.python.org",
        trust=TrustLabel.EXTERNAL_PUBLIC_BROWSER,
        content_sha256="a" * 64,
        source_url="https://docs.python.org/3/",
        retrieved_at=NOW,
    )
    assert ident.trust == TrustLabel.EXTERNAL_PUBLIC_BROWSER


LEAD = "<p>" + "Session identifiers must be regenerated after every sign-in. " * 3 + "</p>"


@pytest.mark.parametrize(
    "page",
    [
        # Sphinx (docs.python.org): nested div end tags must not end the article early.
        '<div class="document"><div class="body" role="main">{lead}'
        '<div class="highlight-python3"><div class="highlight"><pre>x = 1</pre></div></div>'
        "<p>Text after the code block.</p></div></div>",
        "<article>{lead}<article>Nested</article><p>Text after the code block.</p></article>",
        "<main>{lead}<nav>Menu<nav>Sub</nav>More</nav><p>Text after the code block.</p></main>",
    ],
)
def test_main_content_continues_after_nested_elements(page: str) -> None:
    html = page.format(lead=LEAD) + "<div>Outside the article</div>"
    text = extract_html_document(html, base_url="https://docs.python.org/3/").text
    assert "Text after the code block." in text
    assert "Outside the article" not in text
    assert "Menu" not in text and "More" not in text


def test_highlighted_code_keeps_spaces_and_prose_drops_source_indentation() -> None:
    html = (
        "<pre>type <b>Point</b>[T] = <i>tuple</i>[T, T]\n    return <b>x</b></pre>"
        "<p>First line\n          second   line</p>"
    )
    text = extract_html_document(html, base_url="https://docs.python.org/3/").text
    assert "type Point[T] = tuple[T, T]\n    return x" in text
    assert "First line\nsecond line" in text


def test_page_wrapped_in_a_form_keeps_its_article() -> None:
    html = (
        '<form id="aspnetForm"><p>Rotate the session.</p><button>Send</button></form>'
        '<form role="search">Search box</form>'
    )
    text = extract_html_document(html, base_url="https://docs.python.org/3/").text
    assert text == "Rotate the session."


@pytest.mark.parametrize("tag", ["main", "nav"])
def test_hostile_nesting_is_parsed_in_linear_time(tag: str) -> None:
    def cost(count: int) -> float:
        html = f"<{tag}>" * count + "</x>" * count
        started = process_time()
        extract_html_document(html, base_url="https://docs.python.org/3/")
        return process_time() - started

    # Quadratic parsing took over 5 s here; linear parsing takes about 0.2 s.
    assert cost(20_000) < 2.5


@pytest.mark.parametrize(
    ("text", "metadata"),
    [
        ("PEP 695 type parameter syntax allows generic classes to be written cleanly.", False),
        ("Type parameters are declared directly in square brackets after the name.", False),
        ("Note: Always regenerate the session identifier after login.", False),
        ("Author: Eric Traut\nStatus: Final\nTable of Contents", True),
    ],
)
def test_metadata_detection_does_not_demote_prose(text: str, metadata: bool) -> None:
    assert _is_metadata_block(text) is metadata


def test_official_host_preference_includes_www() -> None:
    texts = "Write-ahead logging lets readers continue while one writer commits its transaction."
    source = _StaticSource(
        "external_search",
        (
            ("search:a", "search/blog.example.org", "https://blog.example.org/wal", texts + " A"),
            ("search:b", "search/www.sqlite.org", "https://www.sqlite.org/wal.html", texts),
        ),
    )
    query = RetrievalQuery(
        text="write-ahead logging",
        owner="owner",
        subject=uuid4(),
        source_kinds=("external_search",),
    )
    bundle = retrieve_from_sources(query, (source,))
    assert [e.source.source_id for e in bundle.excerpts] == ["search:b"]
