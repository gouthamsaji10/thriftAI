"""The models the router can choose from, and the built-in task types.

The company can change which model each task type uses (and add new task types) at
runtime; what's here is only the starting point that gets seeded into the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
OPUS = "claude-opus-5-5"

# Cheapest first. Escalation moves one step to the right.
TIERS: tuple[str, ...] = (HAIKU, SONNET, OPUS)

DIFFICULTY_TO_MODEL = {"easy": HAIKU, "medium": SONNET, "hard": OPUS}

# Used when the router can't tell what a task is.
DEFAULT_MODEL = SONNET
UNKNOWN_TASK = "unknown"


def tier_of(model: str | None) -> int | None:
    """Position of a routable model in TIERS, or None for any other model."""
    return TIERS.index(model) if model in TIERS else None


def next_tier(model: str) -> str | None:
    tier = tier_of(model)
    if tier is None or tier + 1 >= len(TIERS):
        return None
    return TIERS[tier + 1]


@dataclass(frozen=True)
class Signal:
    """A pattern that suggests a task type, and how strongly."""

    pattern: re.Pattern[str]
    weight: float


def _s(regex: str, weight: float) -> Signal:
    return Signal(re.compile(regex, re.IGNORECASE), weight)


@dataclass(frozen=True)
class BuiltinTaskType:
    slug: str
    name: str
    description: str
    model: str
    signals: tuple[Signal, ...] = field(default_factory=tuple)
    # Words that, found in an app's feature tag, point to this task type.
    tag_aliases: tuple[str, ...] = field(default_factory=tuple)


BUILTIN_TASK_TYPES: tuple[BuiltinTaskType, ...] = (
    BuiltinTaskType(
        "coding", "Coding",
        "Writing, fixing, reviewing or explaining code, scripts, SQL or regular expressions.",
        OPUS,
        (
            _s(r"```", 2.0),
            _s(r"\b(def|class|function|return|import|const|let|var|public|async|await)\b", 0.6),
            _s(r"\b(code|coding|script|bug|debug|refactor|compile|unit tests?|stack ?trace|traceback|exception|syntax error|null pointer)\b", 1.5),
            _s(r"\b(python|javascript|typescript|java|golang|rust|c\+\+|c#|sql|bash|regex|react|django|fastapi|node\.?js|kotlin|swift|html|css)\b", 1.5),
            _s(r"\b(implement|write a (function|method|program|class|query|script)|fix (this|the|my) (code|bug|error)|code review|pull request)\b", 2.0),
            _s(r"[{};]\s*\n", 0.5),
            _s(r"\b(api endpoint|endpoint|algorithm|data structure|time complexity)\b", 1.0),
        ),
        ("code", "coding", "dev", "program", "script", "sql", "refactor", "debug", "engineering"),
    ),
    BuiltinTaskType(
        "reasoning", "Multi-step reasoning and maths",
        "Problems that need careful step-by-step thinking: maths, logic puzzles, proofs, planning.",
        OPUS,
        (
            _s(r"\b(step[- ]by[- ]step|prove|proof|theorem|derive|logic puzzle|riddle|deduce|work out)\b", 2.0),
            _s(r"\b(solve|calculate|compute|probability|equation|integral|derivative|optimi[sz]e|how many ways)\b", 1.5),
            _s(r"\d+\s*[\+\-\*/\^=]\s*\d+", 1.0),
            _s(r"\b(math|maths|mathematics|algebra|geometry|statistics|combinatorics)\b", 1.5),
        ),
        ("reason", "math", "logic", "solver", "planning", "puzzle"),
    ),
    BuiltinTaskType(
        "analysis", "Complex analysis",
        "Weighing evidence, comparing options, strategy, root-cause analysis, in-depth reports.",
        OPUS,
        (
            _s(r"\b(analy[sz]e|analysis|evaluate|assess|critique|investigate)\b", 1.8),
            _s(r"\b(compare|comparison|pros and cons|trade-?offs?|implications|root cause|strategy|strategic|recommendation|swot)\b", 1.5),
            _s(r"\b(in[- ]depth|deep dive|thorough|comprehensive|detailed report)\b", 1.0),
        ),
        ("analy", "insight", "strategy", "report", "research-report"),
    ),
    BuiltinTaskType(
        "summarization", "Summarising documents",
        "Condensing documents, threads, transcripts or articles into a shorter form.",
        SONNET,
        (
            _s(r"\b(summari[sz]e|summarisation|summarization|tl;?dr|recap|condense|key points|main points|key takeaways|gist)\b", 3.0),
            # "summary" on its own is often just a noun ("this data summary"), so it counts less
            _s(r"\bsummary\b", 1.2),
            _s(r"\b(meeting notes|transcript|this (article|document|report|thread|email chain))\b", 0.8),
        ),
        ("summar", "digest", "recap", "tldr"),
    ),
    BuiltinTaskType(
        "writing", "Writing and editing",
        "Drafting or improving emails, posts, essays, letters, marketing copy or other prose.",
        SONNET,
        (
            _s(r"\b(write|draft|compose|rewrite|proofread|polish|edit|rephrase|paraphrase|improve the (wording|writing|tone))\b", 1.2),
            _s(r"\b(email|essay|blog( post)?|article|letter|cover letter|newsletter|press release|linkedin post|tweet|caption|copy|slogan|story|poem|speech|bio)\b", 1.5),
            _s(r"\b(tone|grammar|spelling|more (formal|casual|concise|professional))\b", 1.2),
        ),
        ("writ", "draft", "copy", "email", "content", "edit", "marketing", "blog"),
    ),
    BuiltinTaskType(
        "chat", "General chat",
        "Open-ended conversation, assistants, support chats and small talk.",
        SONNET,
        (
            _s(r"^\s*(hi|hello|hey|thanks|thank you|good (morning|afternoon|evening))\b", 2.0),
            _s(r"\b(how are you|can you help|chat|talk about|tell me about yourself)\b", 1.2),
        ),
        ("chat", "assistant", "support", "conversation", "bot", "helpdesk"),
    ),
    BuiltinTaskType(
        "web-research", "Web research and tool use",
        "Searching the web, browsing pages, or calling tools to look something up.",
        HAIKU,
        (
            _s(r"\b(search (the )?(web|internet|online)|look (it |this )?up|google|browse|latest news|find (me )?(online|sources|articles|links))\b", 2.5),
            _s(r"https?://\S+", 0.8),
            _s(r"\b(current|today'?s|this week'?s|recent|up[- ]to[- ]date) (news|price|prices|weather|events|results)\b", 1.5),
        ),
        ("search", "web", "browse", "lookup", "research", "crawl"),
    ),
    BuiltinTaskType(
        "extraction", "Data extraction",
        "Pulling structured fields out of text: invoices, forms, resumes, entities, into JSON or tables.",
        HAIKU,
        (
            _s(r"\b(extract|pull out|parse|scrape|capture the fields|fill (in )?the fields)\b", 2.5),
            _s(r"\b(into|as|to) (json|csv|a table|yaml|structured data)\b", 1.5),
            _s(r"\b(invoice|receipt|resume|cv|form|names?, emails?|phone numbers?|addresses|entities|dates and amounts)\b", 1.0),
        ),
        ("extract", "parse", "ocr", "ingest", "scrape"),
    ),
    BuiltinTaskType(
        "classification", "Classification",
        "Sorting items into labels or categories: sentiment, spam, intent, topic, priority.",
        HAIKU,
        (
            _s(r"\b(classify|classification|categori[sz]e|label|tag (this|these|each)|which category|is this (spam|positive|negative)|sentiment|intent|triage|prioriti[sz]e)\b", 2.5),
            _s(r"\b(positive|negative|neutral)\b.*\b(positive|negative|neutral)\b", 1.0),
            _s(r"\b(one of|choose from|reply with (only )?(one|a single) (word|label))\b", 1.0),
        ),
        ("classif", "categor", "label", "sentiment", "triage", "intent", "moderation", "spam"),
    ),
    BuiltinTaskType(
        "translation", "Translation",
        "Translating text between languages.",
        HAIKU,
        (
            _s(r"\b(translate|translation|translating)\b", 3.0),
            _s(r"\b(mean|means|say|said|write|written) in (english|french|spanish|german|italian|portuguese|chinese|mandarin|japanese|korean|hindi|arabic|russian|dutch|malayalam|tamil)\b", 2.5),
            _s(r"\b(in|into|to) (english|french|spanish|german|italian|portuguese|chinese|mandarin|japanese|korean|hindi|arabic|russian|dutch|malayalam|tamil|vietnamese|indonesian)\b", 1.2),
        ),
        ("translat", "locali", "i18n", "l10n"),
    ),
    BuiltinTaskType(
        "short-qa", "Short questions and answers",
        "Quick factual questions, definitions and one-line answers.",
        HAIKU,
        (
            _s(r"^\s*(what|who|when|where|which|define|what's|whats|how much|how old|is it|does|do|can)\b[^\n]{0,160}\?\s*$", 2.0),
            _s(r"\b(define|definition of|meaning of|stand for)\b", 1.5),
        ),
        ("faq", "qa", "q-and-a", "answer", "lookup-fact", "quick"),
    ),
)

BUILTIN_BY_SLUG = {t.slug: t for t in BUILTIN_TASK_TYPES}
