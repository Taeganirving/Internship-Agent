# Verification

Run `python3 -m unittest discover -s tests -v` from the root with requirements installed. The TestClient loop uses bounded selector waits for restricted environments. For changes, compare [contracts](contracts.md) with the route list, OpenAPI and SQLite schema. Exercise lifespan and HTTP responses against an isolated database. Check existing rows and constraints after two startups. Keep tests offline and record results in the review.
