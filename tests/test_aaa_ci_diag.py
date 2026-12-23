"""Temporary public CI diagnostics for unittest discovery."""

import os
import traceback
import unittest


def _annotated(original):
    def report(result, test, err):
        try:
            # Public annotations must exclude locals, source and exception values.
            frames = traceback.extract_tb(err[2], limit=-3)
            lines = [test.id()]
            lines.extend(
                f"{os.path.basename(frame.filename)}:{frame.lineno} in {frame.name}"
                for frame in frames
            )
            lines.append(err[0].__name__)
            message = "\n".join(lines)
            escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error::{escaped}", flush=True)
        except Exception:
            # Diagnostic failures must never interfere with unittest reporting.
            pass
        return original(result, test, err)

    return report


unittest.TextTestResult.addFailure = _annotated(unittest.TextTestResult.addFailure)
unittest.TextTestResult.addError = _annotated(unittest.TextTestResult.addError)


class TestCiDiag(unittest.TestCase):
    def test_smoke(self):
        self.assertTrue(True)
