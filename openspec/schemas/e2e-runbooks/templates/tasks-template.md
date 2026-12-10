# {capability}: run tasks template

Spec: [../{N}-{capability}-test.md](../{N}-{capability}-test.md)

Copy this file to `e2e/testing/runs/<UTC-timestamp>_{N}-{capability}-tasks.md`
before starting a run. Tick boxes as you go. Add anything you did beyond the
spec under "Additional tasks I did".

## Tasks

### Prerequisites

<!-- Mirror the Prerequisites section of the spec, one checkbox per check. -->

- [ ]
- [ ]

### Reset state

<!-- Mirror the Reset state section, one checkbox per command. Skip if the
spec says "None". -->

- [ ]

### Run

<!-- Mirror the Run section, one checkbox per numbered step. -->

- [ ]

### Expected

<!-- Mirror the Expected section, one checkbox per assertion. -->

- [ ]
- [ ]

### Verdict

- [ ] Verdict: PASS / FAIL (delete the wrong one)

## Result summary

<!-- One-paragraph narrative of what happened during this run. Anchor to the
Expected assertions. Write your summary above this line, then fill the
fields below. -->

Input tokens:

Output tokens:

Start (UTC):

End (UTC):

Duration:

---

## Additional tasks I did

<!-- Optional. List anything outside the spec, e.g. diagnostic curls, manual
log inspection, retries with different inputs. Leave empty if nothing
extra. -->
