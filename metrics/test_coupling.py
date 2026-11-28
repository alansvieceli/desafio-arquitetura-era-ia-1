import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coupling  # noqa: E402

V1_COMMIT = "a1aedd7"  # app/ da v1-coupled é byte-idêntico a este commit

V1_TABLE = """component,ca,ce,i,a,d
classification,1,3,0.75,0.00,0.25
config,6,0,0.00,0.00,1.00
extraction,1,3,0.75,0.00,0.25
llm,4,1,0.20,0.00,0.80
main,0,5,1.00,0.00,0.00
report,1,4,0.80,0.00,0.20
schemas,5,0,0.00,0.00,1.00
suggestion,1,3,0.75,0.00,0.25
tickets,1,1,0.50,0.00,0.50
"""


def build(root, files):
    for rel, src in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8", newline="\n")


class CouplingTest(unittest.TestCase):
    def test_edge_cases(self):
        with tempfile.TemporaryDirectory() as t:
            pkg = Path(t) / "helpdesk"
            build(pkg, {
                "__init__.py": "import helpdesk.a\n",  # ignorado: não é componente
                "a.py": "",
                "b.py": "import os\nfrom . import a, c\nimport requests\n",
                "c.py": "from helpdesk import a\nimport helpdesk.b\n",
                "ports.py": "from typing import Protocol\nimport abc\n"
                            "class P(Protocol): ...\nclass Q(abc.ABC): ...\n"
                            "class G(Protocol[int]): ...\nclass K: ...\n",
                "adapters/__init__.py": "",
                "adapters/gw.py": "from ..ports import P\nfrom .. import a\nfrom . import gw\n",
                "adapters/x.py": "from .gw import Z\nfrom helpdesk.adapters.gw import W\n"
                                 "from helpdesk.ports import P\n",
            })
            rows = {r[0]: r for r in coupling.measure(pkg)}
            self.assertEqual(sorted(rows), ["a", "adapters.gw", "adapters.x", "b", "c", "ports"])
            # (ca, ce)
            got = {n: r[1:3] for n, r in rows.items()}
            self.assertEqual(got, {
                "a": (3, 0), "b": (1, 2), "c": (1, 2), "ports": (2, 0),
                "adapters.gw": (1, 2), "adapters.x": (0, 2),
            })
            self.assertEqual(rows["ports"][4], 0.75)  # 3 abstratas de 4 classes
            self.assertEqual(rows["a"][4], 0.0)  # sem classes

            out = Path(t) / "out"
            coupling.write_results(list(rows.values()), "t", out)
            csv = (out / "t.csv").read_bytes()
            self.assertTrue(csv.startswith(b"component,ca,ce,i,a,d\n"))
            self.assertNotIn(b"\r", csv)
            self.assertIn(b"ports,2,0,0.00,0.75,0.25\n", csv)
            svg = (out / "t.svg").read_text(encoding="utf-8")
            self.assertIn("Main Sequence", svg)
            self.assertIn("<line", svg)
            self.assertIn("adapters.gw", svg)

    def test_v1_table(self):
        def git(*a):
            return subprocess.run(["git", *a], capture_output=True, check=True,
                                  cwd=Path(__file__).resolve().parent.parent).stdout
        with tempfile.TemporaryDirectory() as t:
            try:
                names = git("ls-tree", "-r", "--name-only", V1_COMMIT, "app/helpdesk").decode().split()
                for n in names:
                    p = Path(t) / n
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(git("show", f"{V1_COMMIT}:{n}"))
            except (OSError, subprocess.CalledProcessError) as e:
                self.skipTest(f"git indisponível: {e}")
            self.assertEqual(coupling.csv_text(coupling.measure(Path(t) / "app/helpdesk")), V1_TABLE)


if __name__ == "__main__":
    unittest.main()
