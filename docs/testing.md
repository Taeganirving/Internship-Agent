# Verification

Run `python3 -m unittest discover -s tests -v` from the root with requirements installed. The TestClient loop uses bounded selector waits for restricted environments. For changes, compare [contracts](contracts.md) with the route list, OpenAPI and SQLite schema. Exercise lifespan and HTTP responses against an isolated database. Check existing rows and constraints after two startups. Keep tests offline and record results in the review.

The suite requires Node.js. Also run `node --check backend/app/static/dashboard.js`. For the focused regression suite run `python3 -m unittest discover -s tests -p test_render_security.py -v`.

The Node fixture runs dashboard renderers with an inert DOM. It checks hostile text, revealed answers and link handling. TestClient checks literal SQLite storage, CSP and cross-origin reads. The static test rejects HTML insertion sinks in application JS and HTML and checks SQLite execute calls for literal SQL, including fixed sort choices. Only the exact internal table inspection and column addition templates in database.py are exempt. These lightweight checks do not simulate a real browser or prove arbitrary data flows safe. Follow the [private deployment checks](deployment.md) separately.

## Test map

| File under tests/ | Coverage |
|---|---|
| test_stage1.py | Listing and tracking API |
| test_stage2.py | Analysis and drafts |
| test_stage3.py | Discovery and import |
| test_stage4.py | Dashboard and access |
| test_stage5.py | Vault, Apply lifecycle and action guards |
| test_apply_security.py | Apply restrictions and dashboard fixture |
| test_combobox.py | Synthetic forms, exact options and consent exclusions |
| test_public_suffix.py | Private and public boundaries, failure handling and offline source checks |
| test_graduate_history.py | Graduate filtering and history |
| test_render_security.py, render_fixture.js | Rendering and injection checks |
| test_security.py | Security controls |
| test_wave2.py | Provider fallback and hands-off domains |
| test_wave3.py | Snapshot closure, contention and upgrades |

Some Stage 5 and Apply security checks skip without Node. Rendering and combobox fixtures still require Node for the full suite. Browser cases skip without Playwright or its Chromium executable. Other launch failures surface as errors. Domain tests need the pinned publicsuffixlist package. CI installs requirements but does not provision Chromium.
