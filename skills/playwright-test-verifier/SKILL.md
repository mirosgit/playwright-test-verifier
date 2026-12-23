---
name: playwright-test-verifier
description: Tests for your tests. Checks whether Playwright + Python (pytest) UI E2E tests actually catch bugs, are stable and are independent. A script breaks the app inside the browser (a click does nothing, the API returns 500, a list comes back empty) and watches whether each test fails. Use it whenever someone asks to check if Playwright tests actually catch bugs, verify, validate, review or audit E2E tests, find false positive or false green tests, find flaky tests in pytest, find tests that depend on order or on each other, judge whether tests can be trusted, or check newly written tests. Triggers - check if my tests catch bugs, find false positive tests, flaky tests pytest, test quality, tests that always pass, mutation testing for e2e.
---

# Verifying UI E2E tests (Playwright + pytest)

A green run proves nothing: a test with no assertion is green too. A test can be trusted when it passes on a working
app and fails on a broken one. That is what `scripts/verify.py` checks. It needs no product source code: breakages
happen inside the browser, and the server and the project's files stay untouched.

Don't replace running the script with reading the code. Reading finds only obvious defects; the verdict comes from the run.

## 1. Preparation

1. Find the project's Python (`.venv/bin/python`, `poetry run python`, etc.) and the folder pytest is normally run
   from. Run every command below with that Python from that folder. `$SKILL` is the folder of this skill (the one
   containing this SKILL.md).
2. Read `conftest.py`, `pytest.ini`/`pyproject.toml`, the CI config and the variable names in `.env`. Find out:
   - **which environment the tests point at.** If it is production, or unclear, stop and ask;
   - **what the tests create or change** and whether they clean up. The check makes dozens of runs, so data piles up;
   - **where results go** (TestRail, BrowserStack, Allure, ReportPortal, Slack). Turn uploading off, or dozens of runs
     will land there;
   - **whether special arguments are needed** (`--base-url`, markers). Pass them via `--pytest-args`.
3. Never print passwords, tokens or personal data in the chat or the report.

## 2. Plan (opens no browser)

```
python $SKILL/scripts/verify.py tests/test_login.py --plan
```

Show the person in one message: the environment, how many tests and runs, what data will appear. If the tests change
data on a shared environment, wait for their go-ahead. Start with one file: one test costs about 15-20 of its own
durations.

## 3. Check

```
python $SKILL/scripts/verify.py tests/test_login.py --allow-host staging.example.com
```

- `--allow-host`: test hosts only, including the login page (SSO) if it lives on another domain. Navigation to any
  other host is blocked. Don't add a host just to make the error go away: first understand what that host is. The
  guard covers browser navigation only. It can't see requests made from fixtures via `requests`; check those in code.
- `--runs 5` repeats, `--max-mutants 12` breakages per test, `--all` every breakage, `--timeout 8000` timeout during
  breakages.
- `--jobs N` runs tests in parallel, only if they share no user and no data.
- Run long checks in the background and follow the output.

If something behaves oddly, check the tool itself in this environment: `python $SKILL/selftest/run_selftest.py`
(3-4 minutes, localhost only). All verdicts must match.

## 4. Reading the result

Read `test-verifier-report/report.md`, then **open the code of every test with a problem** and confirm the finding.
The script sees behavior but doesn't know intent.

| Verdict | Meaning | What to check yourself |
|---|---|---|
| FALSE GREEN | the main action or the save is broken, yet the test passed | Is it really the main action, not cleanup (close a dialog, log out)? Did the 500 come from the important request, not a background autosave? |
| WEAK | some steps affect nothing | Is the step needed? If a field is typed into, its value is worth checking |
| FLAKY | the result changes with no code change | The cause: a race, shared data, a date, an animation |
| DEPENDENT | fails alone or in another order | Whose data it expects |
| FAILING | always fails | A bug in the test, the product, the environment or the data. If evidence is thin, say so |
| UNVERIFIED | no breakage could be applied | For example everything is mocked, or the work goes through `page.evaluate` |
| RELIABLE | noticed every breakage applied | Does the test name match what it checks? |

The "FYI" section lists GET requests whose loss the test didn't notice. That's normal for background requests. If the
test is about exactly that data, treat it as weak.

Limits to mention when they matter: only the applied breakages are checked (the table shows how many didn't run);
actions inside fixtures are not broken; the script doesn't fake wrong data from a live server (wrong text, wrong
total), check that in code; requests through a service worker may not be intercepted.

## 5. Answer

In the user's language. First line: how many tests are reliable out of how many. Then a table "test - verdict - reason
- how to fix", false greens first. For each problem: file and line, which breakage went unnoticed, the minimal code
fix. Say separately if you think a verdict of the script is wrong, and why.

Don't change tests unless asked. If asked to fix:

- fix the cause. Weakening a check, adding `skip`, `sleep` or reruns hides the problem;
- check a result that couldn't be on the page before the action: a unique name, a new row, not a heading;
- after the fix, run `verify.py` on those tests again and show the verdicts before and after.

Suggest adding the `test-verifier-report/` folder to `.gitignore`.
