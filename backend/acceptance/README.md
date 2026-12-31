# Screening answer acceptance checks

Run from the backend directory with Playwright 1.48 or later and Chromium installed.
The offline CI suite runs on synthetic HTML only.

    python -m pytest tests/test_acceptance.py tests/test_autofill_safety.py tests/test_action_center.py
    python acceptance/run.py --live --screenshots

The second command explicitly opts into public GET requests. Review targets.json
first. Listings expire, and some entries point to a job page or derived application
route where a form might be unavailable. Replace stale targets with public HTTPS
listings on the supported platforms. Do not use authenticated or tokenized URLs.

Each target gets a fresh private browser context with no stored account. The
runner limits initial requests to same-host GET resources, blocks service workers
and WebSockets, then denies requests and sets the context offline before injecting
the shared extension or entering synthetic data. The runner never signs in,
solves challenges, uploads a file, or clicks Next or Submit. Submit attempts in
the test page are intercepted and treated as failures.

Only supported visible identity fields and native screening selects/radios are
exercised. The synthetic applicant chooses No on blank sponsorship, authorization
or relocation controls, while autofill proposes Yes. The runner checks for
preservation after 800 ms, synthetic identity retention and reporting of detected
empty mandatory file fields. Mutation counts are diagnostic. Custom dropdowns,
embedded pages, employment history, mobile routing and server acceptance require
separate coverage. The offline regression suite exercises additional cases.

Results are written to ignored results/report.json after each target. Optional
screenshots stay local. A PASS requires an identity field and at least one
supported screening conflict. FAIL indicates an assertion or exercise error.
BLOCKED means the required checks could not run. Exit codes are 0 for all passed,
1 for failures and 2 for incomplete coverage without failures.
