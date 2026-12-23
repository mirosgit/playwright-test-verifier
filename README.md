# playwright-test-verifier

**Check if your Playwright tests actually catch bugs.** A Claude Code skill for Playwright + pytest that breaks your app inside the browser and reports which E2E tests stay green anyway.

```bash
npx skills add mirosgit/playwright-test-verifier
```

![A test passes, the Save button breaks, the test still passes, and playwright-test-verifier reports FALSE GREEN](assets/demo.gif)

## What it does

A green test proves little: a test with no assertion is green too. This skill applies one breakage at a time and checks that the test fails. It needs no access to the product's source code and doesn't modify your files or your server code.

| What it breaks | The bug it imitates |
|---|---|
| A click, input or navigation does nothing | The button or field is broken |
| An API write returns 500 | The backend failed to save |
| An API read returns empty lists | The data didn't load |
| An assertion inside `try/except` fails | The error is silently swallowed |

Use it to:

- **find false positive tests**, the ones that pass while the feature is broken;
- **find flaky pytest tests** by repeating identical runs;
- **find order-dependent tests** by running them in reverse and one by one;
- **find assertions that never check anything**, such as `expect(locator)` with no matcher or `assert locator.is_visible` without `()`.

The idea is mutation testing for E2E tests, applied to the behavior in the browser instead of the source code.

## Install

With the [skills CLI](https://skills.sh):

```bash
npx skills add mirosgit/playwright-test-verifier
```

As a Claude Code plugin:

```
/plugin install playwright-test-verifier --marketplace mirosgit/playwright-test-verifier
```

On Claude Code older than 2.1.275, use two steps:

```
/plugin marketplace add mirosgit/playwright-test-verifier
/plugin install playwright-test-verifier@playwright-test-verifier
```

You also need a Python project with Playwright and pytest installed.

## Use

Ask Claude Code in plain words:

- `Check if the Playwright tests in tests/test_login.py actually catch bugs`
- `Find false positive tests in tests/checkout/`
- `Which of my pytest E2E tests are flaky?`

Claude finds your setup, shows a plan, runs the check, reads the code of every suspicious test and suggests a fix. It doesn't change your tests unless you ask.

## Verdicts

| Verdict | Meaning |
|---|---|
| RELIABLE | Noticed every breakage applied |
| WEAK | Some steps don't affect the result |
| FALSE GREEN | Passes while the main action is broken |
| FLAKY | The result changes between identical runs |
| DEPENDENT | Depends on other tests or their order |
| FAILING | Always fails |
| UNVERIFIED | No breakage could be applied |
| SKIPPED | Skipped |

## Before you run it

- **Use a test environment, never production.** Browser navigation to hosts outside `--allow-host` is blocked, but requests sent from fixtures (for example with `requests`) are not.
- Tests run dozens of times, so any data they create will pile up.
- Turn off reporters such as TestRail or BrowserStack first.

## Use without Claude

From your project root, with the Python that runs your tests. Clone this repository anywhere and set the path:

```bash
V=/path/to/playwright-test-verifier/skills/playwright-test-verifier
python $V/scripts/verify.py tests/test_login.py --plan                             # opens no browser
python $V/scripts/verify.py tests/test_login.py --allow-host staging.example.com   # full check
```

The result is in `test-verifier-report/report.md`, and in `report.json` for scripts.

To check the tool itself, run `python $V/selftest/run_selftest.py`. It runs 16 demo tests, good ones and deliberately broken ones, against a small local app and compares the verdicts with the expected ones. It takes a few minutes.

## Limits

- Python only: Playwright with pytest.
- Only the applied breakages are checked, 12 per test by default (`--all` removes the limit).
- Actions inside fixtures are not broken.
- Wrong values from a working server (a wrong total, a wrong name) are not simulated.
- Requests handled by a service worker may not be intercepted.

Tested on Linux with Python 3.13, Playwright 1.66 and pytest 9.2. On Python 3.14.4, Playwright itself crashed at the end of a plain pytest run in our test, so use 3.13 if you see a segmentation fault.

## Privacy

The scripts run on your machine and send nothing to the author. Values typed into fields are not recorded. The report can contain page text from failed assertions, so review it before sharing.

## License

[MIT](LICENSE)
