<!-- Canonical résumé template. Reverse-engineered from the raw OOXML of three
     reference .docx templates, so the layout below is what the renderer
     actually produces — not an approximation of it.

     Served as cv://template/resume. -->

# Résumé Template

## What the renderer produces

Fixed by the renderer, not by you: US Letter, 0.5" margins, 7.5" usable width,
Calibri, 16pt bold centered name, 12pt bold ALL-CAPS section headers each with a
full-width rule beneath, 11pt body, single spacing, one blank line between
blocks. `<TAB→>` marks the single right-aligned tab stop at 7.5" — it is what
makes every location and date column line up exactly.

```
                          ALEX CHEN                              [16pt bold, centered]
                     San Francisco, CA                           [11pt, centered]
              (415) 555-0142 | alex.chen@email.com               [11pt, centered]
                  linkedin.com/in/alexchen-ds                    [11pt, centered]

RELEVANT EXPERIENCE                                    [12pt bold caps + full-width rule]
Stripe                                        <TAB→>   San Francisco, CA      [bold]
Data Scientist                                <TAB→>   Aug 2024 – Present     [italic]
 • Present-tense verb + noun + tool + quantified result
 • Present-tense verb + noun + tool + quantified result
 • Present-tense verb + noun + tool + quantified result

Machine Learning Engineer                     <TAB→>   Jun 2023 – Aug 2024    [italic]
 • Past-tense verb — a second role at the SAME employer stacks under one org line

Figma                                         <TAB→>   San Francisco, CA      [bold]
Machine Learning Engineer Intern              <TAB→>   Jun 2023 – Sep 2023    [italic]
 • Past-tense verb + noun + tool + quantified result

SELECTED PROJECTS                                      [12pt bold caps + full-width rule]
Fraud Signal Explorer (Python, Neo4j, PyTorch) <TAB→>  2024                   [bold]
 • One strong sentence: what it does, the stack, the measurable result

EDUCATION                                              [12pt bold caps + full-width rule]
University of California, San Diego           <TAB→>   San Diego, CA          [bold]
Bachelor of Science in Computer Science       <TAB→>   Jun 2024
Overall GPA: 3.82 | *magna cum laude*
Relevant Coursework: Machine Learning, Deep Learning, Statistics
Study Abroad: Program Name, City, Country     <TAB→>   2022-2023

LEADERSHIP ACTIVITIES                                  [12pt bold caps + full-width rule]
*Treasurer*, **Data Science Club**, UCSD      <TAB→>   Fall 2022 – Jun 2024

SKILLS                                                 [12pt bold caps + full-width rule]
**Technical:** Python, SQL, PyTorch, LightGBM, Spark, Docker
**Software:** Microsoft Office: Word, PowerPoint, Excel, Access
**Languages:** Mandarin (Fluent), Spanish (Conversational)

INTERESTS                                              [12pt bold caps + full-width rule]
Bouldering, Sichuan cooking, technical writing
```

## The JSON that produces it

```json
{
  "document_type": "resume",
  "name": "Alex Chen",
  "contact_lines": [
    "San Francisco, CA",
    "(415) 555-0142 | alex.chen@email.com",
    "linkedin.com/in/alexchen-ds"
  ],
  "sections": [
    {
      "name": "RELEVANT EXPERIENCE",
      "kind": "experience",
      "entries": [
        {
          "org": "Stripe",
          "right": "San Francisco, CA",
          "descriptor": "",
          "roles": [
            {
              "title": "Data Scientist",
              "dates": "Aug 2024 – Present",
              "bullets": [
                {"text": "Design and deploy ...", "source_id": "exp.0.b1"}
              ]
            },
            {
              "title": "Machine Learning Engineer",
              "dates": "Jun 2023 – Aug 2024",
              "bullets": [
                {"text": "Built ...", "source_id": "exp.0.b4"}
              ]
            }
          ]
        }
      ]
    },
    {
      "name": "SELECTED PROJECTS",
      "kind": "projects",
      "entries": [
        {
          "org": "Fraud Signal Explorer (Python, Neo4j, PyTorch)",
          "right": "2024",
          "bullets": [{"text": "Built ...", "source_id": "prj.2.b0"}]
        }
      ]
    },
    {
      "name": "EDUCATION",
      "kind": "education",
      "entries": [
        {
          "org": "University of California, San Diego",
          "right": "San Diego, CA",
          "secondary": "Bachelor of Science in Computer Science",
          "secondary_right": "Jun 2024",
          "detail_lines": [
            "Overall GPA: 3.82 | *magna cum laude*",
            "Relevant Coursework: Machine Learning, Deep Learning, Statistics"
          ]
        }
      ]
    },
    {
      "name": "LEADERSHIP ACTIVITIES",
      "kind": "oneline",
      "entries": [
        {"org": "*Treasurer*, **Data Science Club**, UCSD", "right": "Fall 2022 – Jun 2024"}
      ]
    },
    {
      "name": "SKILLS",
      "kind": "labeled",
      "lines": [
        "**Technical:** Python, SQL, PyTorch, LightGBM, Spark, Docker",
        "**Languages:** Mandarin (Fluent), Spanish (Conversational)"
      ]
    }
  ],
  "coverage_notes": ["Posting requires Kubernetes; profile shows no direct evidence"]
}
```

## Section kinds

| kind | Use for | Fields that matter |
|---|---|---|
| `experience` | jobs, research, teaching | `org`, `right` (location), `descriptor`, `roles[]` each with `title`, `dates`, `bullets[]` |
| `education` | degrees | `org`, `right` (location), `secondary` (degree), `secondary_right` (date), `detail_lines[]` |
| `projects` | selected projects | `org` (name + tech in parentheses), `right` (dates), `bullets[]` |
| `oneline` | activities, awards, memberships | `org` (full left text, may use `**bold**` / `*italic*`), `right` (dates) |
| `labeled` | skills, languages | `lines[]` — each `"**Label:** value, value"` |
| `paragraph` | summary | `lines[]` |

## Rules that decide content

- Order sections so the strongest proof of fit sits closest to the top.
- Rename an experience section to the posting's function (`MARKETING EXPERIENCE`)
  when honest — it reads as tailored and raises the ATS title match.
- Split `RELEVANT EXPERIENCE` / `ADDITIONAL EXPERIENCE` when the newest role is
  not the most relevant one.
- 3–5 bullets on a relevant role, 1–2 under `ADDITIONAL EXPERIENCE`.
- Present tense for a current role, past tense for a finished one.
- No pronouns, no terminal periods, no banned openers.
- Every bullet carries the `source_id` of the profile bullet behind it.
- Every figure must already appear in that source bullet.
