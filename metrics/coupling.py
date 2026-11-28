"""Mede acoplamento (Ca, Ce, I, A, D) de um pacote Python, com a régua do Req. 3.

Uso: python3 metrics/coupling.py <caminho-de-app/helpdesk> <name>
Grava metrics/results/<name>.csv e <name>.svg (relativo a este arquivo).
Somente stdlib.
"""
import ast
import sys
from pathlib import Path

ABSTRACT_BASES = {"Protocol", "ABC"}


def components(root):
    out = {}
    for f in sorted(root.rglob("*.py")):
        if f.name != "__init__.py":
            out[".".join(f.relative_to(root).with_suffix("").parts)] = f
    return out


def _longest(parts, comps):
    for i in range(len(parts), 0, -1):
        if ".".join(parts[:i]) in comps:
            return ".".join(parts[:i])
    return None


def imports_of(name, tree, pkg, comps):
    """Componentes (distintos de `name`) importados pela AST."""
    deps = set()
    cur_pkg = name.split(".")[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                parts = a.name.split(".")
                if parts[0] == pkg:
                    deps.add(_longest(parts[1:], comps))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                up = node.level - 1
                if up > len(cur_pkg):
                    continue
                base = cur_pkg[: len(cur_pkg) - up]
            elif node.module and node.module.split(".")[0] == pkg:
                base = []
            else:
                continue
            rest = base + (node.module.split(".") if node.module else [])
            if node.level == 0:
                rest = rest[1:]  # tira o pacote raiz
            for a in node.names:
                full = ".".join(rest + [a.name])
                deps.add(full if full in comps else _longest(rest, comps))
    deps.discard(None)
    deps.discard(name)
    return deps


def _is_abstract(cls):
    for b in cls.bases:
        if isinstance(b, ast.Subscript):
            b = b.value
        n = b.id if isinstance(b, ast.Name) else b.attr if isinstance(b, ast.Attribute) else None
        if n in ABSTRACT_BASES:
            return True
    return False


def measure(path):
    root = Path(path).resolve()
    comps = components(root)
    trees = {n: ast.parse(f.read_text(encoding="utf-8")) for n, f in comps.items()}
    ce = {n: imports_of(n, t, root.name, comps) for n, t in trees.items()}
    rows = []
    for n in sorted(comps):
        ca_n = sum(1 for m in ce if n in ce[m])
        ce_n = len(ce[n])
        i = ce_n / (ce_n + ca_n) if ce_n + ca_n else 0.0
        classes = [c for c in ast.walk(trees[n]) if isinstance(c, ast.ClassDef)]
        a = sum(map(_is_abstract, classes)) / len(classes) if classes else 0.0
        rows.append((n, ca_n, ce_n, i, a, abs(a + i - 1)))
    return rows


def csv_text(rows):
    lines = ["component,ca,ce,i,a,d"]
    lines += [f"{n},{ca},{ce},{i:.2f},{a:.2f},{d:.2f}" for n, ca, ce, i, a, d in rows]
    return "\n".join(lines) + "\n"


def svg_text(rows):
    s, m = 500, 60  # lado do plano e margem
    x = lambda v: f"{m + v * s:.1f}"
    y = lambda v: f"{m + (1 - v) * s:.1f}"
    w = s + 2 * m
    o = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{w}" font-family="sans-serif" font-size="12">',
        f'<rect width="{w}" height="{w}" fill="white"/>',
        f'<rect x="{m}" y="{m}" width="{s}" height="{s}" fill="none" stroke="black"/>',
        f'<line x1="{x(0)}" y1="{y(1)}" x2="{x(1)}" y2="{y(0)}" stroke="gray" stroke-dasharray="6 4"/>',
        f'<text x="{x(0.5)}" y="{m - 30}" text-anchor="middle">Main Sequence (A + I = 1)</text>',
        f'<text x="{x(0.5)}" y="{w - 15}" text-anchor="middle">I (instabilidade)</text>',
        f'<text x="15" y="{y(0.5)}" text-anchor="middle" transform="rotate(-90 15 {y(0.5)})">A (abstração)</text>',
    ]
    for v in (0, 0.5, 1):
        o.append(f'<text x="{x(v)}" y="{m + s + 16}" text-anchor="middle">{v:g}</text>')
        o.append(f'<text x="{m - 8}" y="{y(v)}" text-anchor="end">{v:g}</text>')
    for n, _, _, i, a, _ in rows:
        o.append(f'<circle cx="{x(i)}" cy="{y(a)}" r="4" fill="steelblue"/>')
        o.append(f'<text x="{float(x(i)) + 7:.1f}" y="{float(y(a)) - 6:.1f}">{n}</text>')
    o.append("</svg>")
    return "\n".join(o) + "\n"


def write_results(rows, name, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    for ext, text in (("csv", csv_text(rows)), ("svg", svg_text(rows))):
        (out_dir / f"{name}.{ext}").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    write_results(measure(sys.argv[1]), sys.argv[2], Path(__file__).resolve().parent / "results")
