<!-- Academic CV template, from the CV Guide's two sample skeletons.
     Served as cv://template/cv. -->

# Academic CV Template

A CV is **not** a résumé. In the United States they are different documents:

| | CV | Résumé |
|---|---|---|
| Purpose | academia, research, academic fellowships and grants, graduate school | industry roles |
| Audience | academics | recruiters and hiring managers |
| Focus | publications, presentations, research, teaching, academic awards, memberships | transferable skills and accomplishments targeted at one posting |
| Length | flexible; comprehensive | 1 page, 2 maximum; tailored and concise |
| Publications | always include | only if relevant to the role |
| Honours | include all academic honours | be selective |

Outside the US the two terms mean the same thing.

## Layout

Same typography as the résumé — the renderer handles it. Sections differ, and
there is no one-page constraint.

```
                    FIRSTNAME M. LASTNAME, Ph.D.
              email | phone | linkedin.com/in/name

EDUCATION
University Name, School Name                  <TAB→>   City, State
Doctor of Philosophy in Field                 <TAB→>   May 2025
Dissertation: Title
GPA:
Selected Coursework: only what is relevant to career interests

[repeat per degree — master's, then bachelor's]

ADDITIONAL TRAINING
Workshop Name, Location                       <TAB→>   dates

RESEARCH EXPERIENCE
Organization                                  <TAB→>   City, State
Project or Research Position Title            <TAB→>   Month/Year – Month/Year
 • Accomplishment / contribution / result

PROFESSIONAL EXPERIENCE
Organization                                  <TAB→>   City, State
Title                                         <TAB→>   Month/Year – Month/Year
 • Accomplishment / contribution / result

TEACHING EXPERIENCE
Organization                                  <TAB→>   City, State
Position Title                                <TAB→>   Month/Year – Month/Year
 • Accomplishment / contribution / result

PUBLICATIONS
Author(s). "Title of Article." Title of Journal Volume.Issue (Year): pages.
Medium of publication. [note "submitted" or "under review" if not yet published]

CONFERENCES
Last Name, First Name. "Title of Presentation." Name of the meeting and
organization, Location (City, State or City, Country), Day Month Year.
Descriptor (Panel, Roundtable, Poster Presentation).

PROFESSIONAL MEMBERSHIPS
Association Name                              <TAB→>   Month/Year – Month/Year

AWARDS & HONORS
Name of Award, Granting Organization          <TAB→>   Date Received

LEADERSHIP & SERVICE
Position, Organization, City, State           <TAB→>   Month/Year – Month/Year

SKILLS
**Category:** only skills you are proficient in
**Languages:** language (proficiency level)
```

## Section kind mapping

| CV section | `kind` |
|---|---|
| EDUCATION | `education` |
| RESEARCH / PROFESSIONAL / TEACHING EXPERIENCE | `experience` |
| PUBLICATIONS, CONFERENCES | `oneline` (one entry per citation, `right` empty) |
| PROFESSIONAL MEMBERSHIPS, AWARDS & HONORS, LEADERSHIP & SERVICE | `oneline` |
| ADDITIONAL TRAINING | `oneline` |
| SKILLS | `labeled` |

## Ordering

Order sections by what the target values. A teaching position puts
`TEACHING EXPERIENCE` immediately after education; a research position leads
with `RESEARCH EXPERIENCE`. Publications move up for research-heavy roles.

The guide's own advice: consult faculty within the discipline, and review the
CVs of faculty at several institutions in that field — they are usually
published on departmental webpages.

## Citation formatting

Publications and conferences are entered as complete, pre-formatted citation
strings in the `org` field of a `oneline` entry. Keep one citation style across
the entire document. Mark anything not yet published as "submitted" or
"under review" — never imply a paper is out when it is not.
