"""Synthetic data. Neither the notebook nor the CLI is executed."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import colab_job as job


class ColabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for target, value in (("colab_job.Path.home", self.home),
                              ("colab_job.shutil.which", "/mock/colab"),
                              ("colab_job.subprocess.run", None)):
            mock = patch(target, return_value=value)
            self.addCleanup(mock.stop)
            self.cli = mock.start()
        self.expr = {f"SYNTH{i}": 1.0 for i in range(104)}
        self.book = job.make_notebook(self.expr, "SYNTH1", "activation", "norman", ["SYNTH2"])

    def test_generation(self):
        self.assertEqual(self.book["nbformat"], 4)
        script = job._script(json.loads(json.dumps(self.book)))
        compile(script, "script.py", "exec")
        self.assertNotIn("SYNTH1", script)
        self.assertIn("torch.cuda.is_available()", script)
        self.assertIn("snapshot_download(", script)
        self.assertIn(job._MARKER, script)
        self.cli.assert_not_called()

    def test_t4_explicit(self):
        output = job._MARKER + json.dumps({"changes": []})
        self.cli.return_value = subprocess.CompletedProcess([], 0, output)
        job.run_notebook(self.book, "T4")
        self.assertEqual(self.cli.call_args.args[0][2:4], ["--gpu", "T4"])
        self.assertIn("load_in_4bit=True", job._script(self.book))
        self.assertIn('if t4:', job._script(self.book))

    def test_only_trusted_code(self):
        with self.assertRaises(ValueError):
            job.make_notebook(self.expr, 'x";pass', "activation", "norman")
        with self.assertRaises(ValueError):
            job.run_notebook(self.book, "--keep")
        self.book["cells"][1]["source"] += "print(42)"
        with self.assertRaises(ValueError):
            job.run_notebook(self.book, "A100")
        self.cli.assert_not_called()

    def test_run(self):
        result = {"changes": [{"gene": "SYNTH1", "lfc": 0.1}]}
        def mock_run(args, **kwargs):
            self.assertEqual(args[1:6], ["run", "--gpu", "L4", "--timeout", "1800"])
            self.assertNotIn("--keep", args)
            self.assertFalse(kwargs["shell"])
            self.assertEqual(Path(args[-1]).read_text(), job._script(self.book))
            return subprocess.CompletedProcess(args, 0, "loading\n" + job._MARKER + json.dumps(result))
        self.cli.side_effect = mock_run
        self.assertEqual(job.run_notebook(self.book, "L4"), result)
        self.assertFalse(Path(self.cli.call_args.args[0][-1]).exists())
        self.assertFalse(list(self.home.rglob("*.jsonl")))

    def test_timeout_stops_unique_session(self):
        self.cli.side_effect = [subprocess.TimeoutExpired("mock", 2100), None]
        with self.assertRaises(ValueError):
            job.run_notebook(self.book, "A100")
        start, stop = [x.args[0] for x in self.cli.call_args_list]
        self.assertEqual(stop[1:], ["stop", "-s", start[start.index("--session") + 1]])
        self.assertFalse(list(self.home.rglob("*.jsonl")))

    def test_missing_result(self):
        for stdout in ("", job._MARKER + "{}", job._MARKER + "x" * 70000):
            with self.assertRaises(ValueError):
                job._parse(stdout)


if __name__ == "__main__":
    unittest.main()
