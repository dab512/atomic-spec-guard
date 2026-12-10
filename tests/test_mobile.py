"""Acceptance through the public CLI; source text must never be executed."""

import tempfile
import unittest
from pathlib import Path

import test_reverse_and_links as reverse
from test_detector import P


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-2
# Проверяем обе грамматики через обычный аудит и отчёт о владельцах.
class MobileTests(unittest.TestCase):
    invoke = reverse.ReverseTests.invoke
    fixture = reverse.ReverseTests.fixture

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-2
    # Комментарий до атрибута принадлежит тесту, строковый двойник и хвостовой комментарий не дают покрытие.
    def test_mobile_sources(self):
        for suffix, cls, method in [
            ("kt", "class Suite", 'fun check() = """// atomic-spec://NOT-REAL/DR-1"""'),
            ("kts", "class Suite", 'fun check() = "// atomic-spec://NOT-REAL/DR-1"'),
            ("swift", "struct Suite", 'func check() -> String { #"// atomic-spec://NOT-REAL/DR-1"# }'),
        ]:
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                self.fixture(root)
                (root / "policy.yaml").write_text((P / "examples/minimal/specs/atomic-spec-guard.yaml").read_text())
                file = root / ("suite." + suffix)
                note = "// " + reverse.URI + " — Проверяем назначение."
                test_note = "/* " + reverse.URI + "\n * У теста своё требование. */"
                source = f"{note}\n{cls} {{\n{test_note}\n@Test\n{method}\n}}\n"
                file.write_text(source)
                args = ["--config", "policy.yaml"]
                status, report = self.invoke(root, "comments", *args, files=[file.name])
                self.assertEqual(status, 0, report)
                self.assertFalse(report["excluded"])
                self.assertEqual(
                    [(c["line"], [o["block"] for o in c["owners"]]) for c in report["comments"]],
                    [(1, ["Suite"]), (3, ["check"])],
                )
                # A trailing comment is not the start of the next leading group.
                file.write_text(source.replace(cls + " {", cls + " { // unrelated"))
                status, report = self.invoke(root, "audit", *args, files=[file.name])
                self.assertEqual(status, 0, report)
                file.write_text(source.replace(test_note, ""))
                status, report = self.invoke(root, "audit", *args, files=[file.name])
                self.assertEqual(status, 1)
                self.assertIn("SPEC_COVER", {d["code"] for d in report["diagnostics"]})
                file.write_text(source.replace("@Test", "invalid ( ( @Test"))
                status, report = self.invoke(root, "audit", *args, files=[file.name])
                self.assertEqual(status, 1)
                self.assertIn("SPEC008", {d["code"] for d in report["diagnostics"]})
