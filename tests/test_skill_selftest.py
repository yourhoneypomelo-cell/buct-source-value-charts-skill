"""Self-tests (v6.0.0)."""
import ast, json, re, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
sys.dont_write_bytecode = True
ROOT, TD, U = Path(__file__).parents[1], tempfile.TemporaryDirectory, "utf-8"
SDIR = ROOT / "scripts"
str(SDIR) not in sys.path and sys.path.insert(0, str(SDIR))
import svg_edit, verify_qa
EM, MAT, IN, RC, QA, SE, RJ = "element_mapping.json", "materials/", "ingest.py", "render_chart.py", "verify_qa.py", "synthetic_edited", "result.json"
def _run(t, *a, check=1):
    return subprocess.run([sys.executable, "-B", SDIR / t, *a], capture_output=1, text=1, encoding=U, check=check)
def _rt(p):
    return p.read_text(U)
def _jr(p):
    return json.loads(_rt(p))
def _w(p, v):
    p.write_text(v if isinstance(v, str) else json.dumps(v), U, newline="\n")
    return p
def _mk(t, cid="", reqs=""):
    i, w, o = (Path(t) / k for k in "iwo")
    [p.mkdir(parents=1) for p in (i / MAT, w, o)]
    cid and _w(i / "case.json", {"case_id": cid, "output_contract": {"required_files": reqs.split(), "required_result_keys": "case_id status deliverables sources".split()}, "constraints": {"width_mm": 180, "dpi": 300}})
    return i, w, o, ("--input-dir", i, "--work-dir", w, "--output-dir", o)
class SkillSelfTests(unittest.TestCase):
    def test_01_packaging(self):
        fs, raw = sorted(p for p in ROOT.rglob("*") if not p.is_dir()), _rt(ROOT / "SKILL.md")
        hit = re.search(r"^##\s+Bundled Files Manifest\b.*?\r?\n(.*?)(?=^##\s+|\Z)", raw, re.M | re.S)
        assert len(fs) == 11 and sum(p.stat().st_size for p in fs) <= 290_000 and not list(ROOT.rglob("__pycache__")) and len(raw.encode()) <= 9_000 and not any(t in raw for t in ("HARD STOP", "HARD BAN", "Zero-Peek", "ZERO-PEEK", "import chart_kit")) and [p.name for p in sorted(SDIR.glob("*.py"))] == [IN, RC, "svg_edit.py", QA] and set(re.findall(r"^\|`([^`]+)`\|", hit[1], re.M)) == {p.relative_to(ROOT).as_posix() for p in fs}
        for sp in SDIR.glob("*.py"):
            tr = ast.parse(s := (rb := sp.read_bytes()).decode())
            fns = [n for n in ast.walk(tr) if isinstance(n, ast.FunctionDef)]
            ns = [a.arg for n in fns for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs if a.arg not in ("self", "cls", "_")] + [n.id for n in ast.walk(tr) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id != "_"]
            k = max(len(ns), 1)
            assert not rb.startswith(b"\xef\xbb\xbf") and "dont_write_bytecode = True" in s[:900] and "cairosvg" not in s.lower() and "\t" not in s and ast.get_docstring(tr) and 100 * sum(len(x) <= 2 for x in ns) / k <= 10 and sum(map(len, ns)) / k >= 5.2 and sum(bool(ast.get_docstring(n)) for n in fns) / max(len(fns), 1) >= 0.3
    def test_02_ingest(self):
        with TD() as t:
            i, w, o, f = _mk(t)
            ks = "case_id status".split()
            (i / MAT / "e.csv").write_bytes("g;m;s\nC;10,5;0,8\nM;NA;<LOD\n".encode("utf-16"))
            _w(i / "case.json", {"case_id": "s", "output_contract": {"type": "object", "required": ks, "properties": dict.fromkeys(ks, {"type": "string"})}})
            p, sk = _run(IN, *f, "--init-result"), _jr(o / RJ)
            (w / "pdf_pages").mkdir()
            _w(w / "pdf_pages/page_d_1.txt", "Marker = 42.5 uM\n")
            assert "[elapsed " in p.stdout and len(p.stdout.encode()) <= 4096 and sk["status"] == "partial" and not ({"type", "properties", "required"} & set(sk)) and "42.5 uM" in _run(IN, *f, "--grep", "Marker").stdout
    def test_03_svg_edit(self):
        h, b = (_jr(ROOT / f"examples/synthetic_{n}.json") for n in ("happy", "bad_spec"))
        svg = '<?xml version="1.0" encoding="utf-8"?><?p k="1"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 300"><style>.b{fill:#0072B2}</style><g id="panel_frozen" transform="translate(10,10)"><!-- k --><rect x="10" y="60" width="30" height="100"/></g><g id="panel_edit" data-value="50"><rect id="bar_treat" class="b" x="120" y="160" width="30" height="100"/><text id="lbl_treat" x="135" y="150">50</text></g></svg>'
        with TD() as t:
            i, w, o, _ = _mk(t)
            _w(i / MAT / "synthetic_input.svg", svg)
            (st := o / f"{SE}.png").write_bytes(b"s")
            ae, kw = svg_edit.apply_edit_spec, dict(input_dir=i, work_dir=w, output_dir=o, no_export=1)
            r, txt = ae(h["edit_spec"], **kw), _rt(o / f"{SE}.svg")
            assert r["preserved_ok"] and r["preserved_fraction"] == 1 and not st.exists() and (o / "edit_record.md").is_file() and "<!-- k -->" in txt and 'data-value="54.5"' in txt and 'y="145"' in txt and len(_rt(o / "edit_figure.py").splitlines()) <= 145 and not ae(b["bad_edit_spec"], **kw)["preserved_ok"]
    def test_04_verify_qa(self):
        from PIL import Image
        with TD() as t:
            r = Path(t)
            us = _w(r / "u.svg", '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 200 200"><g id="panel_a"><text x="20" y="180">0</text><text x="20" y="130">10</text><text x="20" y="80">20</text><g id="p0"><defs><path id="m1" d="M0 2L2 0"/></defs><use xlink:href="#m1" x="90" y="130"/></g></g></svg>')
            dom = verify_qa.audit_svg_dom(us, mapping={"marks": []})
            Image.new("RGB", (80, 60), 255).save(p := r / "p.png")
            _run(QA, "build-pptx", "--png", p, "--pptx", px := r / "c.pptx", "--title", "C")
            with zipfile.ZipFile(px) as zf:
                assert verify_qa.reconcile_layer2(us, {"marks": [{"svg_id": "p0", "kind": "point", "value": 10}]})["layer2_mismatches"] == 0 and dom["semantic_layers"] == ["panel_a"] and any("marks==0" in d for d in dom["defects"]) and all(x.date_time[:3] == (2000, 1, 1) for x in zf.infolist())
    def test_05_render_chart(self):
        with TD() as t:
            i, w, o, f = _mk(t, "rc", f"{RJ} fig.svg fig.pdf fig.png fig.pptx {EM} build.py")
            cf, mf, hs = MAT + "c.csv", MAT + "m.csv", "Homo sapiens"
            _w(i / cf, "g,m,s\nCtrl,100,3.2\nTrt,54.5,4.1\nZero,0.0,0.0\nLow,<0.5,NA\n")
            _w(i / mf, "g,T1,T2\nNrf2,-1.2,2.1\nHO1,NA,1.5\n")
            _run(IN, *f, "--init-result")
            sp = _w(w / "s.json", {"title": "H", "footnote": "*p<0.05; ***p<0.001; +/- SD.", "panels": [{"type": "bar", "title": f"*{hs}* V", "source_file": cf, "x_col": "g", "y_col": "m", "err_col": "s"}, {"type": "heatmap", "title": "FC", "source_file": mf, "row_col": "g"}]})
            p = _run(RC, "--spec", sp, *f, "--verify", "--require-italic", hs, check=0)
            assert p.returncode == 0, p.stdout + p.stderr
            res, svg = _jr(o / RJ), _rt(o / "fig.svg")
            u = _run(RC, "update-cell", "--source", cf, "--row", "3", "--col", "m", "--value", "77.7", "--spec", sp, "--out-stem", "fig_r", "--preserve-ids", "panel_b", *f, check=0)
            (bad := _jr(o / EM))["marks"][-2].update(value=0.0, is_na=0)
            _w(o / EM, bad)
            assert all(x in p.stdout for x in ("QA_GREEN | VERIFY_RC=0", "layers=panel_a,panel_b", "srcs=2 rows=")) and all((o / fn).is_file() for fn in ("datamap.csv", "export_checks.json")) and res["status"] == "complete" and "advisories" not in res and "<image" not in svg and "&lt;0.5" in svg and "***p" in svg and "*p" in svg and len(_rt(o / "build.py").splitlines()) <= 300 and u.returncode == 0 and _jr(o / "revision_check.json")["passed"] and _jr(o / "update_record.json")["new_value"] == "77.7" and _run(QA, *f, "--ledger", w / "source_ledger.json", "--skip-rerender", check=0).returncode == 2
if __name__ == "__main__":
    unittest.main()
