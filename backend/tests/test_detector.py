import pytest

from thrift_ai.routing.detector import KnownTaskType, detect, task_type_from_tag


def _req(text, **extra):
    return {"model": "claude-opus-5-5", "max_tokens": 100, "messages": [{"role": "user", "content": text}], **extra}


@pytest.mark.parametrize("text,expected", [
    ("Fix the bug in this Python function:\n```python\ndef add(a, b): return a - b\n```", "coding"),
    ("Summarise this article into 5 key points: The quarterly results ...", "summarization"),
    ("Translate 'good morning, how are you' into Spanish", "translation"),
    ("Classify the sentiment of this review as positive, negative or neutral: great product", "classification"),
    ("Extract the invoice number, date and total from this invoice into JSON", "extraction"),
    ("Draft a polite email to a customer about a delayed order", "writing"),
    ("Solve step by step: a train leaves at 3pm at 60 km/h ... how many hours until they meet?", "reasoning"),
    ("Analyse the pros and cons of moving our infrastructure to Kubernetes, with trade-offs", "analysis"),
])
def test_confident_detection(text, expected):
    d = detect(_req(text))
    assert d.task_type == expected
    assert d.confident


def test_search_tool_means_web_research():
    d = detect(_req("What happened with the merger?", tools=[{"type": "web_search_20260318", "name": "web_search"}]))
    assert d.task_type == "web-research"


def test_vague_request_is_not_confident():
    d = detect(_req("Can you take a look at this for me"))
    assert not d.confident


def test_discovered_type_keywords_are_recognised():
    diagrams = KnownTaskType("diagram-creation", ("diagram", "flowchart", "mermaid"))
    d = detect(_req("Make a flowchart diagram of our signup process"), [diagrams])
    assert d.task_type == "diagram-creation" and d.confident


@pytest.mark.parametrize("tag,expected", [
    ("code-review", "coding"),
    ("Ticket Summary", "summarization"),
    ("translation", "translation"),
    ("research-report", "analysis"),
    ("web-search", "web-research"),
    ("checkout-page", None),
    (None, None),
])
def test_tag_mapping(tag, expected):
    assert task_type_from_tag(tag) == expected


def test_tag_maps_to_discovered_type():
    assert task_type_from_tag("diagram-builder", [KnownTaskType("diagram-creation", ("diagram",))]) == "diagram-creation"
