<!-- Cover letter template, distilled from the Cover Letter Guide's anatomy notes
     and its three worked samples (internship, full-time, emailed).
     Served as cv://template/cover_letter. -->

# Cover Letter Template

Two formats. `block` is the default and is what gets attached as a .docx.
`email` is used when the letter is pasted into the body of an email — it drops
the sender block, the date, and the recipient block, and nothing else changes.

## Block format — what the renderer produces

```
San Francisco, CA
(415) 555-0142 | alex.chen@email.com

July 28, 2026

Ms. Dana Reyes
Director of Machine Learning
Anthropic
San Francisco, CA

Dear Ms. Reyes,

¶1  OPENING — the position, and how you heard about it. Then why this role,
    this company, this industry. Concrete and researched, never generic
    enthusiasm.

¶2  BODY — the substance. Two or three specific items from the résumé, expanded
    with detail the résumé had no room for. One concrete outcome.

¶3  OPTIONAL SECOND BODY — a distinct theme: a different accomplishment, work
    ethic, or an honest reconciliation of a gap.

¶4  CLOSING — a specific follow-up, interest and qualifications restated in new
    words, contact details.

Sincerely,

Alex Chen
```

## The JSON that produces it

```json
{
  "format": "block",
  "sender_lines": ["San Francisco, CA", "(415) 555-0142 | alex.chen@email.com"],
  "date": "July 28, 2026",
  "recipient_lines": [
    "Ms. Dana Reyes",
    "Director of Machine Learning",
    "Anthropic",
    "San Francisco, CA"
  ],
  "salutation": "Dear Ms. Reyes,",
  "paragraphs": ["...", "...", "..."],
  "closing": "Sincerely,",
  "signature": "Alex Chen"
}
```

For `"format": "email"`, omit `sender_lines`, `date`, and `recipient_lines`.

## Paragraph craft

**¶1 must state how you heard about the position.** Name the job board, the
referring person's full name and title, or the source. This is required, not
optional — the guide treats a letter that omits it as incomplete.

**¶2 is the letter.** Pick the single strongest piece of evidence and tell it
briefly with a concrete outcome. Do not summarise the résumé; expand one part
of it with something the résumé had no room to say.

**¶3 handles gaps honestly when one exists.** The sample phrasing:
"Where I do not possess direct hands-on experience in journalism and news media,
I reconcile my interpersonal, organizational, and team-oriented skills and a
strong willingness to learn and perform."

**¶4 asks for something specific** and gives contact details.

## Hard rules

- 3–4 paragraphs, 250–400 words, one page maximum.
- Signed with the same name used on the résumé.
- Tailored to this posting and this company. A generic letter will not do.
- Research the employer, analyse the job description for duties and
  qualifications, then match your background to them.

## Salutation fallbacks

Find the real name first. Failing that, in order of preference:
`Dear {Role} Hiring Manager,` · `Dear Hiring Manager,` ·
`Dear Human Resources Representative,` · `Dear Search Committee,`

## Never

- Focus on what you get out of it — emphasise what you bring them.
- Draw attention to weaknesses.
- Rehash the résumé instead of elaborating on it.
- Use unsupported general claims: "good communication skills", "great leader",
  "team player", "best candidate for the job". These are rejected automatically
  by the validator; back every claim with a specific example.
- Leave a single typo. The guide is blunt that nothing says "I am not detail
  oriented" like a spelling mistake.
