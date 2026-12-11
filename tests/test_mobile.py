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
    # Публичный CLI не должен исключать файл или терять требование из-за допустимого синтаксиса Kotlin.
    def test_kotlin_member_boundaries(self):
        for body, uncovered in (
            ("class Host {\n companion object { private fun id() = 1 }\n}", {"companion_object", "id"}),
            ("open class Host\nfun run() {\n val open = Host()\n open.toString()\n}", {"run"}),
            (
                'class Host {\n var x: Int\n get() = read { 0 }\n @Suppress("unused") // setter\n set(v) = write { save(v) }\n}',
                {"getter", "setter"},
            ),
        ):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                self.fixture(root)
                (root / "policy.yaml").write_text((P / "examples/minimal/specs/atomic-spec-guard.yaml").read_text())
                file = root / "example.kt"
                file.write_text(f"// {reverse.URI} — Проверяем назначение.\n{body}\n")
                status, report = self.invoke(root, "comments", "--config", "policy.yaml", files=[file.name])
                self.assertEqual(status, 1, report)
                self.assertEqual(
                    {(d["code"], d["block"]) for d in report["diagnostics"]},
                    {("SPEC_COVER", block) for block in uncovered},
                )
                self.assertFalse(report["excluded"])
                self.assertEqual([o["block"] for o in report["comments"][0]["owners"]], ["Host"])

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-4
    # Комментарий в заголовке объявления не требует разрывать группу атрибутов Kotlin.
    def test_kotlin_inline_declaration_annotation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixture(root)
            (root / "policy.yaml").write_bytes((P / "examples/minimal/specs/atomic-spec-guard.yaml").read_bytes())
            source = root / "inline.kt"
            source.write_text(
                '@Suppress("unused")\n'
                f"class /* {reverse.URI} — Класс хранит границу. */ Host {{\n"
                "  fun /* atomic-debt://nospec — Локальный помощник. */ work() = 1\n"
                "  fun /* atomic-debt://nospec */ broken() = 2\n"
                f'  val text = "/* {reverse.URI} — Строка. */"\n'
                "}\n"
            )
            status, report = self.invoke(root, "comments", "--config", "policy.yaml", files=[source.name])
            self.assertEqual(status, 1, report)
            self.assertEqual(
                [[owner["block"] for owner in c["owners"]] for c in report["comments"]],
                [["Host"], ["work"], ["broken"]],
            )
            self.assertEqual(
                {d["code"] for d in report["diagnostics"] if d["severity"] == "error"}, {"SPEC002", "SPEC_COVER"}
            )
            self.assertTrue(
                any(d["block"] == "work" and d["code"] == "SPEC_DECLARED_NOSPEC" for d in report["diagnostics"])
            )

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-2
    # Закрывающая скобка может завершить последний член класса, но не заменяет разделитель между двумя членами.
    def test_kotlin_requires_separator_between_members(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixture(root)
            (root / "policy.yaml").write_text((P / "examples/minimal/specs/atomic-spec-guard.yaml").read_text())
            file = root / "example.kt"
            file.write_text("class Bad { val first = 1 val second = 2 }\n")
            status, report = self.invoke(root, "audit", "--config", "policy.yaml", files=[file.name])
            self.assertEqual(status, 1)
            self.assertIn("SPEC008", {d["code"] for d in report["diagnostics"]})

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
