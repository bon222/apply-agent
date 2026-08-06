# ApplyAgent ATS Intelligence — design and rationale

## The distinction this design exists to enforce

**Job-page text**, **ATS keywords**, and **candidate skills** are three different things, and
conflating them corrupts every decision downstream.

The failure that motivated this design is instructive. An earlier keyword fallback treated any
bullet on a fetched web page as a possible technical requirement. One stored Apple posting
included the entire apple.com navigation before the role description, so `[AirPods](https:`,
`buy_mac)`, `iPhone`, and `goto` were reported as candidate strengths and gaps. That was not a
subtle ranking error — it was a broken data boundary, and it contaminated fit scoring, Career
Intelligence, and résumé keyword coverage simultaneously because all three read the same
unvalidated set.

The design therefore establishes **one shared, validated requirement set** for:

- job-fit scoring;
- Career Intelligence strengths and gaps;
- résumé keyword coverage and repair feedback;
- interview preparation;
- screening, apply, refresh, revision, and legacy backfill.

Only **typed, reusable candidate capabilities with posting attribution** enter that set. Company
products, navigation, legal copy, benefits, teams, markets, and contextual nouns cannot become
skills.

## What real ATS products actually do

“The ATS” is not one universal score. Production systems combine several distinct operations:

1. **Parse** a readable résumé into fields such as contact information, employment, education,
   languages, and skills.
2. **Filter** on explicit criteria or knockout questions such as work authorization, experience,
   certifications, or location.
3. **Search** candidate records using exact terms, Boolean queries, or semantic skill models.
4. **Rank or recommend** candidates when that employer and ATS configuration enables it.
5. **Support human review**; a third-party match percentage is a preparation heuristic, not the
   score every employer will see.

This model is supported by current vendor documentation:

- [Workday’s ATS overview](https://www.workday.com/en-us/topics/hr/applicant-tracking-system.html)
  describes résumé parsing into structured skills, education, and work history, recruiter filters,
  and optional match percentages.
- [Greenhouse full-text search](https://support.greenhouse.io/hc/en-us/articles/115004600186-Search-resumes-for-keywords)
  and [Talent Rediscovery](https://support.greenhouse.io/hc/en-us/articles/30184390692379-Talent-Rediscovery)
  show recruiter keyword search; required keywords are AND terms and exact matching can matter.
- [Lever résumé parsing](https://help.lever.co/hc/en-us/articles/20087345054749-Understanding-resume-parsing)
  separates document readability and field extraction from candidate ranking.
- [Workday Skill Extract](https://developer.workday.com/documentation/GUID-d934c61c-80ee-4513-9800-ae2f6d1d02d2/SkillExtractRESTAPIs)
  explicitly calls for ignoring boilerplate, contextual skill disambiguation, and source attribution.
  Those are the three central controls in this design.

## What was learned from Jobscan

Jobscan is a useful applicant-side simulation, not an employer’s actual configured ATS.
[Its scanner page](https://www.jobscan.co/resume-scanner) says the match rate visualizes alignment
and checks more than 30 factors; it also explicitly says the ATS itself does not necessarily assign
that Jobscan score.

The useful principles adopted here are:

- Compare one résumé to one job description.
- Prioritize hard skills, advanced education when required, job title, soft skills, then other
  keywords. [Jobscan’s support article lists this order](https://support.jobscan.co/hc/en-us/articles/42869628183699-What-exactly-is-being-checked-Can-you-rate-my-resume).
- Pull skills, tools, and credentials from requirements; pull action + deliverable language from
  responsibilities; increase priority for repeated or early terms. See Jobscan’s
  [three-pass keyword method](https://www.jobscan.co/blog/blog-job-description-keywords/).
- Mirror exact wording only when the candidate genuinely has the capability. Never keyword-stuff
  or fabricate support.
- Treat 75% as the general preparation target. Jobscan’s current
  [match-rate guidance](https://support.jobscan.co/hc/en-us/articles/41334833854099-What-match-rate-should-I-aim-for)
  recommends 75% or higher; ApplyAgent retains an 80% target for experienced candidates.

The public scanner was inspected, but running comparative scans requires creation of a Jobscan
account. No external account or identity was created. Instead, the same failure modes are covered
by deterministic local examples, including the exact stored Apple page that caused this bug.

## Root-cause analysis

| Layer | Previous behavior | Failure | v2 control |
|---|---|---|---|
| Acquisition | Jina could return the complete corporate page | Global product navigation preceded the role | Isolate the recognized job body before any downstream analysis |
| Metadata | Hosted JSON extraction could fail under quota | Empty metadata activated a broad fallback | Deterministic typed fallback over isolated content |
| Fallback | Every bullet or “requirement-looking” line could be a hard skill | Markdown fragments and whole sentences became skills | Closed capability vocabulary; URL/navigation rejection; atomic terms only |
| Grounding | Model confidence was trusted | A plausible label could be hallucinated | Every model item needs a source quote grounded in the isolated body |
| Semantics | Products and skills shared one `technical` bucket | `iPhone` looked like a technical skill | `skill_type`: hard skill, tool, methodology, domain knowledge, or soft skill |
| Scoring | Fit scorer reparsed the full job independently | Career and résumé logic could disagree | Scorer consumes the same vetted v2 requirements |
| Evidence | Similarity ≥0.35 counted as partial | Unrelated profile text “supported” arbitrary nouns | Named tools require exact evidence; otherwise partial ≥0.60 and strong ≥0.72 or exact evidence |
| Persistence | Schema v1 results stayed visible | Old contamination survived a code fix | Schema v1 is hidden and excluded from aggregation until explicit re-analysis |

## Acceptance policy: keyword is not the same as skill

| Posting phrase | Classification | Career strength/gap? | ATS use |
|---|---|---:|---|
| “3 years of iOS development using Swift” | hard skill + tool | Yes | High-priority exact terms |
| “Build delightful iPhone experiences” | product/domain context | No | Optional low-weight context, never a skill gap |
| “Administer Salesforce” | tool | Yes | High-priority exact term |
| “Products include AirPods and Apple Watch” | company products | No | Excluded |
| “Bachelor’s degree required” | education qualification | No | Separate education check |
| “5+ years of experience” | experience qualification | No | Separate experience check |
| “Cross-functional collaboration” | soft skill | Yes | Lower weight; evidence should be demonstrated |
| “Own quarterly reporting” | responsibility + deliverable | Extract reporting only if reusable capability is explicit | Bullet-tailoring signal |

## Shared pipeline

```text
public job URL
    ↓
protected fetch (untrusted raw page)
    ↓
job-body isolation ── removes navigation, footer, legal/EEO, related jobs
    ↓
typed extraction
    ├─ primary: no-tools LLM proposes 8–12 source-attributed capabilities
    └─ fallback: deterministic closed capability extraction
    ↓
deterministic validation
    ├─ exact/fuzzy source attribution
    ├─ closed enums and bounded values
    ├─ product/context exclusion
    └─ alias normalization and deduplication
    ↓
ONE vetted requirement set
    ├─ profile fit score
    ├─ bounded profile-evidence assessment
    ├─ Career Intelligence aggregation
    ├─ résumé ATS coverage
    └─ interview preparation
```

## Requirement schema

```json
{
  "canonical_skill": "Distributed systems",
  "canonical_key": "distributed systems",
  "raw_requirement": "1+ years proven experience implementing cloud-based distributed systems",
  "importance": "required",
  "category": "technical",
  "skill_type": "hard_skill",
  "source_section": "required",
  "frequency": 1,
  "extraction_confidence": 0.96
}
```

Important properties:

- `raw_requirement` is attribution, not a free-form model explanation.
- `frequency` is capped at five during extraction and its scoring contribution is capped at two;
  repeated boilerplate cannot dominate.
- required/preferred status is kept separate.
- aliases normalize presentation and aggregation, but résumé coverage stays literal enough to
  reflect exact recruiter searches.
- old schema-v1 observations are never silently upgraded because their source set may be corrupt.

## Scoring model

ApplyAgent reports two different measurements and does not pretend either predicts hiring:

### Candidate fit

The profile server retains the explainable category model:

- hard capabilities: 50%;
- experience: 20%;
- education: 15%;
- behavioral capabilities: 15%;
- preferred requirements count 40% of required requirements;
- a severe experience shortfall caps the result.

The important v2 change is the input: hard and soft terms are now the vetted shared set, while
experience and degree are parsed separately.

### Document alignment

The generated résumé and cover letter are checked for literal presence using:

- hard capabilities: 55%;
- job title: 15%;
- education: 10%;
- soft capabilities: 12%;
- other repeated posting language: 8%.

Required terms start above preferred terms. Repetition provides a small capped priority bonus.
The target is 75% for early-career candidates and 80% for experienced candidates. Missing terms
may be added only when profile evidence supports them; otherwise they stay in coverage notes.

## Regression corpus and acceptance criteria

| Case | Main risk | Required result |
|---|---|---|
| Stored Apple/Jina page | Products and link targets become skills | Java, distributed systems, API/database/cloud capabilities retained; AirPods/Mac/iPhone/iPad absent |
| Mobile role | Product vs platform ambiguity | iPhone is context; iOS development and Swift are capabilities |
| Data science role | Alternatives and methodologies | Python/R, SQL, experimentation, modeling normalized without whole-sentence labels |
| Security role | Domain knowledge vs random semantic matches | Threat modeling/security engineering retained; unsupported evidence stays not-evidenced |
| HR role | Non-software hard skills | Employment law and workplace investigations remain valid domain capabilities |
| Metadata outage | Hosted model unavailable | Deterministic extraction still returns bounded, source-backed capabilities |
| Legacy schema | Previously contaminated stored data | Hidden from UI and aggregation until explicit v2 re-analysis |

The automated Apple test asserts the boundary through the complete shared pipeline: the same
product-free requirement set is sent to fit scoring, profile assessment, and stored skill analysis.

## Walkthrough (scenario D5 in `docs/DEMO_SPECIFICATION.md`)

1. Open the saved Apple application and show that its schema-v1 analysis is hidden with a clear
   “re-analyze” action instead of displaying AirPods as a strength.
2. Show the original fetched page excerpt: apple.com shop links before the role.
3. Run the deterministic v2 extractor on that same text.
4. Show the output: `Java`, `distributed systems`, `API implementation`, databases, cloud/container
   tooling, communication, and collaboration; no Apple products or URL fragments.
5. Open Career Intelligence and show that only schema-v2 capabilities contribute to recurring
   strengths and gaps.
6. Open a generated document’s ATS detail: matched/missing hard capabilities are derived from the
   same source-backed set, with the 75%/80% target and no product noise.

## Implementation map

- `app/job_intelligence.py` — isolation, typed parsing, attribution checks, deterministic fallback.
- `app/orchestrator.py` — one shared requirement set across every workflow; schema-v1 re-extraction.
- `server-profile/profile_server.py` — structured fit input and conservative evidence thresholds.
- `app/documents/ats.py` — bounded literal document alignment score.
- `servers/tracker_stub.py` — validated schema v2, migration visibility, clean aggregation.
- `web/static/index.html` — hides retired results and explains skill type/source/frequency.
- `tests/fixtures/apple_jina_boilerplate.txt` — compact reproduction of the production failure.
- `tests/test_hardening.py` — extraction and complete-pipeline adversarial checks.

## Honest limits and next validation

- No applicant-side simulator can reproduce every employer’s ATS configuration, knockout questions,
  recruiter Boolean search, or human evaluation.
- The deterministic fallback intentionally prefers missing an obscure skill over inventing one.
  The primary typed extractor covers open-vocabulary capabilities; code still verifies attribution.
- Semantic profile evidence is a retrieval signal, not proof of proficiency. The UI says “evidence”
  and never claims the candidate definitely possesses or lacks a skill.
- A production corpus should add anonymized postings across job families and measure extraction
  precision/recall against human labels. The shipped fixtures target the highest-cost failure first:
  false capabilities contaminating every downstream decision.
