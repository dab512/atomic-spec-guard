"""Declared status is not evidence that a requirement is satisfied."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import test_reverse_and_links as reverse
from test_detector import P

NOSPEC = "atomic-debt://nospec"
MISMATCH = reverse.URI.replace("atomic-spec://", "atomic-debt://mismatch/")
MATH = "atomic-exempt://math"


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
# Проверяем наблюдаемый отчёт, привязку к владельцу и код завершения CLI.
class DebtTests(unittest.TestCase):
    invoke = reverse.ReverseTests.invoke

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        reverse.ReverseTests.fixture(self, self.root)
        (self.root / "policy.yaml").write_bytes((P / "examples/minimal/specs/atomic-spec-guard.yaml").read_bytes())

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
    # Реальные комментарии разных языков дают только статусы; требование не получает ложных мест исполнения.
    def test_strict_changes_only_debt(self):
        for name, old, new in [
            ("a.py", reverse.URI, NOSPEC),
            ("b.go", reverse.URI, MISMATCH),
            ("c.ts", reverse.URI, MATH),
        ]:
            file = self.root / name
            file.write_text(file.read_text().replace(old, new))
        for options in [[], ["--config", "policy.yaml", "--cache-dir", str(self.root / "cache")]]:
            for strict in [False, True, False]:
                with self.subTest(options=options, strict=strict):
                    status, report = self.invoke(
                        self.root,
                        "audit",
                        *options,
                        *(["--full-strict"] if strict else []),
                        files=["a.py", "b.go", "c.ts"],
                    )
                    self.assertEqual(status, int(strict), report["diagnostics"])
                    self.assertFalse(report["requirements"])
                    self.assertEqual(
                        sorted(
                            (d["code"], d["severity"])
                            for d in report["diagnostics"]
                            if d["code"].startswith("SPEC_DECLARED")
                        ),
                        [
                            ("SPEC_DECLARED_MATH", "notice"),
                            ("SPEC_DECLARED_MISMATCH", "error" if strict else "warning"),
                            ("SPEC_DECLARED_NOSPEC", "error" if strict else "warning"),
                        ],
                    )

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
    # Профиль проверяет те же статусы по настоящим комментариям мобильного кода, PHP и YAML.
    def test_other_language_families(self):
        for suffix, before, comment, body in [
            ("kt", "", "//", 'fun sample() = "atomic-exempt://math"'),
            ("kts", "", "//", "fun sample() = 1"),
            ("swift", "", "//", "func sample() -> Int { 1 }"),
            ("php", "<?php\n", "//", "function sample() { return 1; }"),
            ("yaml", "", "#", "enabled: true"),
        ]:
            with self.subTest(suffix=suffix):
                f = self.root / ("sample." + suffix)
                f.write_text(f"{before}{comment} {NOSPEC} — Нет согласованного правила\n{body}\n")
                status, report = self.invoke(
                    self.root, "audit", "--config", "policy.yaml", "--full-strict", files=[f.name]
                )
                self.assertEqual(status, 1)
                self.assertEqual([d["code"] for d in report["diagnostics"]], ["SPEC_DECLARED_NOSPEC"])

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
    # Ошибка в цели расхождения видна и после прогрева кеша, хотя подтверждённых требований нет.
    def test_cached_mismatch_depends_on_spec(self):
        f = self.root / "a.py"
        f.write_text(f"# {MISMATCH} — Возвращается другой результат\ndef a(): pass\n")
        opts = ["--config", "policy.yaml", "--cache-dir", str(self.root / "cache")]
        self.assertEqual(self.invoke(self.root, "audit", *opts, files=[f.name])[0], 0)
        doc = self.root / reverse.SPEC
        doc.write_text(doc.read_text().replace("DR-2", "DR-7"))
        status, report = self.invoke(self.root, "audit", *opts, files=[f.name])
        self.assertEqual(status, 1)
        self.assertIn("SPEC004", [d["code"] for d in report["diagnostics"]])

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-28
    # Опечатка, конфликт, отсутствие пояснения или подмена комментарием внутри строки не разрешают долг.
    def test_invalid_claims(self):
        for options in [[], ["--config", "policy.yaml"]]:
            for comment in [
                f"# {MISMATCH}99 — Wrong target",
                f"# {MISMATCH}\n# {reverse.URI} — Conflict",
                f"# {NOSPEC}",
                "# atomic-exempt://unknown — Invalid",
                f'fake = "# {NOSPEC} — A string"',
            ]:
                with self.subTest(comment=comment, options=options):
                    (self.root / "a.py").write_text(comment + "\ndef a(): pass\n")
                    status, report = self.invoke(self.root, "audit", *options, files=["a.py"])
                    self.assertEqual(status, 1, report)

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-28
    # Даже отдельно стоящая группа не должна прятать долг от полного аудита.
    def test_standalone_group_and_mixed_requirements(self):
        f = self.root / "a.py"
        f.write_text(
            f"# {NOSPEC} — Нет правила\n\n# {reverse.URI} — Первое правило выполнено\n# {MISMATCH[:-1]}3 — Второе нарушено\ndef a(): pass\n"
        )
        for options in [[], ["--config", "policy.yaml", "--explain"]]:
            status, report = self.invoke(self.root, "audit", *options, files=[f.name])
            self.assertEqual(status, 0, report)
            self.assertEqual(
                sorted(d["code"] for d in report["diagnostics"]), ["SPEC_DECLARED_MISMATCH", "SPEC_DECLARED_NOSPEC"]
            )
            self.assertEqual([r["requirement"] for r in report["requirements"]], ["dr-2"])

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
    # Удаление единственной метки в diff не снимает требование к разметке оставшейся функции.
    def test_removed_annotation_fails_diff(self):
        f = self.root / "a.py"
        f.write_text(f"# {NOSPEC} — Требования пока нет\ndef a(): pass\n")
        for args in [
            ["init", "-q"],
            ["add", "."],
            ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
        ]:
            subprocess.run(["git", *args], cwd=self.root, check=True)
        f.write_text("def a(): pass\n")
        for options in [[], ["--config", "policy.yaml"]]:
            status, report = self.invoke(self.root, "check", "--base", "HEAD", "--working-tree", *options)
            self.assertEqual(status, 1, report)

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-3
    # Чужой долг в том же файле не делает строгое изменение покрытого блока ошибкой.
    def test_diff_limits_enforcement(self):
        f = self.root / "a.py"
        f.write_text(
            f"# {NOSPEC} — Правила пока нет\ndef a(): return 1\n# {reverse.URI} — Применяем правило\ndef b(): return 2\n"
        )
        for args in [
            ["init", "-q"],
            ["add", "."],
            ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
        ]:
            subprocess.run(["git", *args], cwd=self.root, check=True)
        for before, after, code in [("return 2", "return 3", 0), ("return 1", "return 4", 1)]:
            f.write_text(f.read_text().replace(before, after))
            for options in [[], ["--config", "policy.yaml"]]:
                status, report = self.invoke(
                    self.root, "check", "--base", "HEAD", "--working-tree", "--full-strict", *options
                )
                self.assertEqual(status, code, report["diagnostics"])
