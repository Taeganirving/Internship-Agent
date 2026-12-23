"""Offline dashboard, HTTP and query construction regressions."""
import ast
from pathlib import Path
import subprocess

from backend.app import main
from test_stage1 import IsolatedDatabase, JOB, client_for_test

APP = Path(main.__file__).parent
MIGRATIONS = {
    'f"PRAGMA table_info({table})"',
    'f"ALTER TABLE {table} ADD COLUMN {field} {kind}"',
}


def static_sql(expr, bindings, seen=frozenset()):
    if isinstance(expr, ast.Constant):
        return isinstance(expr.value, str)
    if isinstance(expr, ast.Name) and expr.id in bindings and expr.id not in seen:
        return static_sql(bindings[expr.id], bindings, seen | {expr.id})
    if isinstance(expr, ast.IfExp):
        return all(static_sql(side, bindings, seen) for side in (expr.body, expr.orelse))
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return all(static_sql(side, bindings, seen) for side in (expr.left, expr.right))
    return False


class RenderSecurity(IsolatedDatabase):
    def test_static_sinks(self):
        for path in APP.rglob("*"):
            if path.suffix in {".js", ".html"}:
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?i)\b(innerHTML|outerHTML|insertAdjacentHTML)\b|document\.write")
            if path.suffix != ".py":
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            bindings = {}
            for stmt in ast.walk(tree):
                if isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            bindings[target.id] = None if target.id in bindings else stmt.value
            for call in ast.walk(tree):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr in {"execute", "executemany", "executescript"}):
                    continue
                sql = call.args[0]
                if path == APP / "database.py" and ast.get_source_segment(source, sql) in MIGRATIONS:
                    continue
                self.assertTrue(static_sql(sql, bindings), f"{path}:{call.lineno} requires literal SQL")
        for example in ['f"SELECT {x}"', '"SELECT %s" % x', '"SELECT " + x', '"SELECT {}".format(x)']:
            self.assertFalse(static_sql(ast.parse(example, mode="eval").body, {}))

    def test_literal_storage_and_browser_headers(self):
        value = """'); DROP TABLE internships; -- <img src=x onerror="alert(1)">"""
        job = JOB | dict(title=value, company=value, description=value)
        with client_for_test(main.app) as client:
            self.assertEqual(client.post("/internships", json=job).status_code, 201)
            for path in ["/", "/internships/1"]:
                response = client.get(path, headers={"Origin": "https://outside.invalid"})
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("access-control-allow-origin", response.headers)
                policy = response.headers["content-security-policy"]
                self.assertIn("default-src 'self'", policy)
                self.assertNotIn("unsafe-inline", policy)
            for field in ("company", "title", "description"):
                self.assertEqual(response.json()[field], value)
            self.assertEqual(client.get("/internships", params={"sort": value}).status_code, 422)
            self.assertEqual(len(client.get("/internships").json()), 1)

    def test_dashboard(self):
        subprocess.run(["node", str(Path(__file__).with_name("render_fixture.js")),
                        str(main.ASSETS / "dashboard.js")], check=True, timeout=10)
