"""Deterministic application-document generation.

The LLM produces content (`ApplicationSpec`); this package owns everything else —
layout, typography, rule enforcement, and ATS keyword scoring. Splitting those
responsibilities is what makes output consistent run to run: nothing upstream
can influence how the document looks, and nothing the model writes can bypass
the rule checks.
"""
from .assemble import assemble, compact_resume_to_fit, meets_bar, rule_feedback
from .ats import (
    extract_keywords,
    keyword_relevance,
    match_rate,
    score_application,
    supported_keyword_coverage,
    target_for,
)
from .docx_renderer import (
    build_cover_letter_document,
    build_resume_document,
    document_filename,
    render_cover_letter_docx,
    render_resume_docx,
)
from .schema import (
    ApplicationSpec,
    Bullet,
    CoverLetterSpec,
    Entry,
    ResumeSpec,
    Role,
    Section,
    extract_json,
    parse_application,
)
from .html_renderer import cover_letter_to_html, document_css, resume_to_html
from .profile_view import iter_profile_bullets, render_profile_evidence
from .style import PRESETS, StyleSpec, get_style
from .text_renderer import (
    cover_letter_to_markdown,
    cover_letter_to_text,
    estimate_lines,
    page_fit,
    resume_to_markdown,
    resume_to_text,
)
from .validators import Finding, errors, format_findings, validate

__all__ = [
    "ApplicationSpec", "Bullet", "CoverLetterSpec", "Entry", "ResumeSpec", "Role",
    "Section", "extract_json", "parse_application",
    "StyleSpec", "get_style", "PRESETS",
    "build_resume_document", "build_cover_letter_document", "document_filename",
    "render_resume_docx", "render_cover_letter_docx",
    "resume_to_markdown", "resume_to_text", "cover_letter_to_markdown",
    "cover_letter_to_text", "estimate_lines", "page_fit",
    "validate", "errors", "format_findings", "Finding",
    "extract_keywords", "match_rate", "score_application", "target_for",
    "assemble", "compact_resume_to_fit", "rule_feedback", "meets_bar",
    "supported_keyword_coverage", "keyword_relevance",
    "render_profile_evidence", "iter_profile_bullets",
    "resume_to_html", "cover_letter_to_html", "document_css",
]
