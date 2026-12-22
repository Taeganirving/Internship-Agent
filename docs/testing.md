# Verification

Run `python3 -m unittest discover -s tests -v` from the root with requirements installed. The TestClient loop uses bounded selector waits for restricted environments. For changes, compare [contracts](contracts.md) with the route list, OpenAPI and SQLite schema. Exercise lifespan and HTTP responses against an isolated database. Check existing rows and constraints after two startups. Keep tests offline and record results in the review.

The suite requires Node.js. Also run `node --check backend/app/static/dashboard.js`. For the focused regression suite run `python3 -m unittest discover -s tests -p test_render_security.py -v`.

The Node fixture runs dashboard renderers with an inert DOM. It checks hostile text, revealed answers and link handling. TestClient checks literal SQLite storage, CSP and cross-origin reads. The static test rejects HTML insertion sinks in application JS and HTML and checks SQLite execute calls for literal SQL, including fixed sort choices. Only the exact internal table inspection and column addition templates in database.py are exempt. These lightweight checks do not simulate a real browser or prove arbitrary data flows safe. Follow the [private deployment checks](deployment.md) separately.
