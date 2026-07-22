#!/usr/bin/env python3
"""Generate the ApplyAgent assignment report as a styled DOCX.

Design system: documents skill `standard_business_brief` preset with the
`memo_masthead` opening pattern. The script encodes the preset's geometry,
typography, list spacing, and fixed-DXA table dimensions explicitly.
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "ApplyAgent - Multi-Agent MCP Client Workspace.docx"

BLUE = "2E74B5"
DARK_BLUE = "1F4D78"
INK = "0B2545"
MUTED = "5B6573"
LIGHT = "F2F4F7"
PALE_BLUE = "E8EEF5"
WHITE = "FFFFFF"
GREEN = "DCEFE2"
GOLD = "FFF2CC"
RED = "FCE4E4"
TABLE_WIDTH = 9360
TABLE_INDENT = 120


def set_font(run, size=11, bold=None, italic=None, color="000000", name="Calibri"):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), name)
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor.from_string(color)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    return run


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for name, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{name}"))
        if node is None:
            node = OxmlElement(f"w:{name}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color="B7C1CC", size="6"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = borders.find(qn(f"w:{edge}"))
        if tag is None:
            tag = OxmlElement(f"w:{edge}")
            borders.append(tag)
        tag.set(qn("w:val"), "single")
        tag.set(qn("w:sz"), size)
        tag.set(qn("w:space"), "0")
        tag.set(qn("w:color"), color)


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    tr_pr.append(repeat)


def set_keep_with_next(paragraph, value=True):
    paragraph.paragraph_format.keep_with_next = value


def configure_styles(doc):
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Calibri"
    normal._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    normal.font.size = Pt(11)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10

    specs = {
        "Heading 1": (16, BLUE, 16, 8),
        "Heading 2": (13, BLUE, 12, 6),
        "Heading 3": (12, DARK_BLUE, 8, 4),
    }
    for name, (size, color, before, after) in specs.items():
        style = styles[name]
        style.font.name = "Calibri"
        style._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
        style._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    for name in ("List Bullet", "List Number"):
        style = styles[name]
        style.font.name = "Calibri"
        style.font.size = Pt(11)
        style.paragraph_format.left_indent = Inches(0.5)
        style.paragraph_format.first_line_indent = Inches(-0.25)
        style.paragraph_format.space_after = Pt(8)
        style.paragraph_format.line_spacing = 1.167

    caption = styles["Caption"]
    caption.font.name = "Calibri"
    caption.font.size = Pt(9)
    caption.font.italic = True
    caption.font.color.rgb = RGBColor.from_string(MUTED)
    caption.paragraph_format.space_before = Pt(4)
    caption.paragraph_format.space_after = Pt(4)


def add_page_field(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = paragraph.add_run("Page ")
    set_font(r, size=9, color=MUTED)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    paragraph._p.append(fld)


def configure_section(section):
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1.0)
    section.right_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)
    section.left_margin = Inches(1.0)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    header = section.header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    hp.paragraph_format.space_after = Pt(0)
    set_font(hp.add_run("APPLYAGENT  |  MULTI-AGENT MCP WORKSPACE"), size=8.5,
             bold=True, color=MUTED)

    footer = section.footer
    fp = footer.paragraphs[0]
    add_page_field(fp)


def add_title_block(doc):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(4)
    set_font(p.add_run("APPLYAGENT"), size=24, bold=True, color=INK)

    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(16)
    set_font(p.add_run("Specialized Multi-Agent MCP Client Workspace"),
             size=15, bold=True, color=BLUE)

    rows = [
        ("Topic", "Privacy-first job-application orchestration"),
        ("Author / team", "Aaron Herbert — individual project"),
        ("Submission", "Multi-Agent MCP Client Workspace"),
        ("Implementation", "Custom Python MCP client extending Projects 1 and 2"),
        ("Date", "July 22, 2026"),
        ("Repository", "github.com/bon222/apply-agent"),
    ]
    for label, value in rows:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(2)
        set_font(p.add_run(f"{label}: "), size=10.5, bold=True, color=INK)
        set_font(p.add_run(value), size=10.5, color="222222")

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(14)
    p_pr = p._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "18")
    bottom.set(qn("w:color"), BLUE)
    borders.append(bottom)
    p_pr.append(borders)


def add_heading(doc, text, level=1):
    p = doc.add_paragraph(text, style=f"Heading {level}")
    set_keep_with_next(p)
    return p


def add_para(doc, text="", bold_prefix=None, italic=False, color="000000", after=None):
    p = doc.add_paragraph()
    if after is not None:
        p.paragraph_format.space_after = Pt(after)
    if bold_prefix and text.startswith(bold_prefix):
        set_font(p.add_run(bold_prefix), bold=True, color=color)
        set_font(p.add_run(text[len(bold_prefix):]), color=color, italic=italic)
    else:
        set_font(p.add_run(text), color=color, italic=italic)
    return p


def add_bullet(doc, text, level=0):
    p = doc.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
    p.paragraph_format.left_indent = Inches(0.5 + 0.25 * level)
    p.paragraph_format.first_line_indent = Inches(-0.25)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.line_spacing = 1.167
    set_font(p.add_run(text))
    return p


def start_numbered_list(doc):
    """Create a fresh numbering instance so each workflow restarts at 1."""
    numbering = doc.part.numbering_part.element
    style_num_id = doc.styles["List Number"]._element.pPr.numPr.numId.val
    base_num = numbering.find(f'./w:num[@w:numId="{style_num_id}"]', numbering.nsmap)
    abstract_id = base_num.find("w:abstractNumId", numbering.nsmap).get(qn("w:val"))
    existing = [int(n.get(qn("w:numId"))) for n in numbering.findall("w:num", numbering.nsmap)]
    new_id = max(existing, default=0) + 1
    num = OxmlElement("w:num")
    num.set(qn("w:numId"), str(new_id))
    abstract = OxmlElement("w:abstractNumId")
    abstract.set(qn("w:val"), str(abstract_id))
    num.append(abstract)
    override = OxmlElement("w:lvlOverride")
    override.set(qn("w:ilvl"), "0")
    start = OxmlElement("w:startOverride")
    start.set(qn("w:val"), "1")
    override.append(start)
    num.append(override)
    numbering.append(num)
    return new_id


def add_number(doc, text, num_id):
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.left_indent = Inches(0.5)
    p.paragraph_format.first_line_indent = Inches(-0.25)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.line_spacing = 1.167
    p_pr = p._p.get_or_add_pPr()
    num_pr = p_pr.get_or_add_numPr()
    num_pr.get_or_add_ilvl().val = 0
    num_pr.get_or_add_numId().val = num_id
    set_font(p.add_run(text))
    return p


def add_callout(doc, title, text, fill=PALE_BLUE):
    table = add_table(doc, ["", ""], [[title, text]], widths=[1.45, 5.05], header=False)
    for cell in table.rows[0].cells:
        set_cell_shading(cell, fill)
    p = table.cell(0, 0).paragraphs[0]
    for r in p.runs:
        set_font(r, bold=True, color=INK)
    return table


def set_table_geometry(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tbl_pr = table._tbl.tblPr
    layout = tbl_pr.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        tbl_pr.append(layout)
    layout.set(qn("w:type"), "fixed")
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(TABLE_WIDTH))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_ind = tbl_pr.find(qn("w:tblInd"))
    if tbl_ind is None:
        tbl_ind = OxmlElement("w:tblInd")
        tbl_pr.append(tbl_ind)
    tbl_ind.set(qn("w:w"), str(TABLE_INDENT))
    tbl_ind.set(qn("w:type"), "dxa")

    grid = table._tbl.tblGrid
    for child in list(grid):
        grid.remove(child)
    for width in widths:
        col = OxmlElement("w:gridCol")
        col.set(qn("w:w"), str(width))
        grid.append(col)
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width / 1440)
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.find(qn("w:tcW"))
            tc_w.set(qn("w:w"), str(width))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_table(doc, headers, rows, widths=None, header=True):
    if widths is None:
        widths = [TABLE_WIDTH // len(headers)] * len(headers)
        widths[-1] += TABLE_WIDTH - sum(widths)
    table = doc.add_table(rows=1 if header else 0, cols=len(headers))
    table.style = "Table Grid"
    if header:
        hdr = table.rows[0].cells
        for i, text in enumerate(headers):
            set_cell_shading(hdr[i], LIGHT)
            p = hdr[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            set_font(p.add_run(text), size=9.5, bold=True, color=INK)
        set_repeat_table_header(table.rows[0])
    for values in rows:
        cells = table.add_row().cells
        for i, value in enumerate(values):
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            set_font(p.add_run(str(value)), size=9.2, color="222222")
    set_table_geometry(table, widths)
    set_table_borders(table)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    return table


def add_code(doc, text):
    table = doc.add_table(rows=1, cols=1)
    cell = table.cell(0, 0)
    set_cell_shading(cell, "F7F8FA")
    set_cell_margins(cell, top=100, bottom=100, start=140, end=140)
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    set_font(p.add_run(text), size=8.5, color="333333", name="Courier New")
    set_table_geometry(table, [TABLE_WIDTH])
    set_table_borders(table, color="D4DAE1", size="4")
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    return table


def page_break(doc):
    p = doc.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def build_report():
    doc = Document()
    configure_styles(doc)
    for section in doc.sections:
        configure_section(section)
    props = doc.core_properties
    props.title = "ApplyAgent — Specialized Multi-Agent MCP Client Workspace"
    props.subject = "Multi-agent MCP client assignment"
    props.author = "Aaron Herbert"
    props.keywords = "MCP, multi-agent, Planner, Executor, Reviewer, ApplyAgent"

    add_title_block(doc)
    add_heading(doc, "Abstract", 1)
    add_para(doc,
        "ApplyAgent is a local-first workspace for screening job postings and producing "
        "grounded application drafts without auto-submitting or silently changing a "
        "candidate's application state. A deterministic Planner/Main Agent coordinates "
        "least-privilege Executor Agents over four MCP servers, routes every generated "
        "application through an independent Reviewer Agent, enforces fit and review "
        "quality gates, and requires human approval before writes. The deliverable "
        "includes a registry-driven custom client, model/user/project settings, role "
        "instructions and a reusable skill, MCP prompts and a resource, PII-redacted "
        "rotating logs, failure handling, 58 automated tests, and a repeatable exported "
        "proof session.")
    add_callout(doc, "Outcome", "Submission-ready custom-client workspace; all 58 automated tests pass and the live MCP evidence session reports PASS.", GREEN)

    add_heading(doc, "Deliverable map", 1)
    add_table(doc, ["Assignment requirement", "Implemented artifact"], [
        ("Workspace plan", "docs/ApplyAgent_Multi-Agent_MCP_Client_Workspace_Plan.md"),
        ("Agent configurations + permissions", "app/agents.py, instructions/*.md, this report §3"),
        ("Client source", "applyagent-client/app, web, config.py, mcp_servers.json"),
        ("Logging + sample", "app/logging_conf.py, docs/evidence/sample-audit.log"),
        ("Unit/integration tests", "tests/ — 58/58 passing"),
        ("Exported MCP session", "docs/evidence/exported-mcp-session.json"),
    ], widths=[2900, 6460])

    page_break(doc)
    add_heading(doc, "1. Client strategy and verified support", 1)
    add_para(doc,
        "The implementation remains a custom Python MCP client extended from Projects 1 "
        "and 2. Existing coding clients were evaluated because the assignment explicitly "
        "asks whether they support orchestration, logging, testing, and non-coding work.")
    add_table(doc, ["Surface", "Verified current support", "ApplyAgent conclusion"], [
        ("Codex", "Subagents; project custom agents; inherited MCP and skills; AGENTS.md; sandbox/approval settings; test and review workflows.", "Capable host, but ApplyAgent's deterministic non-coding state machine remains custom application logic."),
        ("Claude Code", "Custom subagents; scoped tools/MCP; skills; permission modes; hooks; per-agent transcripts.", "Hooks can add audit/policy, but exact job lifecycle and PII redaction would still be custom code."),
        ("OpenCode", "Primary/subagents; MCP tools; per-agent allow/ask/deny wildcard permissions.", "Strong configurable shell, but not a substitute for tested domain orchestration and tracker contracts."),
        ("ApplyAgent", "Planner plus five specialists; four registry servers; deterministic gates; shared CLI/web runtime; 58 tests.", "Chosen: assignment controls are executable and host-independent."),
    ], widths=[1200, 3900, 4260])
    add_para(doc, "Official source links (verified July 22, 2026):", bold_prefix="Official source links")
    for source in [
        "Codex manual — https://developers.openai.com/codex/codex-manual.md",
        "Claude Code subagents — https://code.claude.com/docs/en/sub-agents",
        "Claude Code hooks — https://code.claude.com/docs/en/hooks",
        "OpenCode agents — https://opencode.ai/docs/agents/",
        "OpenCode tools/permissions — https://opencode.ai/docs/tools/",
    ]:
        add_bullet(doc, source)
    add_callout(doc, "Why custom", "The reusable pieces in general clients are real, but the assignment is strongest when the approval boundary, reviewer loop, state lifecycle, and audit redaction are executable product guarantees rather than prompt conventions.")

    page_break(doc)
    add_heading(doc, "2. Architecture and server registry", 1)
    add_para(doc,
        "The client owns workflow and control. Servers expose capabilities through MCP; "
        "they do not coordinate the workflow and the profile server does not call an LLM.")
    add_table(doc, ["USER", "PLANNER / MAIN", "SPECIALISTS", "MCP"], [[
        "CLI or web request",
        "Orchestrator\n(no direct tools)",
        "Fit · Profile · Tracker · Email\nReviewer quality gate",
        "profile · jobs\ntracker · email",
    ]], widths=[1600, 2200, 3100, 2460])
    add_para(doc, "Figure 1. Smallest useful execution map: one controller influences five specialists and four MCP domains.", italic=True, color=MUTED)
    add_table(doc, ["Server", "Transport", "Owned capability", "Trust boundary"], [
        ("profile", "HTTP :8001/mcp", "Structured profile, local KB, ATS scoring, prompts, cv://guidelines", "Project 1 extension; no general network"),
        ("jobs", "stdio", "fetch_job_posting", "Only general-network server; output untrusted"),
        ("tracker", "stdio", "Entries, transitions, history, versions, stale flags", "Server-enforced state contract"),
        ("email", "stdio", "Inbox envelopes, auth verdicts, bodies", "Bodies untrusted; classifier has no tools"),
    ], widths=[1100, 1350, 3900, 3010])
    add_heading(doc, "Registry and connection behavior", 2)
    add_bullet(doc, "All URLs, commands, arguments, enabled flags, and optional stdio environment overlays live in mcp_servers.json.")
    add_bullet(doc, "Startup initializes every enabled server and proves liveness with a fresh list_tools round trip.")
    add_bullet(doc, "Discovered tools become <server>_<tool>; the router maps them back only at execution time.")
    add_bullet(doc, "A bare python stdio command resolves to the active client interpreter, preventing environment drift.")
    add_code(doc, '"tracker": {"transport": "stdio", "command": "python",\n  "args": ["servers/tracker_stub.py"], "enabled": true}')

    page_break(doc)
    add_heading(doc, "3. Agent coordination and tool permissions", 1)
    add_para(doc,
        "The deterministic Orchestrator is the Planner/Main Agent and owns no MCP tools. "
        "It decomposes, delegates, applies gates, and assembles the final response. "
        "Executor and Reviewer roles are constructed from AGENT_SPECS; Agent._execute "
        "enforces permissions before approval and before transport.")
    add_table(doc, ["Role", "Type", "Allowed tools", "Enforced boundary"], [
        ("Orchestrator", "Planner", "None directly", "Cannot bypass specialists"),
        ("fit", "Executor", "jobs_fetch_job_posting; profile_score_job_fit; profile_query_profile", "No writes; posting is data"),
        ("profile", "Executor", "profile_get_profile; profile_update_profile", "No job/tracker access"),
        ("tracker", "Executor", "tracker_*", "Records decisions; cannot invent them"),
        ("email", "Executor", "email_list_messages; email_get_message; email_mark_read", "Cannot touch tracker"),
        ("reviewer", "Reviewer", "profile_query_profile", "Cannot write, approve, or submit"),
    ], widths=[1450, 1200, 3850, 2860])
    add_heading(doc, "Coordination contract", 2)
    coordination_num = start_numbered_list(doc)
    add_number(doc, "Planner validates/canonicalizes the request and selects the workflow.", coordination_num)
    add_number(doc, "Executor calls only its visible namespaced MCP tools through the shared manager.", coordination_num)
    add_number(doc, "Reviewer audits grounding, formatting, relevance, and injection hygiene independently.", coordination_num)
    add_number(doc, "Planner may request one bounded repair by default, then re-runs review.", coordination_num)
    add_number(doc, "ApprovalGate decides whether a proposed write may reach its server.", coordination_num)
    add_number(doc, "Planner returns the canonical entry/status; employer submission remains manual.", coordination_num)
    add_callout(doc, "Technical guard", "The tool allow-list is checked twice in effect: an agent's model sees only permitted schemas, and every call passes a deterministic fnmatch check. A forbidden call returns an error before MCP transport.", PALE_BLUE)

    page_break(doc)
    add_heading(doc, "4. User, project, and model configuration", 1)
    add_table(doc, ["Layer", "Location", "Examples"], [
        ("User/runtime", "applyagent-client/.env (uncommitted)", "LLM URL/key/model, thresholds, concurrency, log path, remote-PII acknowledgement"),
        ("Documented defaults", ".env.example", "Safe starter values; no secret"),
        ("Project", "config.py", "Validation, approval prefixes, bounded review settings"),
        ("Servers", "mcp_servers.json", "Enabled HTTP/stdio servers and launch configuration"),
        ("Roles", "instructions/*.md + app/agents.py", "Behavior contracts and tool allow-lists"),
        ("Workflow", "skills/apply-to-job.md", "Reusable Planner→Executor→Reviewer sequence"),
    ], widths=[1600, 3100, 4660])
    add_heading(doc, "Model settings and privacy", 2)
    add_para(doc,
        "Any OpenAI-compatible LLM endpoint may be used. The configuration validates "
        "FIT_THRESHOLD, BULK_CONCURRENCY, MAX_REVIEW_PASSES (1–3), "
        "REVIEW_QUALITY_THRESHOLD (0–100), and REVIEW_CONFIDENCE_THRESHOLD (0–1). "
        "A remote LLM is refused unless REMOTE_LLM_PII_ACK=1 explicitly acknowledges "
        "that retrieved profile evidence, job text, and matched email content may leave "
        "the machine. Local endpoints require no acknowledgement.")
    add_heading(doc, "Prompts, resources, and skill", 2)
    add_bullet(doc, "draft_application and review_application are MCP prompts: reusable instruction strings executed by the client's configured LLM.")
    add_bullet(doc, "cv://guidelines is an MCP resource used by both generation and review.")
    add_bullet(doc, "skills/apply-to-job.md documents inputs, roles, tools, bounded repair, output, and no-submit policy.")
    add_bullet(doc, "Five instruction files isolate domain behavior; main_agent.md documents the Planner contract.")

    page_break(doc)
    add_heading(doc, "5. Repeatable end-to-end workflow", 1)
    steps = [
        "User enters /apply <URL> (or the equivalent web action).",
        "Planner canonicalizes the posting URL and checks for an existing tracker entry.",
        "Fit Executor fetches untrusted posting text through jobs_fetch_job_posting.",
        "Fit Executor asks Project 1's profile_score_job_fit for deterministic ATS scoring.",
        "Planner applies FIT_THRESHOLD; failed/unreachable jobs are still approved and recorded as flagged.",
        "Profile/Fit Executors retrieve the contact block and only the evidence needed for this posting.",
        "Client reads cv://guidelines and draft_application; a no-tools generator produces résumé + cover letter.",
        "Reviewer runs the review prompt, may re-query evidence, and emits verdict, quality, confidence, and feedback.",
        "A weak result returns to the generator for a bounded repair and re-review; missing metrics fail closed.",
        "Planner applies quality/confidence/state gates, then ApprovalGate requests human y/N before tracker write.",
        "Tracker Executor persists the canonical record; final response describes status and manual submission.",
    ]
    workflow_num = start_numbered_list(doc)
    for step in steps:
        add_number(doc, step, workflow_num)
    add_table(doc, ["Required flow", "Concrete ApplyAgent mapping"], [[
        "Planner → Executor → MCP Server → Reviewer → Final Response",
        "Orchestrator → fit/profile → jobs/profile MCP → reviewer → gate + tracker → CLI/web response",
    ]], widths=[3900, 5460])
    add_heading(doc, "Additional repeatable workflows", 2)
    add_bullet(doc, "Bulk screening: one fresh fit sub-agent per posting, bounded concurrency, one batch approval, no drafting.")
    add_bullet(doc, "Stale refresh: profile version changes flag drafted records; refresh re-scores/retrieves and archives the prior draft version.")
    add_bullet(doc, "Email sync: authenticated sender + unique application match + no-tools classifier; deterministic code performs valid tracker transitions.")

    page_break(doc)
    add_heading(doc, "6. Approval, safety, and error handling", 1)
    add_table(doc, ["Tool-name class", "Policy"], [
        ("fetch_, score_, query_, get_, list_, read_", "Known read — auto-allowed"),
        ("create_, update_, delete_, mark_", "Known write — human y/N required"),
        ("Any other prefix", "Denied by default, including test auto-approval mode"),
    ], widths=[4300, 5060])
    add_heading(doc, "Safety controls", 2)
    for item in [
        "URL validation, DNS/IP checks, redirect revalidation, response-size limits, and a test-only private-URL switch protect the jobs fetch boundary.",
        "Canonical posting URLs prevent duplicate application records while preserving meaningful query identifiers.",
        "Fetched jobs, drafts, and email bodies are quoted untrusted data and cannot override system instructions.",
        "Tracker status transitions, required-document rules, review-blocked readiness, and bounded histories are server-enforced.",
        "Email-driven updates require DKIM + DMARC, label-safe domain matching, and exactly one candidate application.",
        "Web output is sanitized; dynamic print titles are escaped; same-origin browser writes are enforced.",
    ]:
        add_bullet(doc, item)
    add_heading(doc, "Error behavior", 2)
    add_para(doc,
        "The CLI fails startup with actionable LLM/MCP diagnostics. The web shell remains "
        "available but disables work and shows a redacted setup diagnosis. Unknown tools, "
        "unknown permission verbs, missing review metrics, corrupt stores, invalid states, "
        "and MCP tool errors fail closed or surface explicitly. Background-run records are "
        "bounded so completed history cannot grow without limit.")

    page_break(doc)
    add_heading(doc, "7. Logging configuration and sample", 1)
    add_para(doc,
        "AuditLogger writes to both console and a RotatingFileHandler. The active file is "
        "capped at 2 MiB with three backups. Each allowed call records agent, namespaced "
        "tool, approval outcome/reason, redacted arguments, and redacted result. Scores "
        "remain visible for gate verification.")
    add_table(doc, ["Protected value", "Audit treatment"], [
        ("Profile + derived profile metadata", "<redacted>"),
        ("Job text, evidence, matches", "<redacted>"),
        ("Résumé, cover letter, draft, review notes", "<redacted>"),
        ("Email identity, auth, subject, body", "<redacted>"),
        ("Residual long strings / lists", "Truncated / bounded"),
        ("Agent, tool, approval reason, score", "Retained for auditability"),
    ], widths=[4000, 5360])
    add_para(doc, "Sanitized sample excerpt:", bold_prefix="Sanitized sample excerpt:")
    add_code(doc,
        "INFO TOOL_CALL agent=profile tool=profile_get_profile approved=True reason=auto-allowed read args={}\n"
        "INFO TOOL_RESULT agent=profile tool=profile_get_profile result={profile:<redacted>, meta:<redacted>, ...}\n"
        "INFO TOOL_CALL agent=tracker tool=tracker_create_entry approved=True reason=human approved ...\n"
        "WARNING [least-privilege] agent 'email' may not call 'tracker_list_entries'")
    add_para(doc, "Full sanitized sample: docs/evidence/sample-audit.log", italic=True, color=MUTED)

    page_break(doc)
    add_heading(doc, "8. Unit and integration tests", 1)
    add_callout(doc, "Verified baseline", "58/58 tests pass: 52 client/jobs/tracker/web + 2 real-transport MCP integration + 4 Project 1 profile scoring.", GREEN)
    add_table(doc, ["Suite", "Count", "What it proves"], [
        ("test_hardening.py", "52", "Approval/config privacy, review loop, URL safety, persistence contracts, deduplication, lifecycle, sanitization, email matching, web gates"),
        ("test_mcp_integration.py", "2", "Real tracker/email stdio processes, discovery, namespacing, least privilege, persistence, declined-write non-delivery"),
        ("test_profile_scoring.py", "4", "Corrupt profile handling, overlap/gap date logic, preferred-vs-required parsing"),
    ], widths=[2300, 800, 6260])
    add_code(doc,
        "applyagent-client/.venv/bin/python -m unittest discover -s tests -p 'test_hardening.py' -v\n"
        "applyagent-client/.venv/bin/python -m unittest discover -s tests -p 'test_mcp_integration.py' -v\n"
        "server-profile/.venv/bin/python -m unittest discover -s tests -p 'test_profile_scoring.py' -v")
    add_heading(doc, "Integration boundary", 2)
    add_para(doc,
        "The two MCP integration tests do not mock the transport. MCPManager launches the "
        "real repository stdio servers in isolated temporary databases, performs protocol "
        "discovery, builds the same agents used by both front ends, and routes calls through "
        "the actual approval and permission path. One test deliberately declines a write "
        "and confirms that the server store remains empty.")

    page_break(doc)
    add_heading(doc, "9. Exported session proof", 1)
    add_para(doc,
        "scripts/export_mcp_session.py produced a sanitized session against the live Project "
        "1 profile MCP server and the real repository stdio servers. Temporary stores make "
        "the run repeatable and prevent pollution of normal application state.")
    add_table(doc, ["Stage", "Observed proof"], [
        ("Planner", "profile, jobs, tracker, email connected; 17 namespaced tools discovered"),
        ("Profile Executor", "Structured Project 1 profile retrieved; content omitted"),
        ("Fit Executor", "ATS score 0.976 / Excellent match returned for the fixture"),
        ("Reviewer", "2 evidence matches; 14,137-character CV resource; 1,711-character review prompt"),
        ("Tracker Executor", "Human-approved isolated write persisted as app-0001"),
        ("Policy", "Forbidden email→tracker call denied before transport; allowed inbox read succeeded"),
    ], widths=[2300, 7060])
    add_code(doc,
        '{\n  "workflow": "Planner -> Executors -> MCP servers -> Reviewer -> approved tracker write",\n'
        '  "servers": ["profile", "jobs", "tracker", "email"],\n'
        '  "denial_contains_least_privilege": true,\n  "outcome": "PASS"\n}')
    add_para(doc, "Export: docs/evidence/exported-mcp-session.json", italic=True, color=MUTED)

    page_break(doc)
    add_heading(doc, "10. Submission package and limitations", 1)
    add_heading(doc, "Submission artifacts", 2)
    add_table(doc, ["Artifact", "Purpose"], [
        ("ApplyAgent - Multi-Agent MCP Client Workspace.docx", "Editable formatted report"),
        ("output/pdf/ApplyAgent - Multi-Agent MCP Client Workspace.pdf", "Submission-ready PDF"),
        ("docs/ApplyAgent_Multi-Agent_MCP_Client_Workspace_Plan.md", "Version-controlled plan source"),
        ("docs/evidence/exported-mcp-session.json", "Repeatable MCP proof session"),
        ("docs/evidence/sample-audit.log", "PII-redacted sample logging"),
        ("Repository source + tests", "Agent configs, permissions, client, servers, tests"),
    ], widths=[5350, 4010])
    add_heading(doc, "Known scope boundaries", 2)
    add_bullet(doc, "Tracker and email are swappable local MCP stubs; production OAuth/integrations are future work.")
    add_bullet(doc, "Profile persistence is single-user/local and the dashboard is not a production authenticated service.")
    add_bullet(doc, "Hosted model use requires disclosure acknowledgement; a fully local model is supported.")
    add_bullet(doc, "Application submission is intentionally excluded. Ready to submit is the terminal automation state.")
    add_callout(doc, "Assessment", "The required architecture, configuration, coordination, permissions, reusable instructions, logging, error handling, automated tests, and MCP proof are present. Remaining limits are declared scope choices rather than missing assignment elements.", GREEN)

    page_break(doc)
    add_heading(doc, "Appendix A. Source index", 1)
    add_table(doc, ["Concern", "Primary source"], [
        ("Planner workflow", "applyagent-client/app/orchestrator.py"),
        ("Agent construction/permissions", "applyagent-client/app/agents.py"),
        ("MCP transport/namespacing", "applyagent-client/app/mcp_manager.py"),
        ("Approval policy", "applyagent-client/app/approvals.py; config.py"),
        ("Audit log/redaction", "applyagent-client/app/logging_conf.py"),
        ("Role contracts", "applyagent-client/instructions/*.md"),
        ("Reusable workflow", "applyagent-client/skills/apply-to-job.md"),
        ("Registry", "applyagent-client/mcp_servers.json"),
        ("Tests", "tests/test_hardening.py; test_mcp_integration.py; test_profile_scoring.py"),
    ], widths=[3400, 5960])
    add_heading(doc, "Appendix B. Reproduction notes", 1)
    add_para(doc,
        "Start Ollama and the Project 1 profile MCP server, then run the evidence "
        "exporter from the repository root. The exporter launches the remaining stdio "
        "servers with isolated temporary stores and writes sanitized artifacts only.")
    add_code(doc,
        "cd server-profile && uv run python profile_server.py\n"
        "cd .. && applyagent-client/.venv/bin/python scripts/export_mcp_session.py")
    add_para(doc,
        "For grading, repository source is authoritative for executable behavior; this "
        "report and the Markdown plan explain the same design at submission level. "
        "Generated vector stores, runtime databases, secrets, the full operational log, "
        "and archived Project 1 files are intentionally excluded from version control.")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build_report()
