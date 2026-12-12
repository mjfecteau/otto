"""Issue #1 completion: every remaining engine write path stages via
file_io (atomic replace, explicit UTF-8, exact line endings, encoded
byte counts). All state is confined to temporary directories."""
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import artifacts
import fine_tuning
import image_tools
import tools
import treecap
from forge import sandbox, scaffold

TEXT = "café 😀 — 中文\r\nsecond line\r\n"


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class TreecapRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.proj = self.root / "proj"
        self.proj.mkdir()
        self.state = str(self.root / "state")

    def test_restore_is_byte_exact_unicode_crlf(self):
        target = self.proj / "résumé.txt"
        target.write_bytes(TEXT.encode("utf-8"))
        treecap.capture(str(self.proj), self.state)
        target.write_bytes(b"changed\n")
        treecap.finalize(self.state)
        out = treecap.reject_change(self.state, "résumé.txt")
        self.assertTrue(out["ok"], out)
        self.assertEqual(target.read_bytes(), TEXT.encode("utf-8"))
        self.assertEqual(list(self.proj.glob(".otto-*.tmp")), [])

    def test_failed_restore_preserves_current_file(self):
        target = self.proj / "a.txt"
        target.write_text("before\n", encoding="utf-8")
        treecap.capture(str(self.proj), self.state)
        target.write_text("current\n", encoding="utf-8")
        treecap.finalize(self.state)
        with patch.object(treecap, "atomic_write_bytes",
                          side_effect=OSError("simulated crash")):
            out = treecap.reject_change(self.state, "a.txt")
        self.assertFalse(out["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), "current\n")
        data = json.loads((Path(self.state) / "changes.json")
                          .read_text(encoding="utf-8"))
        self.assertEqual(data["changes"][0]["decision"], "pending")


class FineTuningStateTests(unittest.TestCase):
    def _prepare(self, root):
        rows = [{"prompt": "Build example %d" % i,
                 "response": "A unique accessible solution %d" % i}
                for i in range(10)]
        path = Path(root) / "sample.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows),
                        encoding="utf-8")
        return fine_tuning.prepare({"dataset_path": str(path)})

    def test_submitted_state_atomic_and_private(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(fine_tuning, "JOBS", Path(root) / "jobs"), \
                patch.object(fine_tuning, "_remote",
                             return_value={"ok": True}):
            result = self._prepare(root)
            self.assertTrue(fine_tuning.start(
                {"job_id": result["job_id"]})["ok"])
            job = fine_tuning.JOBS / result["job_id"] / "job.json"
            value = json.loads(job.read_text(encoding="utf-8"))
            self.assertEqual(value["state"], "submitted")
            self.assertTrue(value["transfer_started"])
            self.assertEqual(mode_of(job), 0o600)
            self.assertEqual(list(job.parent.glob(".otto-*.tmp")), [])

    def test_failed_state_write_keeps_prepared_job(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(fine_tuning, "JOBS", Path(root) / "jobs"), \
                patch.object(fine_tuning, "_remote",
                             return_value={"ok": True}):
            result = self._prepare(root)
            with patch.object(fine_tuning, "atomic_write_text",
                              side_effect=OSError("simulated crash")):
                with self.assertRaises(OSError):
                    fine_tuning.start({"job_id": result["job_id"]})
            job = fine_tuning.JOBS / result["job_id"] / "job.json"
            value = json.loads(job.read_text(encoding="utf-8"))
            self.assertEqual(value["state"], "prepared")
            self.assertFalse(value["transfer_started"])


class ArtifactReceiptTests(unittest.TestCase):
    def _fake_pdf_run(self, command, **kwargs):
        folder = Path(command[-1]).parent
        (folder / "document.pdf").write_bytes(b"%PDF-fake")
        return subprocess.CompletedProcess(
            command, 0,
            stdout=json.dumps({"ok": True, "page_count": 1,
                               "rendered_pages": 1}).encode())

    def test_spec_and_receipt_private_atomic(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(artifacts, "ROOT", Path(root)), \
                patch.object(artifacts.subprocess, "run",
                             side_effect=self._fake_pdf_run):
            result = artifacts.create_pdf(
                {"title": "T café",
                 "sections": [{"heading": "H", "body": "Body 😀"}]})
            self.assertTrue(result["ok"], result)
            folder = Path(root) / result["id"]
            for name in ("spec.json", "receipt.json"):
                self.assertEqual(mode_of(folder / name), 0o600, name)
                json.loads((folder / name).read_text(encoding="utf-8"))
            spec = json.loads((folder / "spec.json")
                              .read_text(encoding="utf-8"))
            self.assertEqual(spec["title"], "T café")
            self.assertEqual(list(folder.glob(".otto-*.tmp")), [])

    def test_spec_write_failure_publishes_nothing(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(artifacts, "ROOT", Path(root)), \
                patch.object(artifacts, "atomic_write_text",
                             side_effect=OSError("simulated crash")):
            result = artifacts.create_pdf(
                {"title": "T",
                 "sections": [{"heading": "H", "body": "Body"}]})
            self.assertFalse(result["ok"])
            self.assertEqual(list(Path(root).rglob("receipt.json")), [])


class ImageToolTests(unittest.TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"

    def _brain(self):
        class Brain:
            enabled = True

            def _post_json(self, path, payload):
                return {"data": [{"b64_json": base64.b64encode(
                    ImageToolTests.PNG).decode()}]}
        return Brain()

    def test_png_written_atomically(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(image_tools, "OUT_DIR", root), \
                patch.object(image_tools, "_frontier_brain",
                             return_value=self._brain()):
            result = image_tools.generate_image({"prompt": "café cat"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(result["path"]).read_bytes(), self.PNG)
            self.assertEqual(result["bytes"], len(self.PNG))
            self.assertEqual(list(Path(root).glob(".otto-*.tmp")), [])

    def test_failed_png_write_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(image_tools, "OUT_DIR", root), \
                patch.object(image_tools, "_frontier_brain",
                             return_value=self._brain()), \
                patch.object(image_tools, "atomic_write_bytes",
                             side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                image_tools.generate_image({"prompt": "café cat"})
            self.assertEqual(list(Path(root).iterdir()), [])


class ForgeWriteTests(unittest.TestCase):
    def test_scaffold_and_verification_report_unicode(self):
        with tempfile.TemporaryDirectory() as root:
            spec = scaffold.scaffold(root, "echo_tool", "Echo café 😀")
            workshop = Path(root) / "echo_tool"
            saved = json.loads((workshop / "spec.json")
                               .read_text(encoding="utf-8"))
            self.assertEqual(saved["purpose"], spec["purpose"])
            record = {"at": "2026-12-12", "ok": True,
                      "checks": [{"name": "smoke", "ok": True,
                                  "detail": "café 😀\r\nkept"}]}
            sandbox._write_report(str(workshop), spec, record)
            report = (workshop / "VERIFICATION.md").read_bytes()
            self.assertIn("café 😀\r\nkept".encode("utf-8"), report)
            self.assertEqual(list(workshop.glob(".otto-*.tmp")), [])


class ToolByteCountTests(unittest.TestCase):
    def test_write_and_edit_report_encoded_bytes(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(tools, "HOME", root):
            path = os.path.join(root, "résumé.txt")
            result = tools.write_file(path, TEXT)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["bytes"], len(TEXT.encode("utf-8")))
            self.assertNotEqual(result["bytes"], len(TEXT))
            updated = TEXT.replace("second", "deuxième 😀")
            result = tools.edit_file(path, "second", "deuxième 😀")
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["bytes"],
                             len(updated.encode("utf-8")))
            self.assertEqual(Path(path).read_bytes(),
                             updated.encode("utf-8"))


class DocumentWriterStagingTests(unittest.TestCase):
    ENGINE = Path(__file__).resolve().parents[1]

    def test_writers_publish_via_replace_not_direct_save(self):
        for name, direct in (("pdf_writer.py", "SimpleDocTemplate(str(target)"),
                             ("paper_writer.py", "doc.save(target)"),
                             ("presentation_writer.py", "p.save(target)")):
            source = (self.ENGINE / name).read_text(encoding="utf-8")
            self.assertIn("_publish(staged,target)", source, name)
            self.assertNotIn(direct, source, name)

    def test_pdf_writer_replaces_and_preserves_on_failure(self):
        try:
            import reportlab  # noqa: F401
            from pypdf import PdfReader
            import pdf2image  # noqa: F401
        except ImportError:
            self.skipTest("document dependencies unavailable")
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            spec = {"title": "Staging test",
                    "sections": [{"heading": "H", "body": "Body text."}]}
            spec_path = folder / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            (folder / "document.pdf").write_bytes(b"sentinel")
            run = subprocess.run(
                [sys.executable, str(self.ENGINE / "pdf_writer.py"),
                 str(spec_path)], capture_output=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            data = (folder / "document.pdf").read_bytes()
            self.assertTrue(data.startswith(b"%PDF-"))
            reader = PdfReader(folder / "document.pdf", strict=True)
            self.assertEqual(reader.metadata.author, "Otto | 914 Labs")
            self.assertEqual(list(folder.glob(".otto-*")), [])
            # A failing build must not clobber the published document.
            bad = {"title": "Bad \U0001f600",
                   "sections": [{"heading": "H", "body": "Body."}]}
            spec_path.write_text(json.dumps(bad), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(self.ENGINE / "pdf_writer.py"),
                 str(spec_path)], capture_output=True, timeout=120)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual((folder / "document.pdf").read_bytes(), data)
            self.assertEqual(list(folder.glob(".otto-*")), [])


if __name__ == "__main__":
    unittest.main()
