"""Exercise create-only snapshot publication and lossless edge input."""
import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from szl_observatory import cli, service
from szl_observatory.collectors import load_cloudflare_export


class SnapshotPublication(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.out = self.root / "snapshot.json"
        self.source = self.root / "edge.json"
        self.seed = service.default_snapshot()

    def test_concurrent_publish_has_one_complete_winner(self):
        link = os.link
        both = Barrier(2)

        def collide(staging, path):
            self.assertTrue(service.load_snapshot(Path(staging)).preview)
            both.wait(timeout=5)
            link(staging, path)

        def publish(tag):
            data = self.seed.model_copy(update={"provenance": [tag]})
            try:
                service.write_snapshot(self.out, data)
                return tag
            except FileExistsError:
                return None

        with patch.object(service.os, "link", side_effect=collide), ThreadPoolExecutor(2) as workers:
            results = list(workers.map(publish, ["first", "second"]))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(service.load_snapshot(self.out).provenance, [x for x in results if x])
        self.assertEqual(list(self.root.iterdir()), [self.out])

    def test_existing_output_is_never_replaced(self):
        self.out.write_bytes(b"previous")
        with self.assertRaises(FileExistsError):
            service.write_snapshot(self.out, self.seed)
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertEqual(list(self.root.iterdir()), [self.out])

    @unittest.skipUnless(os.name == "posix", "POSIX symlink fixture")
    def test_dangling_link_is_occupied(self):
        self.out.symlink_to(self.source)
        with self.assertRaises(FileExistsError):
            service.write_snapshot(self.out, self.seed)
        self.assertTrue(self.out.is_symlink())
        self.assertFalse(self.source.exists())

    def test_sync_and_link_errors_never_expose_partial_data(self):
        for method in ("fsync", "link"):
            with self.subTest(method=method), patch.object(service.os, method, side_effect=OSError):
                with self.assertRaises(OSError):
                    service.write_snapshot(self.out, self.seed)
                self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "directory synchronization is POSIX only")
    def test_directory_sync_failure_does_not_erase_published_bytes(self):
        with patch.object(service.os, "fsync", side_effect=[None, OSError("directory sync")]):
            with self.assertRaises(OSError):
                service.write_snapshot(self.out, self.seed)
        self.assertEqual(service.load_snapshot(self.out), self.seed)

    def test_cli_export_and_collect_refuse_occupied_paths_before_requests(self):
        with patch("sys.argv", ["tool", "export", str(self.out)]):
            cli.main()
        before = self.out.read_bytes()
        self.assertTrue(service.load_snapshot(self.out).preview)
        for command, extra in (("export", []), ("collect", ["--cloudflare-export", str(self.out)])):
            with patch("sys.argv", ["tool", command, str(self.out), *extra]), \
                    patch.object(cli, "collect_github_org") as collect, patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    cli.main()
                self.assertEqual(err.exception.code, 2)
                collect.assert_not_called()
                self.assertEqual(self.out.read_bytes(), before)

    def test_cli_collection_keeps_zero_and_null_distinct(self):
        self.source.write_text('{"requests":0,"settlements":null}', encoding="utf-8")
        with patch("sys.argv", ["tool", "collect", str(self.out), "--cloudflare-export", str(self.source)]), \
                patch.object(cli, "collect_github_org", return_value=[]), \
                patch.object(cli, "collect_huggingface_org", return_value=[]):
            cli.main()
        result = service.load_snapshot(self.out)
        self.assertFalse(result.preview)
        self.assertEqual([(m.name, m.status, m.value) for m in result.metrics],
                         [("requests", "observed", 0), ("settlements", "unavailable", None)])

    def test_partial_or_ambiguous_input_fails_as_a_unit(self):
        for raw in ('{}', '[]', '{"a":1,"a":2}', '{"a":1,"b":false}', '{"a":0,"b":"10"}',
                    '{"a":1,"b":[]}', '{"a":1,"b":-1}', '{"a":1,"b":NaN}', '{"a":1,"b":1e999}',
                    '{"a":1," ":2}', '{"a":1,"evidence_url":null}'):
            self.source.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                load_cloudflare_export(self.source)

    def test_invalid_input_stops_before_remote_collection(self):
        self.source.write_text('{"a":1,"b":"private-placeholder"}', encoding="utf-8")
        with patch("sys.argv", ["tool", "collect", str(self.out), "--cloudflare-export", str(self.source)]), \
                patch.object(cli, "collect_github_org") as collect, patch("sys.stderr", io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as err:
                cli.main()
            self.assertEqual(err.exception.code, 2)
            collect.assert_not_called()
            self.assertFalse(self.out.exists())
            self.assertNotIn("private-placeholder", errors.getvalue())
