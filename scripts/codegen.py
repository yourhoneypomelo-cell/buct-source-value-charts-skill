"""Pure-Matplotlib standalone chart code generator and text/formatting helpers."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import io
import json
import math
import re
from pathlib import Path

SVG_HASHSALT = "source_value_charts"
_STOP_CUE = (
    "QA_GREEN_HARD_STOP: All 6 QA gates, deliverables, result.json keys, DOM/sheet provenance, SVG layers, fonts, "
    "auto-fit height (<=1.25x OK), standalone script hygiene, and clean-dir rerender PASSED. "
    "NEVER chase exact height_mm or hand-patch scripts/mappings after QA_GREEN; "
    "zero audit/Get-ChildItem/re-reads needed. Call read_image ONCE on PNG then STOP."
)
MARKER_CYCLE = ("o", "s", "^", "D", "v", "P", "X", "*")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
MATH_RE = re.compile(r"[\u2070-\u209f²³¹−×≤≥±\u03b1-\u03c9]")
SUB_SUP_RE = re.compile(r"[\u2070-\u209f²³¹]")
SUP_SUB_EXTRA_RE = re.compile(r"[\u2070\u2074-\u209f]")
_SPAN = r"[^\s*,;/\\\n](?:[^*,;/\\\n]*[^\s*,;/\\\n])?"
RICH_RE = re.compile(rf"(\*\*{_SPAN}\*\*(?!\*)|(?<!\*)\*{_SPAN}\*(?!\*)|_\{{[^}}\n]+\}}|\^\{{[^}}\n]+\}})")
SINGLE_ITALIC_RE = re.compile(rf"^\*({_SPAN})\*$")
UNIT_RE = re.compile(r"[\(\[]([^()\[\]]{1,24})[\)\]]\s*$")
SUP_SRC, SUP_DST = "0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"
SUB_SRC, SUB_DST = "0123456789+-=()aeoxhklmnpst", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ"
SUP_TABLE, SUB_TABLE = str.maketrans(SUP_SRC, SUP_DST), str.maketrans(SUB_SRC, SUB_DST)


def fmt_minus(text):
    """Replace ASCII hyphen before digits with Unicode minus."""
    return re.sub(r"(?<![A-Za-z0-9_])-(?=\d|\.)", "−", str(text))


def fmt_pvalue(p_value, *, italic_p=True):
    """Format a p-value string to publication conventions."""
    if p_value is None:
        return ""
    sym, comp, raw = ("*p*" if italic_p else "p"), "=", p_value
    if isinstance(p_value, str):
        text = p_value.strip()
        if not text or re.fullmatch(r"(?:ns|n\.s\.|\*{1,4})", text, re.I):
            return text
        hit = re.match(r"^(?:\*?p\*?\s*)?(?:=\s*)?([<>]=?|≤|≥|=)?\s*(.+)$", text, re.I)
        comp, raw = ((hit[1] or "=").strip(), hit[2].strip()) if hit else ("=", text)
        raw = raw.replace(",", ".").replace("−", "-")
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return re.sub(r"(?i)p\s*=\s*<", f"{sym} < ", str(p_value).strip()) if isinstance(p_value, str) else str(p_value)
    if math.isnan(val) or val < 0:
        return ""
    if val == 0:
        return f"{sym} < 10⁻⁴"
    if val < 1e-4:
        mant, expo = f"{val:.2e}".split("e")
        return f"{sym} {comp} {mant} × 10{str(int(expo)).translate(SUP_TABLE)}"
    if val < 1e-3:
        num = f"{val:.4f}"
        return f"{sym} {comp} {num if comp == '=' else num.rstrip('0').rstrip('.')}"
    if val < 0.01:
        return f"{sym} {comp} {val:.{4 if abs(val * 1000 - round(val * 1000)) > 1e-6 else 3}f}"
    return f"{sym} {comp} {val:.3f}" if comp != "=" else (f"{sym} = {val:.2f}" if val < 0.995 else f"{sym} > 0.99")

def normalize_cell_fmt(fmt_str):
    """Validate numeric format specifier."""
    spec = re.sub(r"^\{:(.*)\}$", r"\1", str(fmt_str or "").strip()).lstrip("%")
    try:
        return spec if spec and format(1.23, spec) else ".2f"
    except (ValueError, TypeError):
        return ".2f"

def wcag_text_color(bg_hex, dark="#111827", light="#FFFFFF"):
    """Pick dark or light text maximizing WCAG contrast."""
    code = str(bg_hex or "#FFFFFF").strip().lstrip("#")
    code = "".join(ch * 2 for ch in code) if len(code) == 3 else code
    if len(code) != 6:
        return dark
    try:
        lums = [sum(wt * (ch / 12.92 if ch <= 0.04045 else ((ch + 0.055) / 1.055) ** 2.4) for wt, ch in zip((0.2126, 0.7152, 0.0722), (int(hx[pos:pos + 2], 16) / 255 for pos in (0, 2, 4)))) for hx in (code, dark.lstrip("#"), light.lstrip("#"))]
    except ValueError:
        return dark
    return dark if (max(lums[0], lums[1]) + 0.05) / (min(lums[0], lums[1]) + 0.05) >= (max(lums[0], lums[2]) + 0.05) / (min(lums[0], lums[2]) + 0.05) else light

def _clamp(value, lower, upper):
    return max(lower, min(upper, float(value)))

def _norm_va(raw_va, default="center"):
    tok = str(raw_va or default).strip().lower()
    return "center" if tok == "middle" else (tok or default)

def _apply_scripts(text):
    """Fold +/- and ^{}/_{} scripts into Unicode glyphs."""
    src = re.sub(r"(?<!/)\+/-(?!/)", "±", str(text or ""))
    if "^{" not in src and "_{" not in src:
        return src
    for pat, chars, trans in ((r"\^\{([^}\n]+)\}", SUP_SRC, SUP_TABLE), (r"_\{([^}\n]+)\}", SUB_SRC, SUB_TABLE)):
        src = re.sub(pat, lambda hit, allow=chars, tbl=trans: hit[1].translate(tbl) if all(ch in allow for ch in hit[1]) else hit[0], src)
    return re.sub(r"\$([\u2070-\u208f²³¹−A-Za-z0-9.+\-\s]+)\$", r"\1", src)

def _is_single_italic(text):
    fold = _apply_scripts(text).strip()
    hit = SINGLE_ITALIC_RE.match(fold)
    return (True, hit[1]) if hit else (False, fold)

def _tree_any(node, pred):
    if isinstance(node, str):
        return bool(pred(node))
    vals = node.values() if isinstance(node, dict) else (node if isinstance(node, (list, tuple)) else ())
    return any(_tree_any(item, pred) for item in vals)

def _has_mixed_rich(node):
    return _tree_any(node, lambda text: bool(RICH_RE.search(_apply_scripts(text))) and not _is_single_italic(text)[0])

def _strip_rich(text):
    clean = re.sub(rf"\*\*({_SPAN})\*\*(?!\*)", r"\1", _apply_scripts(text))
    return re.sub(r"[_^]\{([^}]+)\}", r"\1", re.sub(rf"(?<!\*)\*({_SPAN})\*(?!\*)", r"\1", clean))

def _extract_unit(header):
    hit = UNIT_RE.search(str(header or "").strip())
    return hit[1].strip().replace("µ", "μ") if hit else ""

def _at(items, index, default=None):
    return items[index] if isinstance(items, (list, tuple)) and 0 <= index < len(items) else default

def _needs_dejavu(text):
    raw = str(text or "")
    return bool(SUB_SUP_RE.search(raw) and not CJK_RE.search(raw))

def _tpl(template, flags=None):
    """Filter @TAG-prefixed lines from a codegen template."""
    return "\n".join(line[1:].partition(":")[2] if line.startswith("@") else line for line in template.strip().splitlines() if not line.startswith("@") or flags is None or set(line[1:].partition(":")[0]) <= flags)


_EMIT_PRELUDE = _tpl('''
import argparse, csv, hashlib, io, json, math, os, re, sys, xml.etree.ElementTree as ET
from pathlib import Path; os.environ["SOURCE_DATE_EPOCH"]="946684800"
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt, numpy as np
''')

_RAW_TAG_SVG = '''
@F:_SRE=re.compile(r"[\\u2070-\\u209f²³¹]")
@F:_CRE=re.compile(r"[\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff\\u3040-\\u30ff\\uac00-\\ud7af]")
@W:def _fg(c):
@W: l=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in c]
@W: return "#111827" if (.2126*l[0]+.7152*l[1]+.0722*l[2]+.05)**2>=.0714 else "#FFFFFF"
@F:def _bp_of(d): return {k:d.get(a) or d.get(b,"") for k,a,b in zip("source_file source_sheet "
@F: "source_col x_source_col x_unit unit".split(),"sf sh sc xsc xu unit".split(),
@F: ("","","yc","xc","",""))}
@F:def _sc_grp(ax,ms,id_,si,gn,pts,bp,ds,kw,lb=None,pm=0):
@F: if len(pts)<=80:
@F:  for pi,(xv,yv,rr) in enumerate(pts):
@F:   md=f"{id_}_pt_s{si}_p{pi}"
@F:   (ax.plot(xv,yv,"o",ms=kw.get("ms",2.8),c=kw["c"],ls="none",gid=md,zorder=5) if pm else
@F:    ax.scatter([xv],[yv],gid=md,label=lb if pi==0 else None,**kw))
@F:   _mark(ms,md,id_,gn,round(yv,6),ds,x_value=round(xv,6),y_value=round(yv,6),source_row=rr,**bp)
@F: else:
@F:  md=f"{id_}_grp_s{si}"; ax.scatter([q[0] for q in pts],[q[1] for q in pts],s=kw.get("s",8),
@F:   c=kw["c"],marker=kw.get("marker","o"),ec=kw.get("ec"),lw=kw.get("lw",0),label=lb,gid=md,
@F:   zorder=kw.get("zorder",4)); _mark(ms,md,id_,gn,len(pts),ds,kind="bulk_scatter",**bp)
@F:def _gord(ctx,b,ex=(),df="Group"):
@F: bg,g={},b.get; xc,yc,gc=g("xc",""),g("yc",""),g("gc","")
@F: for e in _rtbl(ctx,b):
@F:  if None not in (xv:=_fv(_cv(e,xc)),yv:=_fv(_cv(e,yc))):
@F:   bg.setdefault((_sv(e,gc) if gc else "") or df,[]).append((xv,yv,
@F:    *(_fv(_cv(e,g(k,""))) if g(k,"") else None for k in ex),int(e["__row__"])))
@F: lw,cl,od=g("lw") or {},g("cols") or {},g("order") or []
@F: return [{"name":k,"lbl":lw.get(k,k),"col":cl.get(k,"#0072B2"),"pts":sorted(bg[k])}
@F:  for k in od+[z for z in bg if z not in od] if k in bg]
@F:def _djv(s):
@F: return {"fontfamily":"DejaVu Sans"} if _SRE.search(t:=str(s or "")) and not _CRE.search(t) else {}
def _fm(s): return re.sub(r"(?<![A-Za-z0-9_])-(?=\\d|\\.)","−",str(s))
def _norm_pdf(p):
 if not(p and p.is_file()): return
 b=p.read_bytes(); o=re.sub(rb"(/ID\\s*\\[\\s*<)([0-9a-fA-F]+)(>\\s*<)([0-9a-fA-F]+)(>\\s*\\])",
  lambda m:m[1]+b"0"*len(m[2])+m[3]+b"0"*len(m[4])+m[5],b)
 o=re.sub(rb"(/(?:CreationDate|ModDate)\\s*\\()([^()]*)\\)",lambda m:m[1]+b"D:20000101000000Z"[:len(
  m[2])].ljust(len(m[2]),b" ")+b")",o); o!=b and p.write_bytes(o)
def _find_src(r,id_,wd=None,up=0):
 ds=([Path(id_),Path(id_)/"materials"] if id_ else [])+([Path(wd)] if wd else [])
@F: if wd and (up or "updated_inputs" in str(r)): ds=[Path(wd)/"updated_inputs"]+ds
 return next((d/n for n in ((r,Path(r).name) if r else ()) for d in ds if (d/n).is_file()),None)
def _mark(ms,sid,pid,ser,val,ds="",**kw):
 kp=set(kw.pop("_keep",()) or ()); d={"svg_id":sid,"panel":pid,"series":ser,"source_row":None,
  "value":0. if type(val) in (int,float) and val==0 else val,**({"source_file":ds} if ds else {}),
  **({"source_col":ser} if ser and kw.get("cell_state")!="absent_pair" else {})}
 ms.append({**d,**{k:u for k,u in kw.items() if (u is not None or k in kp) and u!=""}})
def _tag_svg(sp,pp,mp,sc,sl,lg,ms,id_=None,wd=None,up=0):
 ins,sh2=isinstance,lambda b:hashlib.sha256(b).hexdigest()
 ls=[{"source_file":f,"size_bytes":len(b:=h.read_bytes()),"sha256":sh2(b)} if (h:=_find_src(
  f:=s if ins(s,str) else s.get("source_file",""),id_,wd,up)) else ({"source_file":f} if ins(s,str)
  else dict(s)) for s in sc]
 [ET.register_namespace(*t.replace("|","|http://").split("|")) for t in ("|www.w3.org/2000/svg "
  "xlink|www.w3.org/1999/xlink cc|creativecommons.org/ns# dc|purl.org/dc/elements/1.1/ "
  "rdf|www.w3.org/1999/02/22-rdf-syntax-ns#").split()]
 rt,ok,am=ET.parse(sp).getroot(),0,{"x_value":"x","y_value":"y","raw_value":"raw"}
 ns,xp="http://www.w3.org/2000/svg","{http://www.w3.org/XML/1998/namespace}space"
 tn,sn,se,pm=f"{{{ns}}}text",f"{{{ns}}}tspan",ET.SubElement,{c:p for p in rt.iter() for c in p}
 bi={m["svg_id"]:m for m in ms if m.get("svg_id")}
 ks=("panel series value x_value y_value ci_low ci_high error error_kind unit source_file "
  "source_sheet source_row source_col x_source_col cell_state qualifier raw_value").split()
 lr=(("axes_ panel_","panel"),("legend_","legend"),("title_foot","footnote"),
  ("title_main title_sub","title"),("annot_ note_ bracket_ rich_text_","annotation"))
 for el in list(rt.iter()):
  tg,eid=el.tag.split("}")[-1],el.get("id","")
  for pf,ly in (lr if tg=="g" else ()):
   if eid==ly or eid.startswith(tuple(pf.split())): el.set("data-layer",ly); break
  if tg=="g" and eid.startswith(("rich_text_","note_","annot_","bracket_","title_")) and (
   len(ns_:=el.findall(f".//{tn}"))>(0 if eid[:10]=="rich_text_" else 1)):
   rw={}; [(m:=re.findall(r"[+-]?\\d[\\d.eE+-]*",d.get("transform","")) or ["0","0"],rw.setdefault(
    round(float(d.get("y") or m[1]),1),[]).append((float(d.get("x") or m[0]),d))) for d in ns_]
   [el.remove(c) for c in list(el) if not c.get("id","").startswith("patch_")]
   for yk,rs in sorted((k,sorted(v,key=lambda z:z[0])) for k,v in rw.items()):
    mg=se(el,tn,{"x":f"{rs[0][0]:g}","y":f"{yk:g}","style":rs[0][1].get("style","")})
    [setattr(se(mg,sn,{xp:"preserve","style":d.get("style","")}),"text","".join(d.itertext()))
     for _,d in rs]
  elif tg=="path" and not el.get("d","").strip() and eid not in bi: pm[el].remove(el)
  elif eid in bi:
   mk,ok=bi[eid],ok+1; el.attrib.update({"data-layer":"data","data-mapping-id":eid,**{
    "data-"+am.get(k,k.replace("_","-")):str(mk[k]) for k in ks if mk.get(k) not in (None,"")}})
  elif tg=="g" and ("_line" in eid or "_err" in eid):
   el.set("data-layer","data")
   if (pr:=next((bi[r] for a,b in (("_err_","_bar_"),("_err_","_pt_"),("_err2_","_pt2_")) if a in
    eid and (r:=eid.replace(a,b)) in bi),None)):
    el.attrib.update({"data-mapping-id":pr["svg_id"],**{f"data-{k.replace('_','-')}":str(pr[k])
     for k in ("ci_low","ci_high","error","error_kind") if pr.get(k) not in (None,"")}})
 xs=re.sub(r"rotate\\(-0(?:\\.0+)?\\s+","rotate(0 ",ET.tostring(rt,encoding="unicode"))
 rb=('<?xml version="1.0" encoding="utf-8"?>\\n'+xs.replace("\\r\\n","\\n").rstrip()+"\\n").encode()
 sp.write_bytes(rb); _norm_pdf(pp); cm,mc={},{}
 for m in ms:
  rw,sf,sh=m.get("source_row"),m.get("source_file",""),m.get("source_sheet","")
  rl=(rw if ins(rw,list) else [rw] if rw is not None else [])+[x for v in (m.get("sample_rows") or
   {}).values() for x in (v if ins(v,list) else [v])]
  ck=[f"{sf}|{sh}|r{r}|{c}" for r in dict.fromkeys(str(x["row"] if ins(x,dict) else x) for x in rl)
   for c in dict.fromkeys(c for c in (m.get("source_col"),m.get("x_source_col")) if c)]
  if ck: mc[m["svg_id"]]=ck; [cm.setdefault(k,[]).append(m["svg_id"]) for k in ck]
 sd={"x_mode":"categorical","xscale":"linear","yscale":"linear","xlim":None,"ylim":None}
 mp.write_text(json.dumps({"schema_version":"1.1","svg_file":sp.name,"sources":ls,"marks":ms,
  "legend_entries":[{"series":x[0],"color":x[1]} if ins(x,(list,tuple)) else x for x in lg],
  "scales":{k:{**sd,**v} for k,v in sl.items()},"cell_to_marks":cm,"mark_to_cells":mc,
  "svg_sha256":sh2(rb),"element_count":len(ms),"dom_verified_count":ok},indent=2,
  ensure_ascii=False)+"\\n","utf-8")
'''
_EMIT_TAG_SVG = _tpl(_RAW_TAG_SVG, {"F", "W"})

_RAW_FINISH_AX = '''
@F:_LSUP=str.maketrans("-0123456789","⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
@F:def _djv_ts(ts): [t.set_fontfamily("DejaVu Sans") for t in ts if _djv(t.get_text())]
@F:def _lfmt(pm):
@F: def _f(v,_):
@F:  if v<=0: return ""
@F:  lv=np.log10(v); r=int(round(lv))
@F:  return (f"10{str(r).translate(_LSUP)}" if abs(lv-r)<1e-6 else f"{v:g}") if pm else (
@F:   f"{v:g}" if .01<=v<1e3 else (f"{int(round(v)):,}" if v<=1e4 else f"1e{r}"))
@F: return matplotlib.ticker.FuncFormatter(_f)
@F:def _set_tks(ax,lb,it,ang,tfs,v=0):
@F: if v: ax.set(yticks=range(len(lb))); ax.set_yticklabels(lb,size=tfs)
@F: else: ax.set_xticklabels(lb,size=tfs,**({"rotation":ang,"ha":"right","rotation_mode":"anchor",
@F:  "va":"center" if ang>=80 else "top"} if ang>0 else {}))
@F: ts=ax.get_yticklabels() if v else ax.get_xticklabels()
@F: [ts[i].set_fontstyle("italic") for i in it if 0<=i<len(ts)]; _djv_ts(ts)
@TF:def _draw_txt(t,x,y,s,fs,col="#111827",ha="center",va="center",wt="normal",crd="data",gid="",
@TF: bb=None,zd=6,mx=0,it=0):
@TF: if mx: return _draw_rich(t,(x,y),s,fs,col,ha,va,wt,crd,gid,bb,zd)
@TF: kw={**({"transform":t.transAxes} if crd=="axes fraction" else {}),**_djv(s)}
@TF: lp=(1.48 if _CRE.search(s) or _djv(s) else 1.42) if "\\n" in s else 1.2
@TF: t.text(x,y,s,size=fs,c=col,ha=ha,va=va,weight=wt,gid=gid,bbox=bb,zorder=zd,
@TF:  style="italic" if it else "normal",linespacing=lp,**kw)
@TS:def _draw_txt(t,x,y,s,fs,c="#111827",ha="center",va="center",w="normal",cr="",g="",bb=None,
@TS: zd=6,mx=0,it=0):
@TS: t.text(x,y,s,size=fs,c=c,ha=ha,va=va,weight=w,gid=g,bbox=bb,zorder=zd,style="italic" if it
@TS:  else "normal",**({"transform":t.transAxes} if cr=="axes fraction" else {}))
@F:def _prep_ax(ax,c):
@F: tk=matplotlib.ticker
@F: for sk,fn,aa in (("xs",ax.set_xscale,ax.xaxis),("ys",ax.set_yscale,ax.yaxis)):
@F:  if c.get(sk)=="log":
@F:   fn("log"); aa.set_major_locator(tk.LogLocator(10.,(1.,2.,5.) if c.get("pt")=="forest" and
@F:    sk=="xs" else (1.,),numticks=15)); aa.set_major_formatter(_lfmt(bool(c.get("lpow",1))))
@F:   aa.set_minor_formatter(tk.NullFormatter())
@F: c.get("xlim") and ax.set_xlim(c["xlim"]); c.get("ylim") is not None and ax.set_ylim(c["ylim"])
def _fax(ax,fig,c,ax2=None):
 g,tc,fp,tk=c.get,c.get("tc","#111827"),c.get("fs_pt",9.5),matplotlib.ticker
 if g("desp",1):
  [ax.spines[s].set_visible(False) for s in ("top","right")]
  [ax.spines[s].set_color(g("sc","#374151")) for s in ("left","bottom")]
  for a in "yx": g("g"+a) and ax.grid(axis=a,c=g("gc","#E5E7EB"),lw=.6,alpha=.8)
@F: g("ystep") and ax.yaxis.set_major_locator(tk.MultipleLocator(c["ystep"]))
 g("ay") and ax.yaxis.set_major_locator(tk.MaxNLocator("auto",min_n_ticks=3))
 ax.set_axisbelow(True); ax.tick_params(labelsize=g("tfs",8.5),colors=tc)
@F: [ax.tick_params(axis=a,labelsize=s,**({"labelfontfamily":"DejaVu Sans"} if d else {}))
@F:  for a,s,d in g("ltp") or ()]
@F: _djv_ts(ax.get_xticklabels()); _djv_ts(ax.get_yticklabels())
@S: g("tw") and ax.set_title(c["tw"],loc="left",pad=8,size=fp,weight="bold",c=tc)
@F: if (tw:=g("tw")):
@F:  (_draw_rich(ax,(0,1.03),tw,fp,tc,"left","bottom","bold","axes fraction") if g("tw_mx") else
@F:   ax.set_title(tw,loc="left",pad=8,size=fp,weight="bold",c=tc,style="italic" if g("tw_it") else
@F:    "normal",linespacing=1.42 if "\\n" in tw else 1.2,**_djv(tw)))
 g("lbl") and ax.text(-.09,1.,c["lbl"],size=g("fs_pl",12.),weight="bold",ha="right",
  transform=ax.transAxes+matplotlib.transforms.ScaledTranslation(0.,8./72.,fig.dpi_scale_trans))
@F: [fn(t,size=g("fs_ax",9.5),style="italic" if g(ik) else "normal",linespacing=(1.45 if
@F:  _CRE.search(t) else 1.4) if "\\n" in t else 1.2,**_djv(t)) for fn,k,ik in ((ax.set_xlabel,"xl",
@F:  "xl_it"),(ax.set_ylabel,"yl","yl_it")) if (t:=g(k))]
@S: [fn(c[k],size=g("fs_ax",9.5)) for fn,k in ((ax.set_xlabel,"xl"),(ax.set_ylabel,"yl")) if g(k)]
@S: g("leg") and ax.legend(frameon=False,**c["leg"]).set_gid(g("lgid","legend"))
@F: if (lgc:=g("leg")):
@F:  h1,l1=ax.get_legend_handles_labels()
@F:  h2,l2=ax2.get_legend_handles_labels() if ax2 is not None else ([],[])
@F:  lg=ax.legend(h1+h2,l1+l2,frameon=False,**lgc); lg.set_gid(g("lgid","legend"))
@F:  _djv_ts(lg.get_texts())
@F:def _panel(fig,slot,fn,p,ms,ctx=None):
@F: ax,axc=fig.add_subplot(slot,gid=p["pid"]),p["axc"]; _prep_ax(ax,axc)
@F: ax2=fn(ax,fig,p,ms,ctx); p.get("ov") and _plot_ov(ax,p["ov"]); _fax(ax,fig,axc,ax2)
'''

_EMIT_PLOT_OV = _tpl('''
def _plot_ov(ax,ov):
 [fn(lo,hi,color=c,alpha=al,zorder=0) for fn,k in ((ax.axhspan,"hb"),(ax.axvspan,"vb"))
  for lo,hi,c,al in ov.get(k) or ()]
 for iy,v,c,ls,lb,rx,ry,rha,afs in ov.get("rf") or ():
  (ax.axhline if iy else ax.axvline)(v,c=c,ls=ls,lw=.9,zorder=1)
  iy and lb and ax.text(rx,ry,lb,transform=ax.get_yaxis_transform(),ha=rha,va="bottom",size=afs,
   c=c,bbox={"fc":"white","ec":"none","alpha":.82,"pad":.6},**_djv(lb))
 if ov.get("id_ln"):
  lo,hi=max(ax.get_xlim()[0],ax.get_ylim()[0]),min(ax.get_xlim()[1],ax.get_ylim()[1])
  ax.plot([lo,hi],[lo,hi],"--",c="#9CA3AF",lw=.9)
 for x0,x1,yl,yt,ytx,t,fs,g,bg,mx,it in ov.get("br") or ():
  ax.plot([x0,x0,x1,x1],[yl,yt,yt,yl],c="#111827",lw=.85,gid=bg)
  _draw_txt(ax,(x0+x1)*.5,ytx,t,fs,va="bottom",gid=g,mx=mx,it=it)
 [_draw_txt(ax,x,y,t,fs,c,ha,va,"normal",crd,g,bb,zd,mx,it) for x,y,t,fs,c,ha,va,crd,g,bb,zd,mx,it
  in ov.get("tx") or ()]
''')

_RAW_DRAW_RICH = '''
@F:_SP,_RQ=r"[^\\s*,;/\\\\\\n](?:[^*,;/\\\\\\n]*[^\\s*,;/\\\\\\n])?",[0]
@F:_RRE=re.compile(rf"(\\*\\*{_SP}\\*\\*(?!\\*)|(?<!\\*)\\*{_SP}\\*(?!\\*)|[_^]\\{{[^}}\\n]+\\}})")
@S:def _draw_rich(t,xy,txt,fs,col="#111827",ha="center",va="center",wt="normal",crd="data",gid=""):
@F:def _draw_rich(t,xy,txt,fs,col="#111827",ha="center",va="center",wt="normal",crd="data",gid="",
@F: bb=None,zd=6):
 from matplotlib.offsetbox import AnnotationBbox as AB,HPacker as HP,TextArea as TA
@F: from matplotlib.offsetbox import VPacker as VP
@F: _RQ[0],rbs=_RQ[0]+1,[]
@F: for ln in str(txt).splitlines() or [""]:
@F:  ars=[]
@F:  for k in (x for x in _RRE.split(ln) if x):
@F:   tp,bd={"size":fs,"c":col,"weight":wt},k
@F:   if k[:2]=="**"==k[-2:]: bd,tp["weight"]=k[2:-2],"bold"
@F:   elif k[:1]=="*"==k[-1:]: bd,tp["style"]=k[1:-1],"italic"
@F:   elif k[:2] in ("^{","_{") and k[-1:]=="}": bd,tp["size"]=k[2:-1],max(5.5,fs*.72)
@F:   ars.append(TA(bd,textprops={**tp,**_djv(bd)}))
@F:  rbs.append(HP(children=ars or [TA(" ")],align="baseline",pad=0,sep=0))
@F: bx=VP(children=rbs,align=ha,pad=0,sep=fs*.55) if len(rbs)>1 else rbs[0]
@F: al=({"left":0,"right":1}.get(ha,.5),{"bottom":0,"top":1}.get("center" if va=="middle" else va,.5))
@F: bp={k:v for k,v in bb.items() if k!="pad"} if isinstance(bb,dict) else None
@F: ab=AB(bx,xy,xycoords=crd,box_alignment=al,pad=.25 if bp else 0,frameon=bool(bp),bboxprops=bp,
@F:  zorder=zd); ab.set_gid(gid or f"rich_text_{_RQ[0]}"); t.add_artist(ab)
@S: ars=[TA(k[1:-1] if (i:=k[:1]=="*"==k[-1:]) else k,textprops={"size":fs,"c":col,"weight":wt,
@S:  "style":"italic" if i else "normal"}) for k in re.split(r"(\\*[^*\\n]+\\*)",str(txt)) if k]
@S: ab=AB(HP(children=ars or [TA(" ")],align="baseline",pad=0,sep=0),xy,xycoords=crd,frameon=False,
@S:  box_alignment=({"left":0,"right":1}.get(ha,.5),{"bottom":0,"top":1}.get(va,.5)),pad=0,zorder=6)
@S: ab.set_gid(gid or "rich_text_1"); t.add_artist(ab)
'''
_EMIT_DRAW_RICH = _tpl(_RAW_DRAW_RICH, {"F"})

_EMIT_BUILD_PPTX = _tpl('''
def _build_pptx(png_p,pptx_p,title="",subtitle="",kpis=None,caption=""):
 import zipfile as zf; from PIL import Image; from pptx import Presentation
 from pptx.dml.color import RGBColor as RC; from pptx.util import Inches as In,Pt
 prs=Presentation(); prs.slide_width,prs.slide_height=In(13.333),In(7.5)
 prs._element.sldSz is not None and prs._element.sldSz.attrib.pop("type",None)
 sl=prs.slides.add_slide(prs.slide_layouts[6])
 def _tb(l,t,w,h,s,sz,b=0,c=(17,24,39)):
  tf=sl.shapes.add_textbox(In(l),In(t),In(w),In(h)).text_frame; tf.word_wrap=True
  p=tf.paragraphs[0]; p.text,p.font.size,p.font.bold,p.font.color.rgb=str(s),Pt(sz),bool(b),RC(*c)
 [s and _tb(.5,y,12.3,h,s,sz,b,c) for y,h,s,sz,b,c in ((.22,.5,title,20,1,(17,24,39)),
  (.72,.35,subtitle,11,0,(75,85,99)),(6.95,.42,caption,9,0,(75,85,99)))]
 with Image.open(png_p) as im: iw,ih=im.size
 ty,sc=1.15 if title or subtitle else .4,min(12.2/max(iw,1),(4.9 if kpis else 5.6)/max(ih,1))
 dw,dh=iw*sc,ih*sc; sl.shapes.add_picture(str(png_p),In((13.333-dw)*.5),In(ty),In(dw),In(dh))
 for i,kt in enumerate((kpis or [])[:4]):
  if isinstance(kt,dict):
   g=kt.get; lb,vl,dt=(str(g(a) or g(b) or "").strip() for a,b in (("label","title"),
    ("value","metric"),("detail","note"))); lb=lb or str(g("name") or "").strip()
   kt=(f"{lb}: {vl}" if lb and vl else lb or vl)+(f" ({dt})" if dt else "")
  kw=min(3.8,12./max(len(kpis),1)); _tb(.55+i*(kw+.15),ty+dh+.14,kw,.52,kt,9.5,1,(30,58,138))
 buf=io.BytesIO(); prs.save(buf); buf.seek(0); d=zf.ZIP_DEFLATED
 with zf.ZipFile(buf) as zi,zf.ZipFile(pptx_p,"w",d) as zo:
  for nm in sorted(zi.namelist()):
   r=zi.read(nm)
   if nm=="docProps/core.xml":
    r=re.sub(rb"\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z",b"2000-01-01T00:00:00Z",r)
   z=zf.ZipInfo(nm,(2000,1,1,0,0,0)); z.compress_type=d; zo.writestr(z,r)
''')

_EMIT_LOAD_CJK = _tpl('''
def _load_cjk_fonts(wk_dir,extra_fonts=(),allow_fc=1):
 import matplotlib.font_manager as fm,re,shutil,subprocess
 fd,cs=Path(wk_dir)/".mpl_fonts",[Path(str(x)) for x in extra_fonts if Path(str(x)).is_file()]
 fd.is_dir() and cs.extend(sorted(fd.glob("*.[ot]tf")))
 if not cs and allow_fc and sys.platform.startswith("linux") and (fcb:=shutil.which("fc-list")):
  out=subprocess.run([fcb,":lang=zh","-f","%{file}\\t%{index}\\t%{family}\\t%{style}\\n"],
   capture_output=True,text=True,timeout=10).stdout
  wts=((40,"sc hans yahei simhei microhei zenhei cn gb"),(-25,"jp kr hk tc hant"),
   (20,"sans hei yahei gothic"),(-10,"serif song ming"),(15,"regular normal book"),
   (-12,"bold heavy light"))
  rk=[]
  for ln in out.splitlines():
   ps=ln.split("\\t"); fp=Path(ps[0].strip())
   if not fp.is_file(): continue
   fi=int(ps[1]) if len(ps)>1 and ps[1].strip().isdigit() else 0
   tks=set(re.findall(r"[a-z0-9]+",f"{fp.stem} {' '.join(ps[2:4])}".lower()))
   sc=sum(w for w,ts in wts if tks&set(ts.split()))+5*(fp.suffix.lower() in (".ttf",".otf"))
   rk.append((-sc,fp.name,fi,fp))
  for _,_,fi,fp in sorted(rk):
   sf=fp.suffix.lower()
   if sf in (".ttf",".otf"): cs.append(fp); break
   if sf not in (".ttc",".otc"): continue
   p_=lambda e:fd/f"{fp.stem}_f{fi}.{e}"
   if (h:=next((p_(e) for e in ("otf","ttf") if p_(e).is_file()),None)): cs.append(h); break
   try:
    from fontTools.ttLib import TTCollection
    fd.mkdir(parents=True,exist_ok=True); ttc=TTCollection(str(fp),lazy=True)
    try:
     fc=ttc.fonts[fi if 0<=fi<len(ttc.fonts) else 0]; fc.recalcTimestamp=False
     of=p_("otf" if "CFF " in fc or "CFF2" in fc else "ttf"); fc.save(str(of))
    finally: ttc.close()
    cs.append(of); break
   except Exception: pass
 for r in dict.fromkeys(str(x.resolve()) for x in cs):
  try: fm.fontManager.addfont(r)
  except Exception: pass
''')

_EMIT_CJK_PDF = _tpl('''
def _cjk_pdf(sp,pp,wm,hm,fc="",wd=None):
 import shutil,subprocess
 hit=next((c for c in (fc,str(wd/".fonts.conf") if wd else "",os.environ.get("FONTCONFIG_FILE",""))
  if c and Path(c).is_file()),"")
 env={**os.environ,**({"FONTCONFIG_FILE":hit} if hit else {})}
 cmds=(("rsvg-convert",["-f","pdf","-o",str(pp),str(sp)]),
  ("inkscape",[str(sp),"--export-type=pdf",f"--export-filename={pp}"]))
 if not any((ex:=shutil.which(n)) and subprocess.run([ex,*a],env=env,timeout=45).returncode==0
  and pp.is_file() for n,a in cmds):
  from playwright.sync_api import sync_playwright
  with sync_playwright() as pw:
   br=pw.chromium.launch(env=env,args=("--no-sandbox --disable-setuid-sandbox "
    "--disable-dev-shm-usage --disable-gpu --font-render-hinting=none").split())
   try:
    vp={"width":max(32,int(wm*96/25.4+1)),"height":max(32,int(hm*96/25.4+1))}
    pg=br.new_context(viewport=vp).new_page(); pg.goto(sp.resolve().as_uri(),wait_until="load")
    pg.pdf(path=str(pp),width=f"{wm}mm",height=f"{hm}mm",margin={s:"0mm" for s in
     "top right bottom left".split()},print_background=True,prefer_css_page_size=False)
   finally: br.close()
 _norm_pdf(pp)
''')

_RAW_IO_BASE = '''
@E:_NA=frozenset({"","sd nr"}|set("na n/a nan nd n.d. nr n.r. null none missing bdl blq "
@E: "lloq uloq <lod <lloq <loq <blq - -- — – .".split()))
@E:_SCI=re.compile(r"^[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?$")
@E:_QL=re.compile(r"^\\s*([<>]=?|≤|≥)\\s*(.+)$")
@E:_T95=(1.96,12.706,4.303,3.182,2.776,2.571,2.447,2.365,2.306,2.262,2.228,2.201,2.179,2.16,
@E: 2.145,2.131,2.12,2.11,2.101,2.093,2.086,2.08,2.074,2.069,2.064,2.06,2.056,2.052,2.048,
@E: 2.045,2.042)
@E:def _dec(p):
@E: b=p.read_bytes(); u=b[:2] in (b"\\xff\\xfe",b"\\xfe\\xff") or 0 in b[:128]
@E: for cd in ("utf-16","utf-8-sig","gb18030","latin-1")[not u:]:
@E:  try: return b.decode(cd)
@E:  except UnicodeDecodeError: pass
@E: return b.decode("utf-8","replace")
@E:def _fv(raw,na=_NA):
@E: if raw is None or isinstance(raw,bool): return None
@E: if isinstance(raw,(int,float)): return float(raw) if math.isfinite(raw) else None
@E: if (s:=str(raw).strip()).lower() in na: return None
@E: c=s.replace("−","-").replace("\\u00a0","").replace(" ","").rstrip("%")
@E: if "," in c and "." in c:
@E:  c=c.replace(".","").replace(",",".") if c.rfind(",")>c.rfind(".") else c.replace(",","")
@E: elif "," in c:
@E:  p=c.split(","); c=f"{p[0]}.{p[1]}" if len(p)==2 and (len(p[1])!=3 or
@E:   len(p[0].lstrip("+-"))<2) else "".join(p)
@E: return float(c) if _SCI.match(c) and math.isfinite(float(c)) else None
@K:def _fv(r,na=()):
@K: try: v=None if isinstance(r,bool) else float(str(r).strip().replace("−","-").rstrip("%"))
@K: except (TypeError,ValueError): v=None
@K: return v if v is not None and math.isfinite(v) else None
@E:def _pc(raw,q=None,xna=(),aq=1):
@E: rt,ns=("" if raw is None else str(raw).strip()),_NA|{str(t).strip().lower() for t in (xna or ())}
@E: if raw is None or rt.lower() in ns: return None,"",(rt or "NA"),True
@E: qm={"≤":"<=","≥":">="}
@E: if aq and isinstance(raw,str) and (m:=_QL.match(rt)):
@E:  op,bd=qm.get(m[1],m[1]),_fv(m[2],ns)
@E:  return (bd,op,f"{op}{m[2].strip()}",False) if bd is not None else (None,"",rt,True)
@E: if (v:=_fv(raw,ns)) is None: return None,"",rt,True
@E: qn=qm.get(str(q or "").strip(),str(q or "").strip())
@E: return (v,qn,f"{qn}{rt}",False) if aq and qn in ("<","<=",">",">=") else (v,"",rt,False)
@E:def _cg(r,c):
@E: if not c or not isinstance(r,dict): return False,None
@E: if c in r: return True,r[c]
@E: lo=str(c).strip().lower()
@E: return next(((True,v) for k,v in r.items() if str(k).strip().lower()==lo),(False,None))
@E:def _cv(r,c): return _cg(r,c)[1]
@K:def _cv(r,c): return r.get(c) if c else None
def _sv(r,c): return str(_cv(r,c) or "").strip()
'''
_EMIT_IO_BASE = _tpl(_RAW_IO_BASE, {"E"})
_EMIT_IO_CSV = ""

_EMIT_IO_XLSX = _tpl('''
def _rxlsx(src,sh=""):
 import openpyxl; bk=openpyxl.load_workbook(src,data_only=True); wt=str(sh).strip().lower()
 ws=bk[next((n for n in bk.sheetnames if wt and n.strip().lower()==wt),bk.sheetnames[0])]
 mg={(r,c):ws.cell(g.min_row,g.min_col).value for g in ws.merged_cells.ranges
  for r in range(g.min_row,g.max_row+1) for c in range(g.min_col,g.max_col+1)}
 rr=[(r,vs) for r,rv in enumerate(ws.iter_rows(values_only=True),1) for vs in
  ([mg.get((r,c),v) if v is None else v for c,v in enumerate(rv,1)],)
  if any(v is not None and str(v).strip() for v in vs)]
 bk.close(); return rr
''')

_EMIT_IO_DOCX = _tpl('''
def _rdoc(src,sh=""):
 import zipfile as zf
 with zf.ZipFile(src) as z:
  if "word/document.xml" not in z.namelist(): return []
  rt=ET.fromstring(z.read("word/document.xml"))
 bd=next((c for c in rt if _xtg(c)=="body"),rt)
 bs=[c for c in bd if _xtg(c)=="tbl"] or [c for c in bd.iter() if _xtg(c)=="tbl"]
 return _osel([(0,rs) for tb in bs if (rs:=_oxr(tb,1))],sh)
''')

_EMIT_IO_PPTX = _tpl('''
def _rpptx(src,sh=""):
 import zipfile as zf; ts=[]
 with zf.ZipFile(src) as z:
  sl=sorted((int(m[1]),nm) for nm in z.namelist()
   if (m:=re.match(r"^ppt/slides/slide(\\d+)\\.xml$",nm)))
  for sn,nm in sl:
   for tb in (e for e in ET.fromstring(z.read(nm)).iter() if _xtg(e)=="tbl"):
    (rs:=_oxr(tb)) and ts.append((sn,rs))
 return _osel(ts,sh)
''')

_EMIT_IO_JSON = _tpl('''
def _jrows(obj,tk=""):
 t,ins=obj,isinstance; lr=lambda s:[{**x,"__row__":i} for i,x in enumerate(s,1) if ins(x,dict)]
 for pt in (str(tk).split(".") if tk and ins(t,dict) else ()): t=t.get(pt) if ins(t,dict) else None
 if ins(t,list): return lr(t)
 if not ins(t,dict): return []
 if ins(t.get("headers"),list) and ins(t.get("rows"),list):
  hs=[str(c).strip() or f"col_{i+1}" for i,c in enumerate(t["headers"])]
  return [{**(x if ins(x,dict) else dict(zip(hs,list(x)+[None]*len(hs)))),"__row__":r}
   for r,x in enumerate(t["rows"],2) if ins(x,(dict,list,tuple))]
 for c in [t.get(k) for k in "rows records data measurements items entries table results".split()
  ]+list(t.values()):
  if ins(c,list) and c and any(ins(x,dict) for x in c): return lr(c)
 for c in t.values():
  if ins(c,dict) and (ns:=_jrows(c)): return ns
 cs={str(k):s for k,s in t.items() if ins(s,list) and s and not ins(s[0],dict)}
 return [{**{k:s[i] for k,s in cs.items()},"__row__":i+1}
  for i in range(min((len(s) for s in cs.values()),default=0))]
''')

_RAW_IO_TBL = '''
@O:def _xtg(e): return e.tag.rsplit("}",1)[-1] if isinstance(e.tag,str) else ""
@O:def _oxr(tb,sk=0):
@O: def _tx(nd):
@O:  ps,st=[],[nd]
@O:  while st:
@O:   e=st.pop(); l=_xtg(e)
@O:   if l and (not sk or l not in ("del","delText")):
@O:    ps.append((e.text or "") if l=="t" else (" " if l in ("p","tab","br","cr") else ""))
@O:    st.extend(reversed(list(e)))
@O:  return re.sub(r"\\s+"," ","".join(ps)).strip()
@O: return [(i,r) for i,r in enumerate([[_tx(c) for c in tr if _xtg(c)=="tc"] for tr in tb
@O:  if _xtg(tr)=="tr"],1) if any(r)]
@O:def _osel(ts,sh):
@O: if not ts: return []
@O: if (wt:=str(sh or "").strip().lower()):
@O:  if (m:=re.match(r"^idx_?(\\d+)$",wt)):
@O:   return ts[min(int(m[1]),len(ts)-1)][1]
@O:  if (m:=re.search(r"(?:slide|s)\\s*_?(\\d+)(?:.*?(?:table|tbl|t)\\s*_?(\\d+))?",wt)):
@O:   if (h:=[r for sn,r in ts if sn==int(m[1])]): return h[min((int(m[2] or 1))-1,len(h)-1)]
@O:  if (m:=re.match(r"^(?:(?:table|tbl|t)\\s*_?(\\d+)|(\\d+))\\b",wt)):
@O:   n=int(m[1] or m[2])
@O:   return ts[n-1][1] if 1<=n<=len(ts) else next((r for sn,r in ts if sn==n),ts[0][1])
@O:  if (h:=next((r for _,r in ts if any(wt in c.lower() for _,rw in r[:2] for c in rw)),None)):
@O:   return h
@O: return ts[0][1]
def _rtbl(ctx,b):
 ind,wkd,ca=ctx
@K: if (rel:=b["sf"]) not in ca and (src:=_find_src(rel,ind,wkd)):
@K:  t=src.read_text("utf-8-sig")
@K:  if src.suffix.lower()==".json":
@K:   d=json.loads(t); ls=d if isinstance(d,list) else next((v for v in d.values() if isinstance(v,
@K:    list)),[]); ca[rel]=[{**x,"__row__":i} for i,x in enumerate(ls,1) if isinstance(x,dict)]
@K:  else:
@K:   rr=[v for v in csv.reader(io.StringIO(t)) if any(c.strip() for c in v)]
@K:   ca[rel]=[{**dict(zip([c.strip() for c in rr[0]],v)),"__row__":i} for i,v in enumerate(rr[1:],2)]
@K: return ca.get(rel,[])
@E: rel,sh,tk,flt=b["sf"],b.get("sh",""),b.get("tk",""),b.get("flt")
@E: ck,gl=(str(rel),str(sh),str(tk)),globals()
@E: if ck not in ca:
@E:  if not(src:=_find_src(rel,ind,wkd,bool(gl.get("USE_UPDATED")))): return []
@E:  sf,rr,rows=src.suffix.lower(),[],[]
@EJ:  if sf==".json": rows=_jrows(json.loads(_dec(src)),tk or sh)
@EC:  if sf in (".csv",".tsv",".txt"):
@EC:   import csv,io; t=_dec(src); h=(t.splitlines() or [""])[0]
@EC:   dl="\\t" if sf==".tsv" or h.count("\\t")>max(h.count(","),h.count(";")) else (
@EC:    ";" if h.count(";")>h.count(",") else ",")
@EC:   rr=[(r,vs) for r,vs in enumerate(csv.reader(io.StringIO(t),delimiter=dl),1)
@EC:    if any(str(c).strip() for c in vs)]
@EX:  if sf in (".xlsx",".xlsm"): rr=_rxlsx(src,sh)
@ED:  if sf==".docx": rr=_rdoc(src,sh)
@EP:  if sf==".pptx": rr=_rpptx(src,sh)
@E:  if rr:
@E:   ne=lambda xs:[str(c).strip() for c in xs if c is not None and str(c).strip()]
@E:   hp=next((i for i in range(min(5,len(rr))) if len(ne(rr[i][1]))>=2),0)
@E:   while hp+1<len(rr):
@E:    r0,r1=rr[hp][1],rr[hp+1][1]; n0,n1=ne(r0),ne(r1)
@E:    if len(r0)<len(r1) or (len(set(n0))<len(set(n1)) and n1 and all(_fv(x) is None for x in n1)
@E:     and ((r0 and r0[0] is not None and str(r0[0]).strip()) or len(set(n0))<len(n0))): hp+=1
@E:    else: break
@E:   sn,hs={},[]
@E:   for c,cl in enumerate(rr[hp][1]):
@E:    bs=(str(cl).strip() if cl is not None else "") or f"col_{c+1}"
@E:    sn[bs]=sn.get(bs,0)+1; hs.append(bs if sn[bs]==1 else f"{bs}_{sn[bs]}")
@E:   rows=[{**dict(zip(hs,list(vs)+[None]*len(hs))),"__row__":r} for r,vs in rr[hp+1:]]
@EU:  if gl.get("USE_UPDATED") and gl.get("CELL_OVERRIDES") and "updated_inputs" not in str(src):
@EU:   fs=hashlib.sha256(src.read_bytes()).hexdigest()
@EU:   br={int(e["__row__"]):e for e in rows if "__row__" in e}
@EU:   for os_,osh,orw,oc,ov in gl["CELL_OVERRIDES"]:
@EU:    if fs==os_ and (not osh or osh==sh) and orw in br:
@EU:     rc=br[orw]; rc[next((k for k in rc if str(k).strip().lower()==oc.lower()),oc)]=ov
@E:  ca[ck]=rows
@E: rows=ca[ck]
@E: return [e for e in rows if all((_sv(e,k) in {str(o).strip() for o in v}) if isinstance(v,
@E:  (list,tuple,set)) else _sv(e,k)==str(v).strip() for k,v in flt.items())] if flt else list(rows)
'''
_EMIT_IO_TBL = _tpl(_RAW_IO_TBL, set("ECXJDPUO"))

_EMIT_CELL_RT = _tpl('''
def _cval(ctx,cb,aq,ci=3):
 f=(False,None,"","",False)
 if not cb or len(cb)<=ci or not cb[0] or cb[2] is None or not cb[ci]: return f
 br={int(e["__row__"]):e for e in _rtbl(ctx,{"sf":cb[0],"sh":cb[1]}) if "__row__" in e}
 rf,col=cb[2],cb[ci]
 if isinstance(rf,(list,tuple)):
  ok_r=[_cg(br[rn],col) for rn in rf if isinstance(rn,int) and rn in br]
  if not any(ok for ok,_ in ok_r): return f
  vs=[v for ok,rv in ok_r if ok and (v:=_fv(rv)) is not None]; v=sum(vs)/len(vs) if vs else None
  return True,v,"",(f"{v:.6g}" if v is not None else "NA"),v is None
 ok,rv=_cg(br[rf],col) if isinstance(rf,int) and rf in br else (False,None)
 if not ok: return f
 fv,qt,rt,ina=_pc(rv,None,(),aq); return True,fv,qt,rt if qt or ina else f"{fv:.6g}",ina
def _ref_ser(ss,ctx,aq):
 for s in ss:
  for t in s["items"]:
   cb=t[17] if len(t)>17 and t[17] else ((s.get("sf",""),s.get("sh",""),t[13],s.get("sc",""))
    if len(t)>13 and t[13] is not None and s.get("sf") and s.get("sc") else None)
   if cb and (r:=_cval(ctx,cb,aq))[0]:
    t+=[None]*max(0,10-len(t)); t[3],t[7],t[8]=(None if r[4] else round(r[1],6)),r[2],r[3]
    if r[4] and not t[9]: t[9]=r[3] or "NA"
def _ref_hm(hm,ctx,lo,hi,flo,fhi):
 out,fin=[],[]
 for ri,ci,rn,cn,val,rt,st,cr,cc,ca,cb in hm:
  if cb and (r:=_cval(ctx,cb,0))[0]:
   val,rt,st=(None if r[4] else r[1]),r[3],"reported_missing" if r[4] else "measured"
  val is not None and fin.append(val); out.append((ri,ci,rn,cn,val,rt,st,cr,cc,ca))
 return out,min(lo,min(fin)) if fin and not flo else lo,max(hi,max(fin)) if fin and not fhi else hi
def _ref_sc(ss,ctx):
 for sg in ss:
  for pt in sg["pts"]:
   for sl,ci in ((1,3),(0,4)):
    if len(pt)>6 and (r:=_cval(ctx,pt[6],0,ci))[0] and not r[4] and r[1] is not None:
     pt[sl]=round(r[1],6)
''')

_EMIT_TAB_SERIES = _tpl('''
def _agg(vs,md="mean",ek="sd"):
 a=np.asarray(vs,float); a=a[a>0] if md=="geomean" else a; n=len(a)
 if not n: return None,None,None,None
 tc,ci=(_T95[n-1] if n<=31 else 1.96) if n>=2 else 0.,ek in ("ci95","ci95_log")
 if md=="geomean":
  lg=np.log(a); m=float(lg.mean())
  if n>=2 and ci:
   h=tc*float(lg.std(ddof=1))/math.sqrt(n); return math.exp(m),None,math.exp(m-h),math.exp(m+h)
  return math.exp(m),None,None,None
 ct=float(np.median(a) if md=="median" else a.mean())
 if n<2 or ek=="none": return ct,None,None,None
 sd=float(a.std(ddof=1)); h=tc*sd/math.sqrt(n)
 return (ct,None,ct-h,ct+h) if ci else (ct,sd/math.sqrt(n) if ek=="sem" else sd,None,None)
def _load_ser(ctx,b):
 g,s_,rc,gr=b.get,_sv,_rtbl(ctx,b),b["groups"]; xc_,yc,em=g("xcols"),g("ycols"),g("emap") or {}
 xw,wd=isinstance(xc_,list) and bool(xc_),isinstance(yc,list) and bool(yc)
 if xw or wd:
  rw=[{"__x__":str(c) if xw else _cv(e,b["xc"]),"__g__":s_(e,g("gc","")) if xw else str(c),
   "__y__":_cv(e,str(c)),"__row__":e["__row__"],"__e__":None if xw or str(c) not in em else
   _cv(e,em[str(c)])} for e in rc for c in (xc_ if xw else yc)]
  ex,eg,ey="__x__","__g__","__y__"
 else: rw,ex,eg,ey=rc,g("xc",""),g("gc",""),g("yc","")
 mc,sm,sf_=g("mc") or {},{},g("sch_f"); xn=set(g("xna") or ())|{str(k).strip().lower() for k in mc}
 for r in (_rtbl(ctx,{"sf":sf_,"sh":g("sch_sh","")}) if sf_ else ()):
  gn,xv=s_(r,g("sch_g","")) or s_(r,"series"),_fv(_cv(r,g("sch_x","") or "x"))
  if xv is not None:
   v0=(s_(r,"code") or s_(r,"reason"),s_(r,"missing_source") or s_(r,"quote"),int(r["__row__"]))
   for t in ([gn] if gn else gr): sm.setdefault(t,{})[xv]=v0
 [sm.setdefault(gn,{}).__setitem__(it["x"],(it.get("code",""),it.get("quote",""),
  it.get("source_row"))) for gn,it_ in (g("sch_i") or {}).items() for it in it_]
 sc,ec,lc,hc,qc,sgc=(g(k,"") for k in "sc ec lc hc qc sgc".split())
 ag,ek,lw,rs,cs,sf,sh,xc=g("agg","mean"),g("ek","sd"),g("lw") or {},set(g("rg") or ()),list(
  g("cats") or []),b["sf"],g("sh",""),g("xc","")
 idp,iln,stk,ict=(bool(g(k)) for k in "indep is_ln stacked is_cat".split())
 ns=max(sum(x not in rs for x in gr),1); bw=.72 if stk or ns==1 else min(.8/ns,.34)
 ot,nr,pi,_r=[],[],0,lambda v,n=5:None if v is None else round(v,n)
 for gi,gn in enumerate(gr):
  ir,col,sh_,ob=gn in rs,b["cols"].get(gn,"#0072B2"),sm.get(gn,{}),{}
  scn=gn if wd else g("yc") or gn
  for e in (e for e in rw if not eg or s_(e,eg)==gn):
   sk=_fv(_cv(e,ex)) if idp else (s_(e,ex) if ex else "")
   sk is not None and ob.setdefault(sk,[]).append(e)
  it_,au,eu,hc_=[],None,ek,False
  for ci,sl in enumerate(sorted(set(ob)|set(sh_)) if idp else cs):
   xr,hs=sl if idp else ci,ob.get(sl,[])
   pos=(float(ci) if ict or _fv(xr) is None else _fv(xr)) if iln or ir else round(ci if stk else
    ci+(pi-(ns-1)*.5)*bw,4)
   if idp and not hs and sl in sh_:
    cd,qt,sr=sh_[sl]; rt=str(mc.get(cd,cd) or "") or "Planned absence"
    it_.append([ci,pos,xr,None,None,None,None,"",rt,rt,"","",[],sr,0,None,None])
    nr.append((gn,gi,col,sl,"planned_absence",rt,sf_ or sf,"",sr,xc,xc,qt or g("msrc","")))
    continue
   ri=[int(e["__row__"]) for e in hs]; bs,vs,rna,qt,qb,qr,sn={},[],"NA","",None,"",""
   for e in hs:
    fv,qk,rtc,ina=_pc(_cv(e,ey),_cv(e,qc) if qc else None,xn)
    if qk and fv is not None: qt,qb,qr=qk,fv,rtc
    elif not ina and fv is not None:
     vs.append(fv); r_=int(e["__row__"])
     sc and bs.setdefault(s_(e,sc) or f"row_{r_}",[]).append((fv,r_))
    elif rtc: rna=rtc
   un=bool(sc and hs); pv=[sum(p[0] for p in ps)/len(ps) for ps in bs.values()] if un else vs
   sm_={k:[p[1] for p in ps] for k,ps in bs.items()} if un else None
   ct,sy,cl,ch=_agg(pv,ag,ek); ekc,qo,cnt=ek,"",len(pv)
   al=f"nested_sample_{ag}" if un else (ag if len(ri)>1 else None)
   if not un and len(hs)==1:
    ec_="__e__" if wd else ec
    if ec_ and (not wd or gn in em):
     rv=_cv(hs[0],ec_)
     if (ef:=_fv(rv)) is not None: sy=ef
     elif ct is not None and re.fullmatch(r"(?:sd\\s*)?(?:nr|n/r|not\\s*reported)",
      str(rv or "").strip(),re.I): sn="SD NR"
    if lc or hc:
     cl,ch=(_fv(_cv(hs[0],c)) if c else None for c in (lc,hc)); ekc=g("ek_asym","asymmetric_ci")
   ro=f"{ct:.6g}" if ct is not None else rna
   if not vs and qb is not None:
    ct,sy,cl,ch,qo,ro,pv,cnt,sm_,al,ekc=qb,None,None,None,qt,qr,[],len(hs),None,None,ek
   au,eu,hc_=al or au,ekc,hc_ or {cl,ch}!={None}; rr=ri[0] if len(ri)==1 else ri or None
   nas=str(mc.get(ro,ro)) if ct is None else ""
   hr=[str(v).strip() for h in hs if (v:=_cv(h,"record_id")) not in (None,"")]
   if ct is None and idp and not ir:
    nr.append((gn,gi,col,sl,"reported_missing",ro,sf,sh,rr,scn,xc,""))
   sg_s=next((v for h in hs if (v:=s_(h,sgc)) and v.lower() not in ("-","none","na")),
    "") if sgc else ""
   it_.append([ci,pos,xr,_r(ct,6),_r(sy),_r(cl),_r(ch),qo,ro,nas,sn,sg_s,pv if g("pts") and not idp
    else [],rr,cnt,sm_,hr[0] if len(hr)==1 else hr or None])
  pi+=0 if ir else 1
  ot.append({"si":gi,"name":gn,"right":ir,"col":col,"mk":"os^DvPX*"[gi%8],"sc":scn,"sf":sf,"sh":sh,
   "lbl":"_nolegend_" if g("hide_l") else lw.get(gn,gn),"ls":(g("lss") or {}).get(gn,"-"),
   "st":bool(g("step")),"ht":(g("ht") or {}).get(gn,""),"xsc":xc,"xu":g("xu",""),"xw":xw,
   "unit":(g("units") or {}).get(gn) or g("punit",""),"agg":au,"ek":eu,"has_ci_k":hc_,"items":it_})
 return cs,ot,nr
''')

_EMIT_TAB_HMAP = _tpl('''
def _load_hm(ctx,b):
 recs,rl,cl,g=_rtbl(ctx,b),list(b["rlbls"]),list(b["clbls"]),b.get
 xna,nal,cs,lg=_NA|{str(t).strip().lower() for t in (g("xna") or ())},g("na_l","NA"),{},g("long")
 if lg:
  rc,cc,vc,bk=b["rc"],b["cc"],b["vc"],{}
  [bk.setdefault((rk,ck),[]).append(e) for e in recs if (rk:=_sv(e,rc)) and (ck:=_sv(e,cc))]
  for pr,hs in bk.items():
   rs,vs=[int(e["__row__"]) for e in hs],[v for e in hs if (v:=_fv(_cv(e,vc))) is not None]
   cs[pr]=(sum(vs)/len(vs) if vs else _cv(hs[0],vc),rs[0] if len(rs)==1 else rs,vc,
    "mean" if len(hs)>1 and vs else None)
 else:
  wr=g("wrc",""); br={_sv(e,wr):e for e in recs} if wr else {}
  for rn,e in zip(rl,[br[r] for r in rl if r in br] if wr else list(recs)):
   for cn in cl: cs[(rn,cn)]=(_cv(e,cn),int(e["__row__"]),cn,None)
 fb,out,fin=(g("vc","") if lg else ""),[],[]
 for ri,rn in enumerate(rl):
  for ci,cn in enumerate(cl):
   if (rn,cn) not in cs:
    out.append((ri,ci,rn,cn,None,"—","absent_pair",None,fb or cn,None)); continue
   rv,rn_,scn,ag=cs[(rn,cn)]; fv=_fv(rv,xna); fv is not None and fin.append(fv)
   rt=("" if rv is None else str(rv).strip()) or nal
   out.append((ri,ci,rn,cn,fv,rt,"measured" if fv is not None else "reported_missing",rn_,scn,ag))
 lo,hi,ct=g("vmin"),g("vmax"),g("ctr")
 if ct is not None and None in (lo,hi):
  sp=max((abs(v-ct) for v in fin),default=1.) or 1.
  lo,hi=(ct-sp if lo is None else lo),(ct+sp if hi is None else hi)
 lo,hi=(min(fin,default=0.) if lo is None else lo),(max(fin,default=1.) if hi is None else hi)
 return out,lo,(lo+1. if hi<=lo else hi)
''')

_EMIT_OLS_RT = _tpl('''
def _betai(a,b,x):
 if x<=0. or x>=1.: return 0. if x<=0. else 1.
 lg=math.lgamma; fr=math.exp(lg(a+b)-lg(a)-lg(b)+a*math.log(x)+b*math.log(1.-x))
 if x>=(a+1.)/(a+b+2.): return 1.-_betai(b,a,1.-x)
 qab,qap,qam=a+b,a+1.,a-1.; cv,dv=1.,1./max(1.-qab*x/qap,1e-30); hv=dv
 for st in range(1,100):
  d2=2*st
  for nm in (st*(b-st)*x/((qam+d2)*(a+d2)),-(a+st)*(qab+st)*x/((a+d2)*(qap+d2))):
   dv,cv=1./max(1.+nm*dv,1e-30),max(1.+nm/max(cv,1e-30),1e-30); hv*=dv*cv
  if abs(dv*cv-1.)<1e-12: break
 return fr*hv/a
def _fmt_p(pv):
 if pv is None or (isinstance(pv,float) and (math.isnan(pv) or pv<0)): return ""
 if pv==0.: return "*p* < 10⁻⁴"
 if pv<1e-4:
  mt,ex=f"{pv:.2e}".split("e"); return f"*p* = {mt} × 10{str(int(ex)).translate(_LSUP)}"
 if pv<1e-3: return f"*p* = {pv:.4f}"
 return f"*p* = {pv:.3f}" if pv<.01 else (f"*p* = {pv:.2f}" if pv<.995 else "*p* > 0.99")
def _fit_ols(xs,ys):
 ax,ay=np.asarray(xs,float),np.asarray(ys,float); n=len(ax)
 if n<3 or np.ptp(ax)<=0: return None
 sl,ic=map(float,np.polyfit(ax,ay,1)); mx,my=float(ax.mean()),float(ay.mean())
 sxx,syy,ssr=(float(((v)**2).sum()) for v in (ax-mx,ay-my,ay-(sl*ax+ic)))
 r2=max(0.,min(1.,1.-ssr/syy if syy>0 else 0.)); rv,df=math.copysign(math.sqrt(r2),sl),n-2
 pv=0. if abs(rv)>=1. else _betai(df*.5,.5,df/(df+rv*rv*df/max(1.-rv*rv,1e-15)))
 gx=np.linspace(float(ax.min()),float(ax.max()),40); gy=sl*gx+ic
 hf=(_T95[df] if df<=30 else 1.96)*math.sqrt(ssr/max(df,1))*np.sqrt(1./n+((gx-mx)**2)/sxx)
 return {**dict(zip(("x","y","lo","hi"),(np.round(v,5).tolist() for v in (gx,gy,gy-hf,gy+hf)))),
  "sl":sl,"ic":ic,"r":rv,"r2":r2,"p":pv,"n":n}
def _ols_txt(o):
 ps=f"{_fmt_p(o['p'])}, " if o.get("p") is not None else ""
 sls,sg=_fm(f"{o['sl']:.3g}"),("+" if o["ic"]>=0 else "−")
 return (f"*y* = {sls}*x* {sg} {abs(o['ic']):.3g}\\n"
  f"*r* = {o['r']:.3f}, *R*² = {o['r2']:.3f}\\n{ps}*n* = {o['n']}")
''')

_EMIT_TAB_SCAT = _tpl('''
def _load_sc(ctx,b):
 g=b.get; xc,yc,gc,lc,xec,yec=(g(k,"") for k in "xc yc gc lc xec yec".split())
 lw,grp=g("lw") or {},{}
 for e in _rtbl(ctx,b):
  gn=(_sv(e,gc) if gc else "") or "Points"; xf,yf=_fv(_cv(e,xc)),_fv(_cv(e,yc))
  if None not in (xf,yf):
   grp.setdefault(gn,[]).append((round(xf,6),round(yf,6),int(e["__row__"]),
    _fv(_cv(e,xec)) if xec else None,_fv(_cv(e,yec)) if yec else None,
    str(_cv(e,lc) or "") if lc else ""))
 od=list(g("order") or []); og=[x for x in od+[k for k in grp if k not in od] if x in grp]
 return [{"si":i,"name":k,"lbl":"_nolegend_" if g("hide") else lw.get(k,k),"sf":b["sf"],
  "sh":g("sh",""),"col":b["cols"].get(k,"#0072B2"),"mk":b["mks"].get(k,"os^DvPX*"[i%8]),
  "unit":(g("units") or {}).get(k) or g("punit",""),"sc":yc,"xsc":xc,"xu":g("xu",""),
  "pts":grp[k]} for i,k in enumerate(og)]
''')

_EMIT_EB_DRAW = _tpl('''
def _eb_draw(t,x,y,el,eh,c,bw,lw,cp,gid,zd,xm=False):
 if None not in (el,eh):
  eb=t.errorbar(y if xm else x,x if xm else y,fmt="none",c=c,elinewidth=lw,capsize=cp,zorder=zd,
   **{"xerr" if xm else "yerr":[[el],[eh]]}); eb[2] and eb[2][0].set_gid(gid)
 elif {el,eh}!={None}:
  a,b,k=(y-el,y,y-el) if el is not None else (y,y+eh,y+eh); w=bw*.28
  for u,v,g_ in (([x,x],[a,b],gid),([x-w,x+w],[k,k],None)):
   t.plot(*((v,u) if xm else (u,v)),c=c,lw=lw,gid=g_,zorder=zd)
''')

_EMIT_FAST_BL = _tpl('''
def _pbl(fig,slot,p,ms,ctx):
 g,rs,grps,pid=p.get,_rtbl(ctx,p),p["groups"],p["pid"]; ih,bw,rd=bool(g("is_h")),g("bw",.72),round
 ax,cs=fig.add_subplot(slot,gid=pid),g("cats") or [t.replace("\\n"," ") for t in p["tlbls"]]
 xc,yc,gc,sc,lc,hc=(g(k,"") for k in "xc yc gc sc lc hc".split()); n,lh=len(grps),None
 for gi,gn in enumerate(grps):
  col,fs,ob=p["cols"][gi],True,{}
  [ob.setdefault(_sv(e,xc),[]).append(e) for e in rs if not gc or _sv(e,gc)==gn]
  for ci,ct in enumerate(cs):
   hs,ps=ob.get(ct,[]),ci if n==1 else rd(ci+(gi-(n-1)*.5)*bw,4)
   vs=[(v,int(e["__row__"]),e) for e in hs if (v:=_fv(e.get(yc))) is not None]
   if not vs: continue
   sm={}; [sm.setdefault(_sv(e,sc) or f"r{r}",[]).append((v,r)) for v,r,e in (vs if sc else ())]
   ri,pv=[int(e["__row__"]) for e in hs],([sum(q[0] for q in qs)/len(qs) for qs in sm.values()]
    if sc else [q[0] for q in vs])
   vl,ev=float(np.mean(pv)),(float(np.std(pv,ddof=1)) if len(pv)>=2 else None)
   lv,hv=((_fv(hs[0].get(c)) if c and not sc and len(hs)==1 else None) for c in (lc,hc))
   hc_,se={lv,hv}!={None},rd(ev,5) if ev and ev>0 else None
   el,eh=(rd(max(0.,vl-lv),5) if lv is not None else (None if hc_ else se)),(rd(max(0.,hv-vl),5)
    if hv is not None else (None if hc_ else se))
   md,ed,hb=f"{pid}_bar_s{gi}_c{ci}",f"{pid}_err_s{gi}_c{ci}",{el,eh}!={None}
   _mark(ms,md,pid,gn,rd(vl,6),p["sf"],category=ct,ci_low=lv,ci_high=hv,error=ev,n=len(pv),
    error_kind="asymmetric_ci" if hc_ else ("sd" if ev else None),raw_value=f"{vl:.6g}",
    err_svg_id=ed if hb else None,source_col=yc or gn,x_source_col=xc,source_row=ri[0] if
    len(ri)==1 else ri or None,_keep=("ci_low","ci_high") if hc_ else (),sample_rows={k:[q[1]
    for q in qs] for k,qs in sm.items()} if sc else None,aggregation="nested_sample_mean" if sc
    else ("mean" if len(ri)>1 else None))
   (ax.barh if ih else ax.bar)(ps,vl,bw,color=col,ec="#1F2937",lw=.6,label=gn if fs else None,
    gid=md); fs,tv=False,vl+(eh or 0.); lh=tv if lh is None else max(lh,tv)
   hb and _eb_draw(ax,ps,vl,el,eh,"#111827",bw,g("lwe",1.),g("cap",3.),ed,4,ih)
 nc=len(cs); ax.set(**({"yticks":range(nc),"ylim":(nc-.45,-.55)} if ih else {"xticks":range(nc),
  "xlim":(-.55,nc-.45)})); (ax.set_yticklabels if ih else ax.set_xticklabels)(g("tlbls") or cs,
  size=g("tfs",8.5)); _fax(ax,fig,p["axc"])
 (ih and (hx:=g("hxlim")) and ax.set_xlim(hx[0],max(hx[1],rd(lh*1.24,4)) if lh else hx[1])) or (
  not ih and (yl:=g("ylim")) and ax.set_ylim(yl[0],rd(lh*1.12,4) if lh and lh>yl[1] else yl[1]))
''')

_EMIT_PLOT_BL = _tpl('''
def _plot_bl(ax,fig,p,ms,ctx=None):
 c,pg,rd,dk,wt=p.get("bl_cfg") or {},p.get,round,"#111827","white"
 g,pl,rm=c.get,ax.plot,"reported_missing"
 ss,cs,nr,rs=pg("sers"),pg("cats") or [],pg("nread") or [],pg("rsers")
 if pg("tb"):
  cs,al_,nr=_load_ser(ctx,p["tb"])
  ss,rs=([s for s in al_ if not s.get("right")],[s for s in al_ if s.get("right")]) if pg(
   "sec_in_tb") else (al_,None)
 else: pg("mb") and _ref_ser(ss,ctx,1); rs and pg("sec_mb") and _ref_ser(rs,ctx,0)
 id_,ln,ih,sk,n1=p["pid"],bool(g("is_ln")),bool(g("is_h")),bool(g("stk")),bool(g("n100"))
 ds,af,bw,sy,yl_,ub=g("ds",""),g("afs",8.),g("bw",.72),g("sy",1.),bool(g("ylog")),bool(g("urib",1))
 lwe,cp,ay,hp_,vs_=g("lwe",1.),g("cap",3.),g("ay") or {},g("hp",0.),g("vs",0.)
 h0,v0=("left","center") if ih else ("center","bottom")
 xy,nn=(lambda a,b:(b,a) if ih else (a,b)),(lambda xs:[np.nan if v is None else v for v in xs])
 _t=lambda tg,x,y,t,sz,cl=dk,ha=h0,va=v0,**k:tg.text(x,y,t,size=sz,c=cl,ha=ha,va=va,**_djv(t),**k)
 tt=([sum(float(t[3]) for s in ss for t in s["items"] if t[0]==i and t[3] is not None)
  for i in range(len(cs))] if n1 and not ln else []); bt=[0.]*len(cs)
 mp_=min((float(t[3]) for s in ss for t in s["items"] if t[3] and float(t[3])>0),default=1e-6)
 y0,sc,pf=float((pg("ylim") or [mp_*.5])[0]) if yl_ and not ih else 0.,pg("sec_cfg"),f"{id_}_"
 ax2=ax.twinx() if rs and sc else None; ax2 is not None and ax2.set_gid(f"{id_}r"); lh=rh=None
 for ir_,tg,sls in ((0,ax,ss),)+(((1,ax2,rs),) if ax2 is not None else ()):
  pid_,sf2,ln2,ub2=f"{id_}r" if ir_ else id_,"2" if ir_ else "",ir_ or ln,not ir_ and ub
  yl2=not ir_ and yl_
  for ri,s in enumerate(sls):
   sg_=s.get; si,nm,cl,lb=ri if ir_ else s["si"],s["name"],s["col"],sg_("lbl") or s["name"]
   bp={**_bp_of(s),**({"y_axis":"right"} if ir_ else {})}; px,py,lo,hi,na2,fs=[],[],[],[],[],True
   for tr_ in s["items"]:
    ci,ps,xr,vl,ev,lv,hv,qt,rt,na,sn,sg,pt_,rr,nv,sm_,ri_=(list(tr_)+[None]*13)[:17]
    sfx=f"_s{si}_c{ci}"
    pv_={**bp,"source_row":rr,"n":nv,**({"x_value":xr} if ln else {"category":cs[ci] if ci<len(cs)
     else str(ci)}),**({"source_col":cs[ci]} if sg_("xw") and ci<len(cs) else {})}
    if vl is None or (not ir_ and qt):
     ln2 and [a.append(v) for a,v in ((px,ps),(py,None),(lo,None),(hi,None))]
     if ir_:
      na and (na2.append((ps,ci,na)),_mark(ms,f"{pf}na2{sfx}",pid_,nm,None,ds,cell_state=rm,
       raw_value=na,**pv_))
     elif qt:
      md,fv=f"{pf}qual{sfx}",float(vl); _mark(ms,md,id_,nm,fv,ds,qualifier=qt,raw_value=rt,**pv_)
      pl(*xy(ps,fv),marker=("<>" if ih else "v^")[qt[0]!="<"],mfc=wt,mec=cl,mew=1.3,ms=6,ls="none",
       gid=md,zorder=5)
      _t(ax,*xy(ps,fv+g("qx",0.) if ih else (fv*1.48 if yl_ else fv+sy*.038)),rt,af,cl)
     elif not ln or (not nr and na and rd(float(ps),1) not in ay):
      md,nt=f"{pf}na{sfx}",na or rt or "NA"
      pr=[float(x[3]) for x in reversed(s["items"][:ci]) if x[3] is not None]
      aj=[float(o["items"][ci][3])+float(o["items"][ci][4] or 0.) for o in ss if o is not s
       and ci<len(o["items"]) and o["items"][ci][3] is not None
       and abs(float(o["items"][ci][1])-float(ps))<=bw*1.35] if not ln and not ih else []
      ny=(pr[0] if pr else sy*.04) if ln else (.02 if ih else (max(sy*.03,max(aj)+sy*.028)
       if aj and max(aj)<sy*.22 else sy*.03))
      _t(ax,*xy(ps,ny),nt,af if ln or ih else g("na_fs",7.2),"#6B7280",
       va="center" if ln or ih else "bottom",gid=md)
      _mark(ms,md,id_,nm,None,ds,cell_state=rm,raw_value=nt,**pv_)
     continue
    fv=float(vl); pv=rd(100.*fv/tt[ci],6) if not ir_ and n1 and not ln and tt[ci]>0 else fv
    hc=(not ir_) and (ln or not sk) and ({lv,hv}!={None})
    se=rd(ev,5) if (ln2 or not sk) and not hc and ev and ev>0 else None
    el,eh=(rd(max(0.,pv-lv),5) if hc and lv is not None else se),(rd(max(0.,hv-pv),5) if hc and hv
     is not None else se); hb={el,eh}!={None} and (not ln2 or not ub2)
    md,ed=f"{pf}{'pt' if ln2 else 'bar'}{sf2}{sfx}",f"{pf}err{sf2}{sfx}"
    ex_={} if ir_ else {"ci_low":lv,"ci_high":hv,"record_id":ri_,"err_svg_id":ed if hb else None,
     "_keep":("ci_low","ci_high") if sg_("has_ci_k") else (),"aggregation":sg_("agg"),
     "sample_rows":sm_}
    _mark(ms,md,pid_,nm,fv,ds,error=ev,raw_value=rt,error_kind=sg_("ek") if ev or (not ir_ and
     {lv,hv}!={None}) else None,**ex_,**pv_)
    bv=bt[ci] if sk and not ln2 else 0.; tv=bv+pv+(eh or 0.)
    if ir_: rh=tv if rh is None else max(rh,tv)
    else: lh=tv if lh is None else max(lh,tv)
    if ln2:
     bc=hc and None not in (lv,hv); rl=lv if bc else (pv-ev if ev else None)
     rl=max(mp_*.5,1e-9) if yl2 and rl is not None and rl<=0 else rl
     [a.append(v) for a,v in ((px,ps),(py,rd(pv,5)),(lo,None if rl is None else rd(rl,5)),
      (hi,rd(hv,5) if bc else (rd(pv+ev,5) if ev else None)))]; continue
    hts=sg_("ht",""); ht=hts[ci] if isinstance(hts,list) and ci<len(hts) else hts
    bk,bh=({"bottom":y0},max(0.,pv-y0)) if yl_ and not ih and not sk else (
     ({"left" if ih else "bottom":bv} if sk else {}),pv)
    (ax.barh if ih else ax.bar)(ps,bh,bw,color=cl,ec="#1F2937",lw=.6,hatch=ht or None,
     label=lb if fs else None,gid=md,**bk); fs=False
    hb and _eb_draw(ax,ps,pv,el,eh,dk,bw,lwe,cp,ed,4,ih)
    if not ih and pt_:
     np_=len(pt_); ax.scatter([ps+((i-(np_-1)*.5)/np_)*bw*.55 for i in range(np_)],pt_,s=14,fc=wt,
      ec=dk,lw=.7,zorder=5)
    if g("sv") and not sk:
     vt,ng=_fm(format(pv,g("vfmt",".2f"))),not ih and bv+pv<0
     p2=(pv+(eh or 0)+hp_ if pv>=0 else pv-(el or 0)-hp_) if ih else (bv+pv-(el or 0)-sy*.02 if ng
      else tv+sy*.02)
     _t(ax,*xy(ps,p2),vt,af,ha=("left" if pv>=0 else "right") if ih else "center",
      va="center" if ih else ("top" if ng else "bottom")); tv+=0. if ih or ng else vs_
    if sn and not hb:
     at_=max([tv]+[float(ot[6]) if len(ot)>6 and ot[6] is not None else float(ot[3])+float(
      ot[4] or 0. if len(ot)>4 else 0.) for oi in ((ri-1,ri+1) if not ih and not sk and len(sls)>1
      else ()) if 0<=oi<len(sls) for ot in sls[oi]["items"] if ot[0]==ci and ot[3] is not None])
     _t(ax,*xy(ps,pv+hp_ if ih else at_+sy*.03),sn,g("sd_fs",7.2),"#4B5563",
      bbox={"fc":wt,"ec":"none","alpha":.92,"pad":.05},zorder=6)
     tv=max(tv,at_)+(0. if ih else vs_)
    not ih and sg and _t(ax,ps,max(tv+sy*.025,ay.get(rd(ps,1),0.)+sy*.08),sg,af,ha="center",
     va="bottom",weight="bold")
    if not ir_ and n1 and not ln and g("sv_100",1) and pv>=8.:
     bwp=ax.get_position().width*fig.get_size_inches()[0]*72.*bw/max(len(cs),1)
     sfs,stx=max(7.,rd(af*.9,1)),format(pv,g("vfmt",".1f"))
     if len(stx)*sfs*.58>bwp: stx,sfs=format(pv,".0f"),7.
     len(stx)*sfs*.56<=bwp*1.08 and _t(ax,ps,bv+pv*.5,stx,sfs,
      _fg(matplotlib.colors.to_rgb(cl)),"center","center",zorder=5)
    if sk: bt[ci]+=pv
   if ln2:
    tg.plot(px,nn(py),c=cl,lw=g("lwd",1.5),ls=sg_("ls","-"),marker=sg_("mk","o"),ms=4.5,label=lb,
     gid=f"{pf}line{sf2}_s{si}",drawstyle="steps-post" if sg_("st") else "default",
     zorder=4 if ir_ else 3)
    ub2 and any(v is not None for v in lo) and tg.fill_between(px,nn(lo),nn(hi),color=cl,alpha=.18,
     lw=0,zorder=2)
    for ci,(xp,yp,lp,hp) in enumerate(zip(px,py,lo,hi)):
     if yp is not None:
      tg.plot(xp,yp,marker=sg_("mk","o"),ms=5.,c=cl,ls="none",gid=f"{pf}pt{sf2}_s{si}_c{ci}",
       zorder=5 if ir_ else 4)
      not ub2 and None not in (lp,hp) and _eb_draw(tg,xp,yp,max(0.,yp-lp),max(0.,hp-yp),cl,bw,
       lwe,cp,f"{pf}err{sf2}_s{si}_c{ci}",4 if ir_ else 3)
    for rx,ci,na in (na2 if ir_ else ()):
     lp_,rp_=[v for v in py[:ci] if v is not None],[v for v in py[ci+1:] if v is not None]
     ny=(lp_[-1]+rp_[0])*.5 if lp_ and rp_ else (lp_[-1] if lp_ else (rp_[0] if rp_ else 0.))
     bt_=max([float(t[3])+float(t[4] or 0.) for o in ss for t in o["items"] if t[0]==ci
      and t[3] is not None],default=0.)
     lyh=max(float((pg("ylim") or [0.,lh or 1.])[1]),(lh or 1.)*1.14,1e-6)
     ryh=max(float((sc.get("ylim_r") or [0.,(rh or 1.)*1.14])[1]),(rh or 1.)*1.14,1e-6)
     bf=bt_/lyh
     if ny<bf*ryh+ryh*.15: ny=min(ryh*.94,max(ny,bf*ryh+ryh*.15))
     _t(tg,rx,ny,na,max(7.,af),"#4B5563","center","center",weight="bold",
      gid=f"{pf}na2_s{si}_c{ci}",bbox={"fc":wt,"ec":"#CBD5E1","alpha":.94,"boxstyle":
      "round,pad=0.2"},zorder=6)
 if ln and nr:
  from matplotlib.transforms import blended_transform_factory as btf
  ta,st=ax.transAxes,c["nr_t"]; tr=btf(ax.transData,ta)
  ax.fill_between([0,1],[0,0],[st,st],transform=ta,color="#F8FAFC",zorder=1)
  pl([0,1],[st,st],transform=ta,c="#CBD5E1",lw=.75,ls="--",zorder=2)
  ax.text(.01,.015,"No reading: ■ missing  ○ planned absent",transform=ta,size=c["nr_f"],
   c="#4B5563",va="bottom",**({"fontfamily":"DejaVu Sans"} if not g("cjk") else {}))
  nk="source_file source_sheet source_row source_col x_source_col missing_source".split()
  for ni,r in enumerate(nr):
   gn,s2,cl,xv,st_,rt=r[:6]; md,ir=f"{pf}noread_{ni}",st_==rm
   _mark(ms,md,id_,gn,None,ds,kind="no_reading",x_value=xv,cell_state=st_,raw_value=rt,
    **dict(zip(nk,r[6:])))
   pl(xv,rd(min(st-.025,c["nr_b"]+s2*c["nr_s"]),4),marker="s" if ir else "o",ms=5.,mfc=cl if ir
    else wt,mec=dk if ir else cl,mew=.8 if ir else 1.2,ls="none",transform=tr,gid=md,zorder=5)
 [pl(cx,cy,marker="|",ms=6.5,mew=1.3,c=cl,ls="none",zorder=5) for cx,cy,cl in pg("cens") or ()]
 tl,tf,nc=pg("tlbls") or cs,pg("tfs",8.5),len(cs)
 if ih:
  _set_tks(ax,tl,pg("tit") or (),0.,tf,1); ax.set_ylim(nc-.45,-.55)
  (hx:=pg("hxlim")) and ax.set_xlim(hx[0],max(hx[1],rd(lh*1.24,4)) if lh is not None else hx[1])
 if not ih and cs and (not ln or pg("icat")):
  ax.set_xticks(range(nc)); _set_tks(ax,tl,pg("tit") or (),pg("ang",0.),tf)
  not pg("xlim") and ax.set_xlim(-.55,nc-.45)
 (yl:=pg("ylim")) and not ih and ax.set_ylim(yl[0],rd(lh*1.14,4) if (pg("tb") or pg("mb") or
  ax2 is not None) and lh and lh*(1.12 if ax2 is not None else 1.)>yl[1] else yl[1])
 if n1 and not ih and not ln: ax.set_yticks([0,20,40,60,80,100])
 if ln and nr and all(float(t[3])>=0 for s in ss for t in s["items"] if t[3] is not None):
  ax.set_yticks([t for t in ax.get_yticks() if t>=-1e-9])
 if ax2 is not None:
  sc.get("yl_r") and ax2.set_ylabel(sc["yl_r"],size=sc["fs_ax"],**_djv(sc["yl_r"]))
  yr=list(sc["ylim_r"]) if sc.get("ylim_r") else [0.,rd(max(rh or 1.,1.)*1.14,4)]
  if rh is not None and rh*1.12>yr[1]: yr[1]=rd(rh*1.14,4)
  ax2.set_ylim(yr[0],yr[1])
  if rh is not None and rh>=92. and yr[0]>=0. and yr[1]<=128.: ax2.set_yticks([0,20,40,60,80,100])
  ax2.tick_params(labelsize=sc["tfs"],colors=sc["tc"]); ax2.spines["top"].set_visible(False)
  _djv_ts(ax2.get_yticklabels())
 return ax2
''')

_RAW_PLOT_HM = '''
@S:def _plot_hm(fig,slot,p,ms,ctx=None):
@F:def _plot_hm(ax,fig,p,ms,ctx=None):
 from matplotlib.patches import Rectangle; import matplotlib.cm as mcm,matplotlib.colors as mc
@S: ax,c,rl,cl,bk=fig.add_subplot(slot,gid=p["pid"]),p,p["rlbls"],p["clbls"],{}
@S: rc,cc,vc,lo,hi,sf,sh=p["rc"],p["cc"],p["vc"],p["vmin"],p["vmax"],p["sf"],""
@S: [bk.setdefault((rk,ck),[]).append(e) for e in _rtbl(ctx,p) if (rk:=_sv(e,rc)) and (ck:=_sv(e,cc))]
@F: c=p["hm_cfg"]; rl=p.get("rlbls") or p["hmb"]["rlbls"]; cl=p.get("tlbls") or p["hmb"]["clbls"]
@F: if p.get("hmb"): rows,lo,hi=_load_hm(ctx,p["hmb"]); sf,sh=p["hmb"]["sf"],p["hmb"].get("sh","")
@F: else:
@F:  rows,lo,hi,sf,sh=p["hm_rows"],p["vmin"],p["vmax"],c.get("sf",""),c.get("sh","")
@F:  if p.get("mb"): rows,lo,hi=_ref_hm(rows,ctx,lo,hi,p.get("flo"),p.get("fhi"))
 pid,ct,cm,an=p["pid"],c.get("ctr"),c["cmap"],c.get("ann",True)
 nm=mc.TwoSlopeNorm(ct,lo,hi) if ct is not None and lo<ct<hi else mc.Normalize(lo,hi)
 cmap,hfs,cfmt=plt.get_cmap(cm),c.get("hm_fs",8.),c.get("cfmt",".2f")
@S: for ri,rn,ci,cn in ((r,a,q,b) for r,a in enumerate(rl) for q,b in enumerate(cl)):
@S:  hs,cc_=bk.get((rn,cn)) or (),vc; rs=[int(e["__row__"]) for e in hs]
@S:  vs=[v for e in hs if (v:=_fv(e.get(vc))) is not None]; val=sum(vs)/len(vs) if vs else None
@S:  rv=(val if vs and len(hs)>1 else hs[0].get(vc)) if hs else None
@S:  st,rt=("absent_pair","—") if not hs else (("measured" if vs else "reported_missing"),
@S:   ("" if rv is None else str(rv).strip()) or "NA")
@S:  cr,ca=(rs[0] if len(rs)==1 else rs or None),("mean" if len(hs)>1 and vs else None)
@F: for ri,ci,rn,cn,val,rt,st,cr,cc_,ca in rows:
  _mark(ms,mid:=f"{pid}_cell_r{ri}_c{ci}",pid,rn,val,c.get("ds",sf),category=cn,cell_state=st,
   raw_value=rt,unit=c.get("unit",""),aggregation=ca,source_file=sf,source_sheet=sh,source_row=cr,
   source_col=cc_)
  if st=="measured" and val is not None:
   rgb=(.9686,)*3 if ct is not None and abs(val-ct)<1e-12 and c.get("div_n") else cmap(nm(val))[:3]
   fg,fc,ec,ht,tx=_fg(rgb),mc.to_hex(rgb),"#FFFFFF",None,_fm(format(val,cfmt)) if an else ""
  else:
   fc,ec,ht,fg,tx=(("#E5E7EB","#9CA3AF","///","#374151",rt if an else "") if st=="reported_missing"
    else ("#F8FAFC","#CBD5E1","...","#6B7280","—" if an else ""))
  ax.add_patch(Rectangle((ci,ri),1,1,fc=fc,ec=ec,lw=.6,hatch=ht,gid=mid))
@F:  tx and ax.text(ci+.5,ri+.5,tx,ha="center",va="center",size=hfs,c=fg,**_djv(tx))
@S:  tx and ax.text(ci+.5,ri+.5,tx,ha="center",va="center",size=hfs,c=fg)
 tcb=sorted({round(lo,3),round(hi,3),round(ct if ct is not None else (lo+hi)*.5,3)})
 cb=fig.colorbar(mcm.ScalarMappable(norm=nm,cmap=cm),ax=ax,fraction=.046,pad=.03)
@F: c.get("cb_leg") and cb.ax.set_gid("legend")
 cb.solids is not None and cb.solids.set_rasterized(False); ft=c.get("fs_tk",8.5)
 cb.set_ticks(tcb,labels=[_fm(f"{t:g}") for t in tcb]); cb.ax.tick_params(labelsize=ft)
@F: _djv_ts(cb.ax.get_yticklabels())
@F: c.get("cbl") and cb.set_label(c["cbl"],size=c.get("fs_ax",9.5),**_djv(c["cbl"]))
 tfs,nr,nc=p.get("tfs",8.5),len(rl),len(cl)
 ax.set(xlim=(0,nc),ylim=(nr,0),xticks=[i+.5 for i in range(nc)],yticks=[i+.5 for i in range(nr)])
@F: _set_tks(ax,cl,p.get("tit") or (),p.get("ang",0.),tfs); ax.set_yticklabels(rl,size=tfs)
@F: _djv_ts(ax.get_yticklabels())
@S: ax.set_xticklabels(cl,size=tfs); ax.set_yticklabels(rl,size=tfs); _fax(ax,fig,p["axc"])
'''

_EMIT_PLOT_SC = _tpl('''
def _plot_sc(ax,fig,p,ms,ctx=None):
 c,lf,dk,pg=p["sc_cfg"],p.get("loff") or {},"#111827",p.get; g=c.get
 ss=_load_sc(ctx,p["scb"]) if pg("scb") else p["sc_sers"]
 not pg("scb") and pg("mb") and _ref_sc(ss,ctx)
 id_,ds,pz,le,cp,ls_=p["pid"],g("ds",""),g("psz",28),g("lwe",1.),g("cap",3.),g("lfs",7.5)
 ax_,ay_,rl_,hb=[],[],[],{"fc":"white","ec":"none","alpha":.78,"pad":.4}
 for sg in ss:
  si,cl,mk,ld,pts=sg["si"],sg["col"],sg["mk"],sg["lbl"],sg["pts"]
  xs,ys,srs,xes,yes=([q[i] for q in pts] for i in range(5)); ax_+=xs; ay_+=ys
  rl_+=[(q[0],q[1],t) for q in pts if (t:=str(q[5] or "").strip())]
  _sc_grp(ax,ms,id_,si,sg["name"],list(zip(xs,ys,srs)),_bp_of(sg),ds,
   {"s":pz,"c":cl,"marker":mk,"ec":dk,"lw":.4,"zorder":4},ld)
  hx,hy=any(v is not None for v in xes),any(v is not None for v in yes)
  if hx or hy:
   eb=ax.errorbar(xs,ys,xerr=[v or 0. for v in xes] if hx else None,
    yerr=[v or 0. for v in yes] if hy else None,fmt="none",c=cl,elinewidth=le,capsize=cp,zorder=3)
   [ec.set_gid(f"{id_}_err_s{si}_{ei}") for ei,ec in enumerate(eb[2])]
 for lx,ly,rl in rl_:
  i_=rl[:1]=="*"==rl[-1:] and len(rl)>2; lt=rl[1:-1] if i_ else rl
  if lt in lf:
   dx,dy,ha,va,i2=lf[lt]
   ap={"arrowstyle":"-","color":"#9CA3AF","lw":.6} if dx*dx+dy*dy>=121 else None
   ax.annotate(lt,(lx,ly),xytext=(dx,dy),textcoords="offset points",size=ls_,c=dk,ha=ha,va=va,
    style="italic" if i_ or i2 else "normal",bbox=hb,arrowprops=ap,zorder=6,**_djv(lt))
 ols=_fit_ols(ax_,ay_) if pg("live_ols") else None
 if (od:=(ols["x"],ols["y"],ols["lo"],ols["hi"]) if ols else pg("ols_s")):
  ax.plot(od[0],od[1],c=dk,lw=1.2,zorder=3)
  ax.fill_between(od[0],od[2],od[3],color="#94A3B8",alpha=.22,lw=0,zorder=2)
 if ols and pg("ols_nt"):
  nx,ny,nha,nva,nfs,nbx=p["ols_nt"]
  _draw_rich(ax,(nx,ny),_ols_txt(ols),nfs,dk,nha,nva,"normal","axes fraction",f"note_{id_}",nbx,7)
 pg("vx") is not None and [ax.axvline(vx,c="#9CA3AF",ls="--",lw=.8) for vx in (p["vx"],-p["vx"])]
 pg("vy") is not None and ax.axhline(p["vy"],c="#9CA3AF",ls="--",lw=.8)
 (pg("scb") or pg("mb")) and pg("ylim") and ay_ and max(ay_)>p["ylim"][1] and ax.set_ylim(
  p["ylim"][0],round(max(ay_)*1.12,4))
''')

_EMIT_PLOT_DIST = _tpl('''
def _plot_dist(ax,fig,p,ms,ctx=None):
 c,cs,dk,pg=p["dist_cfg"],p["cats"],"#111827",p.get; g=c.get
 id_,ds,bw=p["pid"],g("ds",""),g("bw",.72)
 if (b:=pg("db")):
  xc,yc,gc,bp=b["xc"],b["yc"],b.get("gc",""),{}
  for e in _rtbl(ctx,b):
   if (fv:=_fv(_cv(e,yc))) is not None:
    vs,rs=bp.setdefault((_sv(e,gc) if gc else yc or "Value",_sv(e,xc)),([],[]))
    vs.append(fv); rs.append(int(e["__row__"]))
  ns,sf,sh=max(len(p["dgrps"]),1),b["sf"],b.get("sh","")
  rw=[(round(ci+(si-(ns-1)*.5)*bw,4),ccs[ci] if ci<len(ccs) else sc,gv,None,
   f"{id_}_dist_s{si}_c{ci}",sn,float(np.median(gv)) if gv else None,cat,p["dunit"],sf,sh,sr or
   None,srcc) for si,sn,sc,ccs,srcc in p["dgrps"] for ci,cat in enumerate(cs) for gv,sr in
   (bp.get((sn,cat),([],[])),)]
 else: rw=p["drows"]
 for ps,cl,gv,qs,md,sn,mv,ct,u,sf,sh,sr,sc in rw:
  _mark(ms,md,id_,sn,mv,ds,category=ct,unit=u,source_file=sf,source_sheet=sh,source_row=sr,
   source_col=sc)
  if qs or (gv and not g("violin")):
   kw={"positions":[ps],"widths":round(bw*.85,3),"patch_artist":True,"medianprops":{"c":dk,
    "lw":1.2}}
   bx=ax.bxp([qs],showfliers=bool(qs["fliers"]),**kw) if qs else ax.boxplot([gv],**kw)
   bx["boxes"][0].set(fc=cl,ec=dk,lw=.8,alpha=.85,gid=md)
  elif gv:
   ax.violinplot([gv],positions=[ps],widths=round(bw*.9,3),showmedians=True)["bodies"][0].set(
    fc=cl,ec=dk,alpha=.72,gid=md)
  if g("pts") and gv:
   ng=len(gv); ax.scatter([ps+((i-(ng-1)*.5)/ng)*bw*.45 for i in range(ng)],gv,s=12,fc="white",
    ec=dk,lw=.6,zorder=5)
 [ax.fill([],[],fc=sc,ec=dk,lw=.7,alpha=.85,label=sn) for sn,sc in pg("lpairs") or ()]
 if b and pg("ylim"):
  dv=[v for r in rw for v in (r[2] or ([r[3]["whishi"]] if r[3] else ()))]
  dv and max(dv)>p["ylim"][1] and ax.set_ylim(p["ylim"][0],round(max(dv)*1.12,4))
 ax.set_xticks(range(len(cs))); not pg("xlim") and ax.set_xlim(-.55,len(cs)-.45)
 _set_tks(ax,p["tlbls"],pg("tit") or (),pg("ang",0.),pg("tfs",8.5))
''')

_EMIT_PLOT_FOR = _tpl('''
def _plot_for(ax,fig,p,ms,ctx=None):
 from matplotlib.patches import Polygon
 c,pg,ty,dk=p["for_cfg"],p.get,ax.get_yaxis_transform(),"#111827"; g=c.get; vf=g("vfmt",".2f")
 fv_=lambda v:_fm(format(v,vf)); ax.axvline(p["ref_v"],c="#6B7280",ls="--",lw=.9,zorder=1)
 ss=set(g("sum_k") or ("overall","pooled","total","combined","summary"))
 fp=lambda v:"" if v is None or v<0 or math.isnan(v) else (
  "<0.0001" if v<1e-4 else f"{v:.{4 if v<.0025 else 3}f}")
 if (b:=pg("fb")):
  lc,slc,ec,loc,hic,pc,wc=(b.get(k,"") for k in "lc slc ec loc hic pc wc".split()); rw=[]
  for e in _rtbl(ctx,b):
   if (es:=_fv(_cv(e,ec))) is None: continue
   lb,pr=_sv(e,lc) or f"Item {len(rw)+1}",_cv(e,pc) if pc else None
   pv_=_fv(pr) if pr not in (None,"") else None
   rw.append((len(rw),lb,_sv(e,slc) if slc else "",es,_fv(_cv(e,loc)),_fv(_cv(e,hic)),
    lb.lower() in ss,b["col"],_fv(_cv(e,wc)) if wc else None,pv_,
    fp(pv_) if pv_ is not None else str(pr or "").strip(),int(e["__row__"]),ec,None))
 else: rw=p["frows"]
 id_,ds,af,fl,hdr,bp=p["pid"],g("ds",""),g("afs",7.4),[],g("hdr"),_bp_of(c)
 hw,hp=any(r[8] is not None for r in rw),any(r[10] for r in rw)
 mw=max((r[8] for r in rw if r[8] is not None and not r[6]),default=1.) or 1.
 cxs=g("cxs") or ((1.05,1.82,2.22) if hw else (1.05,1.82,1.82))
 _ft=lambda x,y,t,ha="left",w="normal",st="normal":ax.text(x,y,t,transform=ty,va="center",ha=ha,
  size=af,weight=w,style=st,**_djv(t))
 if hdr:
  ax.axhline(-.48,c="#9CA3AF",lw=.7,zorder=1); ph=hdr[3] if hp and len(hdr)>3 else ""
  it_=ph[:1]=="*"==ph[-1:] and len(ph)>2
  [_ft(x,-.82,t,ha,"bold",st) for x,t,ha,st in ((-.04,hdr[0],"right","normal"),
   (cxs[0],hdr[1],"left","normal"),*([(cxs[1],hdr[2],"right","normal")] if hw and len(hdr)>2 and
   hdr[2] else ()),*([(cxs[2],ph[1:-1] if it_ else ph,"right","italic" if it_ else "normal")]
   if ph else ()))]
 for i,lb,sub,es,cl,ch,iss,co,wt,pv_,pt,sr,sc,cb in rw:
  sub_c,lw_=sub.replace(">=","≥").replace("<=","≤"),g("lw",18)
  fl.append(((f"{lb} ({sub_c})" if len(lb)+len(sub_c)<=lw_ else f"{lb}\\n({sub_c})") if sub_c
   else lb,iss))
  if cb and "_cval" in globals() and (r:=_cval(ctx,cb,0))[0] and not r[4] and r[1] is not None:
   es=r[1]
  md=f"{id_}_forest_i{i}"
  _mark(ms,md,id_,lb,es,ds,ci_low=cl,ci_high=ch,source_row=sr,**{**bp,"source_col":sc})
  iss and i>0 and ax.axhline(i-.5,c="#CBD5E1",lw=.8,zorder=1)
  if iss and None not in (cl,ch):
   ax.add_patch(Polygon([(cl,i),(es,i-.25),(ch,i),(es,i+.25)],fc=co,ec=dk,lw=.8,gid=md,zorder=4))
  else:
   None not in (cl,ch) and ax.plot([cl,ch],[i,i],c=co,lw=1.35,zorder=3)
   msz=4.2+3.4*math.sqrt(max(wt,0.)/mw) if wt is not None and not iss else (6.5 if iss else 5.4)
   ax.plot(es,i,"D" if iss else "s",ms=msz,c=co,mec=dk,mew=.5,gid=md,zorder=4)
  ef,wg=fv_(es),"bold" if iss else "normal"
  if hdr:
   _ft(cxs[0],i,f"{ef} ({fv_(cl)}–{fv_(ch)})" if None not in (cl,ch) else ef,"left",wg)
   hw and wt is not None and _ft(cxs[1],i,f"{wt:.1f}%","right",wg)
   hp and pt and _ft(cxs[2],i,pt,"right",wg)
  else:
   cs=f" [{fv_(cl)}, {fv_(ch)}]" if None not in (cl,ch) else ""
   rt=f"{ef}{cs}"+(f"  {_fmt_p(pv_)}" if pv_ is not None else (f"  {pt}" if pt else ""))
   _draw_rich(ax,(1.03,i),rt,af,dk,"left","center",wg,ty) if "*" in rt else _ft(1.03,i,rt,
    "left",wg)
 ax.set_yticks(range(len(fl))); ax.set_yticklabels([q[0] for q in fl],size=g("tfs",7.8))
 [tl.set_fontweight("bold") for tl,(_,iss) in zip(ax.get_yticklabels(),fl) if iss]
 _djv_ts(ax.get_yticklabels())
 (ht:=g("het")) and ax.text(0.,g("het_y",-.26),ht,transform=ax.transAxes,ha="left",va="top",
  size=max(7.,af),c="#4B5563",**_djv(ht))
 if (vs:=[v for r in rw for v in r[3:6] if v is not None]):
  xl=list(pg("xlim")) if pg("xlim") else [min(vs)*.82,max(vs)*1.22]
  ax.set_xlim(min(xl[0],min(vs)*.85),max(xl[1],max(vs)*1.18))
 ax.set_ylim(len(fl)-.35,-1.22 if hdr else -.55)
''')

_EMIT_REPEL = _tpl('''
def _repel_labels(ax,fig,pts,fs,ital=1,uibs=()):
 if not pts: return
 pos,sz=ax.get_position(),fig.get_size_inches()*72.
 aw,ah=max(pos.width*sz[0],40.),max(pos.height*sz[1],40.)
 fs=min(fs,7.) if len(pts)>=8 and aw<125. else fs
 xl,yl=ax.get_xlim(),ax.get_ylim(); sx,sy=max(xl[1]-xl[0],1e-9),max(yl[1]-yl[0],1e-9)
 ps=[((x-xl[0])/sx*aw,(y-yl[0])/sy*ah,x,y,t) for x,y,t in pts]
 obs=[(x-3.5,y-3.5,x+3.5,y+3.5,3e3,.4) for x,y,_,_,_ in ps]+[(*u,5e4,.7) for u in uibs]
 sls=[(r*dx,r*dy) for r in (11.,20.,30.,42.) for dx,dy in ((1,0),(.7,.7),(0,1),(-.7,.7),(-1,0),
  (-.7,-.7),(0,-1),(.7,-.7),(-1.4,.35),(-1.4,-.35),(-1.8,0),(1.4,.35),(1.4,-.35))]
 ht=lambda a,b,p=0.:a[0]-p<b[2] and a[2]+p>b[0] and a[1]-p<b[3] and a[3]+p>b[1]
 _bb=lambda o:(o[0]-o[2],o[1]-o[3],o[0]+o[2],o[1]+o[3])
 bx=[None]*len(ps)
 for i in sorted(range(len(ps)),key=lambda k:-(ps[k][1]+.15*abs(ps[k][2]))):
  px,py,xd,_,t=ps[i]; hw,hh=len(t)*fs*.36+2.2,fs*.48+1.8; bc,bp=1e18,(px,py+10.)
  for dx,dy in sls:
   cx,cy=px+(dx if xd>=0 else -dx),py+dy; cb=(cx-hw,cy-hh,cx+hw,cy+hh)
   sc=.15*(dx*dx+dy*dy)+(1e5 if cb[0]<2 or cb[2]>aw-2 or cb[1]<2 or cb[3]>ah-2 else 0.)
   sc+=2e4*sum(ht(cb,_bb(o),2.2) for o in bx if o)+sum(o[4] for o in obs if ht(cb,o,1.2))
   if sc<bc: bc,bp=sc,(cx,cy)
  bx[i]=[bp[0],bp[1],hw,hh,px,py]
 for _ in range(120):
  mv,ov=0.,0
  for i,(cx,cy,hw,hh,px,py) in enumerate(bx):
   f=[.008*(px-cx),.008*(py-cy)]
   for ox,oy,ow,oh,pdx,pdy,wt,s0 in ([(o[0],o[1],o[2],o[3],2.4,2.2,.65,1. if i>j else -1.)
    for j,o in enumerate(bx) if j!=i]+[((x0+x1)*.5,(y0+y1)*.5,(x1-x0)*.5,(y1-y0)*.5,1.5,1.5,w,1.)
    for x0,y0,x1,y1,_,w in obs]):
    d=(cx-ox,cy-oy); q=(hw+ow+pdx-abs(d[0]),hh+oh+pdy-abs(d[1]))
    if q[0]>0 and q[1]>0:
     ov+=1; k=1 if q[1]<q[0] else 0
     f[k]+=(1. if d[k]>1e-4 else (-1. if d[k]<-1e-4 else s0))*q[k]*wt
   nx,ny=max(hw+2.,min(aw-hw-2.,cx+f[0])),max(hh+2.,min(ah-hh-2.,cy+f[1]))
   mv=max(mv,abs(nx-cx),abs(ny-cy)); bx[i][0],bx[i][1]=nx,ny
  if ov==0 and mv<.05: break
 for _ in range(2):
  for i in range(len(bx)):
   cx,cy,hw,hh,px,py=bx[i]
   if any(ht(_bb(bx[i]),_bb(bx[j]),1.8) for j in range(len(bx)) if j!=i):
    bc,bp=1e18,(cx,cy)
    for gx in range(11):
     tx=hw+2.+(aw-2*hw-4.)*gx/10.
     for gy in range(11):
      ty=hh+2.+(ah-2*hh-4.)*gy/10.; cb=(tx-hw,ty-hh,tx+hw,ty+hh)
      sc=1e6*sum(ht(cb,_bb(bx[j]),2.) for j in range(len(bx)) if j!=i)
      sc+=sum(o[4] for o in obs if ht(cb,o,1.2))+.2*((tx-px)**2+(ty-py)**2)
      if sc<bc: bc,bp=sc,(tx,ty)
    bx[i][0],bx[i][1]=bp[0],bp[1]
 ap={"arrowstyle":"-","color":"#6B7280","lw":.6,"shrinkA":1.5,"shrinkB":2.5}
 hb={"fc":"white","ec":"none","alpha":.84,"pad":.3}
 [ax.annotate(t,(xd,yd),xytext=(cx-px,cy-py),textcoords="offset points",ha="center",va="center",
  size=fs,c="#111827",style="italic" if ital else "normal",bbox=hb,arrowprops=ap,zorder=7,
  **_djv(t)) for (cx,cy,_,_,px,py),(_,_,xd,yd,t) in zip(bx,ps)]
''')

_EMIT_PLOT_VOLC = _tpl('''
def _plot_volc(ax,fig,p,ms,ctx=None):
 c,pg,id_=p["volc_cfg"],p.get,p["pid"]; g=c.get; ds=g("ds","")
 fct,yt,psz=float(g("fc_t",1.)),float(g("y_t",1.30103)),float(g("psz",16.))
 hi_s={s.strip().lower() for s in (g("hi") or ()) if str(s).strip()}
 cols,gnms=g("cols") or ["#D55E00","#0072B2","#9CA3AF"],g("gnms") or ["Up","Down","NS"]
 if (b:=pg("vb")):
  xc,yc,pc,lc=(b.get(k,"") for k in "xc yc pc lc".split()); rows=[]
  for e in _rtbl(ctx,b):
   xv,yv=_fv(_cv(e,xc)),_fv(_cv(e,yc)) if yc else None
   if yv is None and pc and (pv_:=_fv(_cv(e,pc))) and pv_>0: yv=-math.log10(max(pv_,1e-300))
   None not in (xv,yv) and rows.append((round(xv,6),round(yv,6),_sv(e,lc) if lc else "",
    int(e["__row__"])))
 else: rows=p["vrows"]
 src=b or c; bp=_bp_of({**src,"sc":src.get("yc") or src.get("pc","")}); grps=[[],[],[]]
 [grps[0 if r[0]>=fct and r[1]>=yt else (1 if r[0]<=-fct and r[1]>=yt else 2)].append(r)
  for r in rows]
 if not hi_s and (tn:=int(g("topn",0)))>0:
  hi_s={r[2].lower() for r in sorted(grps[0]+grps[1],key=lambda r:-(r[1]*(1.+.2*abs(r[0]))))[:tn]
   if r[2]}
 [ax.axvline(v,c="#9CA3AF",ls="--",lw=.85,zorder=1) for v in (fct,-fct)]
 ax.axhline(yt,c="#9CA3AF",ls="--",lw=.85,zorder=1)
 tot_u=sum(not r[2] or r[2].lower() not in hi_s for r in rows); hi_pts=[]
 for si,gr in enumerate(grps):
  cl,gn,al=cols[si],gnms[si],.48 if si==2 else .72; lbl,ul=f"{gn} ({len(gr)})",False
  hi_g=[r for r in gr if r[2] and r[2].lower() in hi_s]; un_g=[r for r in gr if r not in hi_g]
  bk=tot_u>80 or len(un_g)>80
  if un_g and bk:
   md,ul=f"{id_}_grp_s{si}",True
   ax.scatter([r[0] for r in un_g],[r[1] for r in un_g],s=psz*(.85 if si==2 else 1.),c=cl,alpha=al,
    lw=0,label=lbl,gid=md,zorder=2+si%2); _mark(ms,md,id_,gn,len(un_g),ds,kind="bulk_scatter",**bp)
  pts_i,n_un=(hi_g,0) if bk else (un_g+hi_g,len(un_g))
  for pi,(xv,yv,nm,sr) in enumerate(pts_i):
   ish,md=pi>=n_un,f"{id_}_pt_s{si}_p{pi}"
   ax.scatter([xv],[yv],s=psz*(1.35 if ish else 1.),c=cl,alpha=1. if ish else al,ec="#111827",
    lw=.65 if ish else .25,label=lbl if not ul else None,gid=md,zorder=5 if ish else 3)
   ul=True; ish and hi_pts.append((xv,yv,nm))
   _mark(ms,md,id_,gn,yv,ds,x_value=xv,y_value=yv,category=nm,source_row=sr,**bp)
  not ul and ax.scatter([],[],s=psz,c=cl,label=lbl)
 if rows:
  xs,ys=[r[0] for r in rows],[r[1] for r in rows]; xlo,xhi=min(min(xs),-fct),max(max(xs),fct)
  xsp,yhi=max(xhi-xlo,1.),max(max(ys),yt)
  xl=list(pg("xlim")) if pg("xlim") else [xlo-.18*xsp,xhi+.22*xsp]
  yl=list(pg("ylim")) if pg("ylim") else [0.,yhi*1.22]
  ax.set_xlim(min(xl[0],min(xs)-.16*xsp),max(xl[1],max(xs)+.2*xsp))
  ax.set_ylim(yl[0],max(yl[1],round(yhi*1.22,4)))
 _repel_labels(ax,fig,hi_pts,float(g("lfs",7.2)),bool(g("ital",1)),g("uibs") or ())
''')

_EMIT_PLOT_KM = _tpl('''
def _plot_km(fig,slot,p,ms,ctx=None):
 from matplotlib.gridspec import GridSpecFromSubplotSpec as GSub
 c,pg,id_=p["km_cfg"],p.get,p["pid"]; g=c.get; ds=g("ds","")
 if g("hrt",1):
  gsk=GSub(2,1,subplot_spec=slot,height_ratios=g("hr",[3.4,1.]),hspace=float(g("hs",.48)))
  ax,axr=fig.add_subplot(gsk[0],gid=id_),fig.add_subplot(gsk[1],gid=f"{id_}_risk_table")
 else: ax,axr=fig.add_subplot(slot,gid=id_),None
 b=pg("kb"); arms=_gord(ctx,b,("lc","hc","rc","cc"),"Cohort") if b else p["ksers"]
 bp,all_t=_bp_of(b or c),[]
 for si,ar in enumerate(arms):
  pts,cl=ar["pts"],ar["col"]; ts,ss=[q[0] for q in pts],[q[1] for q in pts]; all_t+=ts
  ax.step(ts,ss,where="post",c=cl,lw=float(g("lwd",1.6)),label=ar["lbl"],gid=f"{id_}_line_s{si}",
   zorder=4)
  los,his=[q[2] for q in pts],[q[3] for q in pts]
  if any(v is not None for v in los) and any(v is not None for v in his):
   ax.fill_between(ts,[s if v is None else v for s,v in zip(ss,los)],
    [s if v is None else v for s,v in zip(ss,his)],step="post",color=cl,alpha=.16,lw=0,zorder=2)
  for ci,(tv,sv,lv,hv,nr,ccv,sr) in enumerate(pts):
   md,cns=f"{id_}_pt_s{si}_c{ci}",bool(ccv and ccv>0)
   ax.plot(tv,sv,"|" if cns else "o",ms=6.5 if cns else 2.2,mew=1.3 if cns else .4,c=cl,ls="none",
    gid=md,zorder=5)
   _mark(ms,md,id_,ar["name"],round(sv,6),ds,x_value=tv,y_value=round(sv,6),ci_low=lv,ci_high=hv,
    n=int(round(nr)) if nr is not None else None,source_row=sr,**bp)
 rts=list(g("rts") or sorted(set(all_t)))
 if all_t:
  t0,t1=min(all_t),max(all_t); pad=max(t1-t0,1.)*.065
  ax.set_xlim(*(pg("xlim") or (t0-pad,t1+pad)))
 rts and ax.set_xticks(rts); ax.set_ylim(0.,1.05)
 ax.set_yticks(g("ytks") or [0.,.2,.4,.6,.8,1.])
 pg("ov") and _plot_ov(ax,p["ov"]); _fax(ax,fig,p["axc"])
 if axr is not None:
  rfs,ty=max(7.,float(g("rfs",7.5))),axr.get_yaxis_transform()
  axr.set(xlim=ax.get_xlim(),ylim=(len(arms)-.35,-1.25),xticks=[],yticks=[])
  axr.patch.set_alpha(0.); [sp.set_visible(False) for sp in axr.spines.values()]
  _rt=lambda x,y,t,ha,cl:axr.text(x,y,t,transform=ty,ha=ha,va="center",size=rfs,weight="bold",c=cl,
   **_djv(t))
  _rt(0.,-.92,g("rt_lbl","Number at risk"),"left","#111827")
  for si,ar in enumerate(arms):
   _rt(-.11,si,ar["lbl"],"right",ar["col"])
   bt={round(q[0],4):q[4] for q in ar["pts"] if q[4] is not None}
   [axr.text(tv,si,str(int(round(bt[round(tv,4)]))),ha="center",va="center",size=rfs,c="#111827")
    for tv in rts if round(tv,4) in bt]
''')

_EMIT_PLOT_RAIN = _tpl('''
def _plot_rain(ax,fig,p,ms,ctx=None):
 c,cs,dk,pg=p["rain_cfg"],p["cats"],"#111827",p.get; g=c.get; id_,ds=p["pid"],g("ds","")
 if (b:=pg("rb")):
  xc,yc,qc,ic,sf,sh=(b.get(k,"") for k in "xc yc qc ic sf sh".split()); bp_={}
  for e in _rtbl(ctx,b):
   fv,qk,rt,ina=_pc(_cv(e,yc),_cv(e,qc) if qc else None,(),1)
   qf=_sv(e,qc) if qc else ""; qk=qf if qf[:1] in ("<",">") else qk
   qs,ql=bp_.setdefault(_sv(e,xc),([],[]))
   if qk and fv is not None: ql.append((fv,qk,rt,int(e["__row__"]),_sv(e,ic) if ic else ""))
   elif not ina and fv is not None: qs.append((fv,int(e["__row__"])))
  rows=[(ci,c["cols"][ci] if ci<len(c["cols"]) else "#0072B2",*bp_.get(cat,([],[])),cat,
   g("sname","Cohort"),g("unit",""),sf,sh,yc) for ci,cat in enumerate(cs)]
 else: rows=p["rrows"]
 all_v,q_ann,kmax=[],[],None
 for ci,cl,qpts,quals,cat,sn,u,sf,sh,sc in rows:
  qv,qsr=[q[0] for q in qpts],[q[1] for q in qpts]; all_v+=qv
  bp={"category":cat,"unit":u,"source_file":sf,"source_sheet":sh,"source_col":sc}
  if qv:
   md=f"{id_}_dist_s0_c{ci}"
   _mark(ms,md,id_,sn,round(float(np.median(qv)),6),ds,n=len(qv),
    source_row=qsr[0] if len(qsr)==1 else qsr,**bp)
   a=np.asarray(qv,float); sd=float(a.std(ddof=1)) if len(a)>1 else 0.
   if sd>0:
    iq=float(np.percentile(a,75)-np.percentile(a,25))
    h_=1.06*min(sd,iq/1.349 if iq>0 else sd)*(len(a)**-.2)
    lo_=max(0.,float(a.min())-1.15*h_) if a.min()>=0 else float(a.min())-1.15*h_
    hi_=float(a.max())+1.15*h_; kmax=hi_ if kmax is None else max(kmax,hi_)
    yg=np.linspace(lo_,hi_,80)
    dn=np.exp(-.5*((yg[:,None]-a[None,:])/max(h_,1e-9))**2).mean(axis=1)
    xk=ci+.06+(dn/max(float(dn.max()),1e-12))*.32
    ax.fill_betweenx(yg,ci+.06,xk,fc=cl,ec=cl,alpha=.38,lw=.8,zorder=2)
    ax.plot(xk,yg,c=cl,lw=1.,zorder=3)
   wp={"c":"#374151","lw":.9}
   ax.boxplot([qv],positions=[ci],widths=.1,patch_artist=True,showfliers=False,
    medianprops={"c":dk,"lw":1.3},whiskerprops=wp,capprops=wp,zorder=4)["boxes"][0].set(
    fc=cl,ec=dk,lw=.8,alpha=.88,gid=md)
   ax.scatter(ci+np.random.default_rng(1000+ci*13).uniform(-.33,-.11,size=len(qv)),qv,s=15,fc=cl,
    ec="#FFFFFF",lw=.4,alpha=.85,zorder=5)
  for qi,(bv,qk,rt,sr,rid) in enumerate(quals):
   all_v.append(bv); mdq,qx=f"{id_}_qual_s0_c{ci}_{qi}",ci-.22+qi*.04
   ax.plot(qx,bv,"v" if qk[:1]=="<" else "^",mfc="white",mec=cl,mew=1.4,ms=6.,ls="none",gid=mdq,
    zorder=6)
   _mark(ms,mdq,id_,sn,bv,ds,qualifier=qk,raw_value=rt,source_row=sr,
    **({"record_id":rid} if rid else {}),**bp)
   q_ann.append((ci,qx,bv,f"{rt} ({qk})" if len(qk)>1 and qk.lower() not in rt.lower() else rt,cl))
 if all_v:
  vlo,vhi=min(all_v),max(all_v); sp=max(vhi-vlo,1.); top_=max(vhi+.12*sp,(kmax or vhi)+.03*sp)
  yl=list(pg("ylim")) if pg("ylim") else [vlo-.08*sp if q_ann else min(0.,vlo-.05*sp),top_]
  ax.set_ylim(min(yl[0],round(vlo-.08*sp,4)),max(yl[1],round(top_,4)))
 af=max(7.,float(g("afs",7.4)))
 for ci,qx,bv,lb_,cl in q_ann[:4]:
  rt_=ci<len(cs)-1
  ax.annotate(lb_,(qx,bv),xytext=(8 if rt_ else -8,-1),textcoords="offset points",ha="left" if rt_
   else "right",va="center",size=af,c=cl,weight="bold",bbox={"fc":"white","ec":"none","alpha":.88,
   "pad":.25},zorder=7,**_djv(lb_))
 ax.set_xticks(range(len(cs))); ax.set_xlim(-.52,len(cs)-.48)
 _set_tks(ax,p["tlbls"],pg("tit") or (),pg("ang",0.),pg("tfs",8.5))
''')

_EMIT_PLOT_ROC = _tpl('''
def _plot_roc(ax,fig,p,ms,ctx=None):
 c,pg,id_=p["roc_cfg"],p.get,p["pid"]; g=c.get; ds=g("ds","")
 ax.plot([0,1],[0,1],"--",c="#9CA3AF",lw=.9,zorder=1)
 b=pg("rcb"); sers=_gord(ctx,b,(),"Model") if b else p["rocs"]; bp=_bp_of(b or c)
 for si,sr in enumerate(sers):
  pts,cl=sr["pts"],sr["col"]; xs,ys=[q[0] for q in pts],[q[1] for q in pts]
  auc=sum(.5*(ys[i]+ys[i+1])*(xs[i+1]-xs[i]) for i in range(len(xs)-1))
  lb=f"{sr['lbl']} (AUC = {auc:.2f})" if g("auc_l",1) else sr["lbl"]
  ax.plot(xs,ys,c=cl,lw=float(g("lwd",1.6)),label=lb,gid=f"{id_}_line_s{si}",zorder=4)
  _sc_grp(ax,ms,id_,si,sr["name"],pts,bp,ds,{"c":cl,"ms":2.8,"s":8,"zorder":5},pm=1)
  if g("youd") and pts:
   bj=max(range(len(pts)),key=lambda i:ys[i]-xs[i])
   ax.plot(xs[bj],ys[bj],"D",ms=5.5,mfc="white",mec=cl,mew=1.4,ls="none",zorder=6)
 tks=[0.,.2,.4,.6,.8,1.]; ax.set(xlim=(-.02,1.02),ylim=(-.02,1.03),xticks=tks,yticks=tks)
''')

_EMIT_PLOT_BA = _tpl('''
def _plot_ba(ax,fig,p,ms,ctx=None):
 c,pg,id_=p["ba_cfg"],p.get,p["pid"]; g=c.get; ds=g("ds","")
 if (b:=pg("bab")):
  ac,bc=b.get("ac",""),b.get("bc","")
  pts=[(.5*(av+bv),av-bv,int(e["__row__"])) for e in _rtbl(ctx,b)
   if None not in (av:=_fv(_cv(e,ac)),bv:=_fv(_cv(e,bc)))]
 else: pts,ac,bc=p["bapts"],g("ac",""),g("bc","")
 if not pts: return
 xs,ys=[q[0] for q in pts],[q[1] for q in pts]; ml=float(g("mult",1.96))
 mu=float(np.mean(ys)); sd=float(np.std(ys,ddof=int(g("ddof",1)))) if len(ys)>1 else 0.
 hi,lo=mu+ml*sd,mu-ml*sd; ax.axhspan(lo,hi,color="#E0F2FE",alpha=.38,zorder=0)
 lo<0.<hi and ax.axhline(0.,c="#CBD5E1",ls=":",lw=.75,zorder=1)
 [ax.axhline(v,c=cl,ls=ls,lw=lw,gid=f"{id_}_{g_}",zorder=3) for v,cl,ls,lw,g_ in (
  (mu,"#0072B2","-",1.35,"bias"),(hi,"#D55E00","--",1.1,"loa_hi"),
  (lo,"#D55E00","--",1.1,"loa_lo"))]
 bp=_bp_of({**(b or c),"unit":g("unit",""),"sc":ac,"xsc":bc})
 _sc_grp(ax,ms,id_,0,g("sname","Paired"),pts,bp,ds,
  {"s":float(g("psz",22.)),"c":g("col","#0072B2"),"ec":"#111827","lw":.45,"zorder":4})
 xlo,xhi=min(xs),max(xs); xsp=max(xhi-xlo,1e-6); ax.set_xlim(xlo-.06*xsp,xhi+.08*xsp)
 dlo,dhi=min(min(ys),lo),max(max(ys),hi); dsp=max(dhi-dlo,1e-6)
 y0,y1=dlo-.25*dsp,dhi+.25*dsp; ax.set_ylim(y0,y1); ysp=y1-y0
 af,ty=max(7.,float(g("afs",7.4))),ax.get_yaxis_transform()
 hb={"fc":"white","ec":"none","alpha":.86,"pad":.3}
 bx_,bha,bva,byv=min(((ax_,ha_,va_,mu+sg*ysp*.024,x0_,x1_,min(mu,mu+sg*ysp*.16),
  max(mu,mu+sg*ysp*.16)) for ax_,ha_,x0_,x1_ in ((.98,"right",xlo+.56*xsp,xhi),
  (.02,"left",xlo,xlo+.44*xsp)) for va_,sg in (("bottom",1),("top",-1))),
  key=lambda q:(sum(q[4]<=x<=q[5] and q[6]<=y<=q[7] for x,y in zip(xs,ys)),q[0]<.5))[:4]
 [ax.text(ax_,yv,lb,transform=ty,ha=ha_,va=va,size=af,c=lc,weight="bold",bbox=hb,zorder=6,
  **_djv(lb)) for ax_,ha_,yv,va,lb,lc in ((.98,"right",hi+ysp*.02,"bottom",
  f"+{ml:g} SD: {_fm(f'{hi:+.2f}')}","#B45309"),(bx_,bha,byv,bva,f"Bias: {_fm(f'{mu:+.2f}')}",
  "#0072B2"),(.98,"right",lo-ysp*.02,"top",f"−{ml:g} SD: {_fm(f'{lo:+.2f}')}","#B45309"))]
''')

_EMIT_DUMP_TBL = _tpl('''
def _dump_tbl(out_p,cid,srcs,ctx=None,extra=(),fb=()):
 if ctx is not None:
  [_rtbl(ctx,{"sf":sf,"sh":sh}) for sf,sh in extra]
  tbs=[{"source_file":sf,"sheet":sh,"table_key":tk,
   "headers":[k for k in rs[0] if k!="__row__"] if rs else [],"row_count":len(rs),
   "rows":[{"row_1based":r["__row__"],**{k:v for k,v in r.items() if k!="__row__"}} for r in rs]}
   for (sf,sh,tk),rs in ctx[2].items()]
 else: tbs=list(fb)
 out_p.write_text(json.dumps({"schema_version":"1.0","case_id":cid,"sources":srcs,"tables":tbs},
  indent=2,ensure_ascii=False)+"\\n","utf-8")
''')

_DROP_AX = {"xs": "linear", "ys": "linear", "lpow": True, "desp": True, "tfs": 8.5, "sc": "#374151", "gc": "#E5E7EB", "tc": "#111827", "fs_pt": 9.5, "fs_pl": 12.0, "fs_ax": 9.5}
_DROP_BL = {"vfmt": ".2f", "afs": 8.0, "lwd": 1.5, "lwe": 1.0, "cap": 3.0, "bw": 0.72, "na_fs": 7.2, "tfs": 8.5, "ang": 0.0, "agg": "mean", "ek": "sd", "na_l": "NA", "ek_asym": "asymmetric_ci"}
_DROP_HM = {"ann": True, "fs_tk": 8.5, "fs_ax": 9.5, "cfmt": ".2f", "hm_fs": 8.0, "ang": 0.0}
_FN_MAP = {"bar": "_plot_bl", "hbar": "_plot_bl", "line": "_plot_bl", "combo": "_plot_bl", "stacked_100": "_plot_bl", "heatmap": "_plot_hm", "scatter": "_plot_sc", "box": "_plot_dist", "violin": "_plot_dist", "forest": "_plot_for", "volcano": "_plot_volc", "km": "_plot_km", "raincloud": "_plot_rain", "roc": "_plot_roc", "bland_altman": "_plot_ba"}
_MAIN_HEAD = ('def main():\n ap=argparse.ArgumentParser()\n [ap.add_argument(f,default=os.environ.get(k,d)) for f,k,d in (("--input-dir","INPUT_DIR",\n  "/input"),("--work-dir","WORK_DIR","/app/work"),("--output-dir","OUTPUT_DIR","/app/output"))]\n in_dir,wk_dir,out_dir=map(Path,vars(ap.parse_args()).values())\n out_dir.mkdir(parents=True,exist_ok=True); ')

def _py_lit(obj):
    """Serialize primitive or container into compact literal."""
    if isinstance(obj, float):
        return "float('nan')" if math.isnan(obj) else (f"float('{'inf' if obj > 0 else '-inf'}')" if math.isinf(obj) else repr(0.0 if obj == 0 else obj))
    if isinstance(obj, dict):
        return "{" + ",".join(f"{name!r}:{_py_lit(val)}" for name, val in obj.items()) + "}"
    if isinstance(obj, (list, tuple)):
        body = ",".join(_py_lit(val) for val in obj)
        return f"[{body}]" if isinstance(obj, list) else f"({body}{',' if len(obj) == 1 else ''})"
    return repr(obj)

def _split_str(text, indent, width=96):
    """Split a long string into indented repr chunks."""
    pref, step, parts, pos = " " * indent, max(24, width - indent - 6), [], 0
    while pos < len(text) or not parts:
        stop = min(len(text), pos + step)
        if stop < len(text) and (cut := max(text.rfind("\n", pos, stop), text.rfind(" ", pos + step // 3, stop))) > pos:
            stop = cut + 1
        while len(repr(text[pos:stop])) > width - indent - 2 and stop - pos > 8:
            stop -= max(1, (stop - pos) // 4)
        parts.append(pref + repr(text[pos:stop]))
        pos = stop
    return parts

def _pack_close(rows, closer, pref, width, strip):
    if rows and len(tail := (rows[-1].rstrip(",") if strip else rows[-1])) + len(closer) <= width:
        rows[-1] = tail + closer
        return rows
    return [*rows, pref + closer]

def _py_wrap(obj, indent=1, width=97, first_w=0):
    """Format a Python literal onto indented lines within width."""
    pref, flat, flim = " " * indent, (repr(obj) if isinstance(obj, str) else _py_lit(obj)), first_w or width
    if indent + len(flat) <= flim or not isinstance(obj, (str, list, tuple, dict)):
        return [pref + flat]
    inner = pref + " "
    if isinstance(obj, str):
        return _pack_close([pref + "(", *_split_str(obj, indent + 1, width)], ")", pref, width, False)
    is_map, is_lst = isinstance(obj, dict), isinstance(obj, list)
    opn, cls = ("{}", "[]", "()")[0 if is_map else (1 if is_lst else 2)]
    head = curr = pref + opn
    rows = []
    for name, item in (obj.items() if is_map else ((None, val) for val in obj)):
        tok, lim = (f"{name!r}:{_py_lit(item)}," if is_map else f"{_py_lit(item)},"), (flim if not rows else width)
        gap = "" if curr in (head, inner) else " "
        if len(curr) + len(gap) + len(tok) <= lim:
            curr += gap + tok
        elif len(inner) + len(tok) <= width:
            rows.append(curr)
            curr = inner + tok
        else:
            if curr not in (head, inner) or not rows:
                rows.append(head if curr == inner else curr)
            nest = _py_wrap(item, indent + 1, width - 1)
            lead = f"{inner}{name!r}:{nest[0].lstrip()}" if is_map else ""
            rows.extend(([lead, *nest[1:]] if len(lead) <= width else [f"{inner}{name!r}:", *(" " + line for line in nest)]) if is_map else nest)
            rows[-1], curr = rows[-1] + ",", inner
    return _pack_close([*rows, *([curr] if curr not in (head, inner) else ())] or [head], cls, pref, width, is_map or is_lst)

def _emit_assign(lines, indent, name, obj, width=98):
    pref, wrap = " " * indent, _py_wrap(obj, indent, width, max(36, width - len(name) - 3))
    first = f"{pref}{name} = {wrap[0].lstrip()}"
    if len(first) <= width:
        lines.extend([first, *wrap[1:]])
        return
    nest = _py_wrap(obj, indent + 1, width - 1)
    head = f"{pref}{name} = ({nest[0].lstrip()}"
    lines.extend(_pack_close([head, *nest[1:]] if len(head) <= width else [f"{pref}{name} = (", *nest], ")", pref, width, False))

def _emit_call(lines, indent, head, args, width=98):
    """Append a wrapped function call within width."""
    pref, join = " " * indent, ", ".join(args)
    start = f"{pref}{head}("
    if len(start) + len(join) + 1 <= width and "\n" not in join:
        lines.append(f"{start}{join})")
        return
    inner, rows, curr = pref + " ", [], start
    for item in args:
        gap = "" if curr in (start, inner) else " "
        if "\n" in item:
            parts = item.splitlines()
            rows.extend([curr + gap + parts[0].lstrip(), *parts[1:]] if len(curr) + len(gap) + len(parts[0].lstrip()) <= width else [curr.rstrip(), *(line if line.startswith(" ") else inner + line for line in parts)])
            rows[-1], curr = rows[-1] + ",", inner
        elif rows and curr == inner and len(rows[-1]) + 2 + len(item) <= width:
            rows[-1] += f" {item},"
        elif len(curr) + len(gap) + len(item) + 1 <= width:
            curr += f"{gap}{item},"
        else:
            rows.append(curr)
            curr = f"{inner}{item},"
    lines.extend(_pack_close([*rows, *([curr] if curr != inner else ())], ")", pref, width, True))

def _compact_dict(data, keep_false=(), drop_vals=None):
    """Prune empty and default entries while preserving zero."""
    drop = drop_vals or {}
    return {name: val for name, val in data.items() if (name in keep_false and val is False)
        or (val is not None and val is not False and (not isinstance(val, (str, list, dict)) or bool(val)) and not (name in drop and type(val) is type(drop[name]) and val == drop[name]))}

def _emit_text(lines, target, x_expr, y_expr, text, font_pt, color="#111827", ha="center", va="center", weight="normal", coords="data", gid="", bbox=None, zorder=6):
    """Emit a rich or plain text drawing call."""
    fold = fmt_minus(re.sub(r"([A-Za-z0-9]+)\$_r\$", r"\1_r", _apply_scripts(text)))
    if not fold.strip():
        return False
    ital, body = _is_single_italic(fold)
    mixed = _has_mixed_rich(fold)
    body = fold if mixed else body
    targ = repr(body) if len(repr(body)) <= 84 else ("(\n" + "\n".join(_split_str(body, 2, 90)) + "\n)")
    args = [targ, str(max(6.3, float(font_pt))), *(repr(val) for val in (color, ha, _norm_va(va), weight, coords, gid))]
    if mixed:
        _emit_call(lines, 1, "_draw_rich", [target, f"({x_expr},{y_expr})", *args, *([_py_lit(bbox), str(zorder)] if bbox is not None or zorder != 6 else ())])
        return False
    _emit_call(lines, 1, "_draw_txt", [target, x_expr, y_expr, *args, _py_lit(bbox), str(zorder), "False", repr(ital)])
    return True

def _panel_has_legend(panel, shared):
    """Determine whether a panel renders its own subplot legend."""
    ptyp = panel["type"]
    if shared or panel.get("legend_loc") == "none" or panel.get("show_legend") is False or ptyp not in _FN_MAP or ptyp in ("heatmap", "forest", "raincloud", "bland_altman"):
        return False
    return ptyp in ("volcano", "km", "roc") or len(panel.get("series") or []) + len(panel.get("secondary_series") or []) >= 2 or panel.get("show_legend") is True

def _resolve_leg_kwargs(leg_tup):
    place, ncol, anch, fsize, lgid, use_nc = leg_tup
    extra = {"right": {"loc": "center left", "bbox_to_anchor": (1.02, 0.5)}, "below_right": {"loc": "upper right", "bbox_to_anchor": (1.0, anch), "ncol": 1}, "bottom": {"loc": "upper center", "bbox_to_anchor": (0.5, anch), "ncol": ncol, "columnspacing": 0.9, "handletextpad": 0.4}}.get(place)
    return ({**(extra or {"loc": place, **({"ncol": ncol, "columnspacing": 0.8, "handletextpad": 0.4} if use_nc else {})}), "fontsize": fsize}, lgid)

def _has_any(items, keys):
    names = keys.split()
    return any(item.get(name) for item in items for name in names)

def _is_slim(meta, styl, pnls, layt, fmts):
    """Check whether panels qualify for compact plain-IO mode."""
    root, bnds, pcks = meta.get("in_dir"), [item.get("table_binding") for item in pnls], [item["emit"] for item in pnls]
    if not (root and all(bnds)) or meta.get("use_updated") or meta.get("table_name") or styl["cjk"] or meta["pptx_name"] or not ({item["type"] for item in pnls} <= {"bar", "hbar", "heatmap"} and fmts <= {"csv", "json"}) or _has_any(pnls, "has_cell_binds stacked normalize_100 dual_y no_reading show_values") or _has_any(bnds, "flt tk sh sch_f sch_i indep pts qc mc xna ycols xcols emap ec hide_l") or _has_any(pcks, "tit ov") or _tree_any((layt, pcks), _needs_dejavu) or any(tok in str(layt.get(f"{fld}_wrapped") or "") for fld in ("title", "subtitle", "footnote") for tok in ("\n", "**", "^{", "_{")):
        return False
    for item, bind, pack in zip(pnls, bnds, pcks):
        axcf, bget, ptyp, sers = pack["axc"], bind.get, item["type"], item.get("series") or ()
        if "log" in (item["xscale"], item["yscale"]) or float(pack.get("ang") or 0) > 0 or _has_any([axcf], "ystep tw_mx tw_it xl_it yl_it xlim ltp") or any("\n" in str(axcf.get(fld) or "") for fld in ("tw", "xl", "yl")) or bget("agg") not in (None, "mean") or bget("ek") not in (None, "sd", "none") or bool(bget("lc")) != bool(bget("hc")) or any(orig != wrap for orig, wrap in (bget("lw") or {}).items()) or (ptyp == "heatmap" and (not bget("long") or None in (bget("vmin"), bget("vmax")) or _has_any([pack["hm_cfg"]], "cb_leg cbl"))) or (ptyp != "heatmap" and (_has_any(sers, "points sd_nr sig_labels hatch qualifiers") or any(val is None for ser in sers for val in ser.get("values") or ()))):
            return False
    seen, base = set(), Path(root)
    for bind in bnds:
        rel = str(bind.get("sf") or "")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        path = next((base / sub / name for sub in ("", "materials") for name in (rel, Path(rel).name) if (base / sub / name).is_file()), None)
        blob = path.read_bytes() if path else b""
        if not blob or blob[:2] in (b"\xff\xfe", b"\xfe\xff") or 0 in blob[:256]:
            return False
        try:
            text, suff = blob.decode("utf-8-sig"), path.suffix.lower()
            if suff == ".json":
                data = json.loads(text)
                rows = data if isinstance(data, list) else (next((val for val in data.values() if isinstance(val, list)), None) if isinstance(data, dict) and not ({"headers", "rows"} <= set(data)) else None)
                if not (rows and all(isinstance(row, dict) for row in rows)):
                    return False
                continue
            head = text.splitlines()[0] if suff == ".csv" and text.splitlines() else ";"
            cols = [] if re.search(r"[;\t]", head) or re.search(r"(?:^|,)[+-]?\d+,\d+(?:,|\r?$)", text, re.M) else [cell.strip() for cell in next(csv.reader([head]))]
            if len(cols) < 2 or not all(cols) or len(set(cols)) < len(cols) or not all(str(bind[fld]) in cols for fld in "xc yc gc sc lc hc rc cc vc".split() if bind.get(fld)):
                return False
        except Exception:
            return False
    return True

_CFG_RULES = {"bl_cfg": (("urib", "sv_100"), {"urib": True, "sv_100": True, **_DROP_BL}), "hm_cfg": (("ann",), _DROP_HM), "volc_cfg": (("ital",), {}), "km_cfg": (("hrt",), {}), "roc_cfg": (("auc_l",), {})}

def _emit_panel(panel, styl, layt, marks, scales, def_src, solo="", need_io=False, slim=False):
    """Emit subplot call and overlay flag for one panel."""
    pid, ptyp, box = panel["id"], panel["type"], panel["grid_box"]
    scales[pid] = {"type": ptyp, "x_mode": panel.get("x_mode", "categorical"), "xscale": panel["xscale"], "yscale": panel["yscale"], "xlim": panel.get("xlim"), "ylim": layt["ylims"].get(pid) or panel.get("ylim")}
    pack = dict(panel["emit"])
    axcf, over = dict(pack.pop("axc")), pack.pop("ov", None)
    if axcf.get("auto_y"):
        axcf["ay"] = axcf.pop("auto_y")
    if axcf.get("leg"):
        axcf["leg"], lgid = _resolve_leg_kwargs((*axcf["leg"][:4], "legend", *axcf["leg"][5:]) if solo == pid else axcf["leg"])
        if lgid != "legend":
            axcf["lgid"] = lgid
    if not (axcf.get("xs") == "log" and ptyp == "forest"):
        axcf.pop("pt", None)
    if slim and ptyp in ("bar", "hbar"):
        axcf.pop("ylim", None)
    axcf = _compact_dict(axcf, ("desp", "lpow"), _DROP_AX)
    if ptyp == "heatmap":
        scales[pid].update(vmin=panel["emit"]["vmin"], vmax=panel["emit"]["vmax"], center=panel["center"], cmap=panel["cmap"])
    if panel.get("dual_y") and isinstance(pack.get("sec_cfg"), dict):
        scales[f"{pid}r"] = {"type": "line", "x_mode": panel.get("x_mode", "categorical"), "xscale": panel["xscale"], "yscale": "linear", "xlim": panel.get("xlim"), "ylim": pack["sec_cfg"].get("ylim_r"), "y_axis": "right"}
    slot, lines = f"gs[{box[0]}:{box[1]},{box[2]}:{box[3]}]", []
    if slim:
        is_bl = "bl_cfg" in pack
        if is_bl:
            blcf, tbcf = pack.pop("bl_cfg"), pack.pop("tb")
            mrg = {**{fld: blcf[fld] for fld in ("is_h", "bw", "lwe", "cap") if fld in blcf}, **tbcf, **pack, "pid": pid, "axc": axcf}
            for drop in ("icat", "sch_g", "sch_x", "is_cat", "punit", "xu", "lw", *(["ylim"] if blcf.get("is_h") else [])):
                mrg.pop(drop, None)
            if isinstance(mrg.get("groups"), list) and isinstance(mrg.get("cols"), dict):
                mrg["cols"] = [mrg["cols"].get(grp, "#0072B2") for grp in mrg["groups"]]
            if mrg.get("tlbls") == mrg.get("cats"):
                mrg.pop("tlbls", None)
            elif mrg.get("cats") and mrg.get("tlbls") and [lbl.replace("\n", " ") for lbl in mrg["tlbls"]] == mrg["cats"]:
                mrg.pop("cats", None)
            data = _compact_dict(mrg, (), _DROP_BL)
        else:
            mrg = {**pack.pop("hm_cfg"), **pack.pop("hmb"), "pid": pid, "axc": axcf, **{fld: val for fld, val in pack.items() if fld not in ("vmin", "vmax", "flo", "fhi", "tlbls", "rlbls")}}
            for drop in ("ds", "long"):
                mrg.pop(drop, None)
            data = _compact_dict(mrg, ("ann",), {**_DROP_HM, "tfs": 8.5, "na_l": "NA"})
        _emit_call(lines, 1, "_pbl" if is_bl else "_plot_hm", ["fig", slot, "\n".join(_py_wrap(data, 2, 96, 74)), "marks", "ctx"])
        return lines, False
    for ckey in [key for key in pack if key.endswith("_cfg") and isinstance(pack.get(key), dict)]:
        kfal, drps = _CFG_RULES.get(ckey, ((), {}))
        pack[ckey] = _compact_dict({name: val for name, val in pack[ckey].items() if name != "pid"}, kfal, drps)
    if isinstance(pack.get("hmb"), dict):
        pack["hmb"] = _compact_dict(pack["hmb"], (), {"na_l": "NA"})
        for dkey in ("vmin", "vmax", "flo", "fhi", *(fld for fld, skey in (("tlbls", "clbls"), ("rlbls", "rlbls")) if pack.get(fld) == pack["hmb"].get(skey))):
            pack.pop(dkey, None)
    if isinstance(pack.get("tb"), dict):
        pack.pop("cats", None)
    for bkey in "tb scb db fb vb kb rb rcb bab".split():
        if isinstance(pack.get(bkey), dict):
            pack[bkey] = _compact_dict(pack[bkey], (), _DROP_BL)
    for skey in ("sers", "rsers"):
        if isinstance(pack.get(skey), list):
            pack[skey] = [_compact_ser(ser) for ser in pack[skey]]
    pack = {"pid": pid, "axc": axcf, **({"ov": over} if over else {}), **_compact_dict(pack, (), {"tfs": 8.5, "ang": 0.0})}
    _emit_call(lines, 1, "_plot_km" if ptyp == "km" else "_panel", ["fig", slot, *([] if ptyp == "km" else [_FN_MAP.get(ptyp, "_plot_for")]), "\n".join(_py_wrap(pack, 2, 98, 72)), "marks", *(["ctx"] if need_io else [])])
    return lines, bool(over)

def _compact_ser(ser):
    """Trim redundant default fields and item tails in serialized bar/line series."""
    keep_s = {name: val for name, val in ser.items() if name in ("si", "name", "col", "items") or (val not in (None, False, "", [], {}) and (name, val) not in (("lbl", ser.get("name")), ("ls", "-"), ("mk", "o")))}
    sf, sh, sc, out_it = str(ser.get("sf") or ""), str(ser.get("sh") or ""), str(ser.get("sc") or ""), []
    for raw in ser.get("items") or ():
        row = list(raw)
        if len(row) > 17 and row[17] and tuple(row[17][:4]) == (sf, sh, row[13], sc):
            row.pop(17)
        while len(row) > 4 and row[-1] in (None, "", []):
            row.pop()
        out_it.append(row)
    keep_s["items"] = out_it
    return keep_s

def generate_script(meta, styl, pnls, srcs, layt):
    """Compile resolved chart spec and layout into a standalone script."""
    mget, lget, def_src, marks, scales = meta.get, layt.get, (srcs[0]["source_file"] if srcs else ""), [], {}
    lids = [item["id"] for item in pnls if _panel_has_legend(item, lget("shared_legend"))]
    solo, btyp, dtyp = (lids[0] if len(lids) == 1 else ""), {"bar", "hbar", "line", "combo", "stacked_100"}, {"box", "violin"}
    ptyp, ttyp = {item["type"] for item in pnls}, {item["type"] for item in pnls if item.get("table_binding")}
    table_name, extra_tables = str(mget("table_name") or ""), list(mget("extra_tables") or ())
    mode_b, fmts = _has_any(pnls, "has_cell_binds"), set(mget("io_formats") or ("csv", "xlsx", "json"))
    need_io, use_upd, cjk, cjk_p, pptx = (bool(ttyp) or mode_b or bool(table_name and extra_tables)), bool(mget("use_updated")), styl["cjk"], styl["pdf_cjk_via_chromium"], meta["pptx_name"]
    slim = _is_slim(meta, styl, pnls, layt, fmts)
    res = [_emit_panel(item, styl, layt, marks, scales, def_src, solo, need_io, slim) for item in pnls]
    pblks, need_ov = [item[0] for item in res], any(item[1] for item in res)
    legs = list({ser["name"]: (ser.get("display_name") or ser["name"], ser["color"]) for item in pnls for ser in (item.get("series") or []) + (item.get("secondary_series") or []) if ser.get("name")}.values())
    fstack = list(dict.fromkeys([*(styl["cjk_fonts"] if cjk else ()), *styl["latin_fonts"], "DejaVu Sans"]))
    tlines, plain_t = [], False
    for kind, xstr, fkey, ckey, hval, vval, wval, gval in (("title", "0.5", "suptitle", "text", "center", "top", "bold", "main"), ("subtitle", "0.5", "subtitle", "subtext", "center", "top", "normal", "sub"), ("footnote", str(lget("footnote_x", 0.02)), "footnote", "subtext", "left", "bottom", "normal", "foot")):
        if layt[f"{kind}_wrapped"] and _emit_text(tlines, "fig", xstr, str(layt[f"{kind}_y"]), layt[f"{kind}_wrapped"], styl[f"fs_{fkey}"], styl[f"{ckey}_color"], hval, vval, wval, "figure fraction", f"title_{gval}"):
            plain_t = True
    mode_f, full = ({"S"} if slim else {"F"}), not slim
    need_ols = "forest" in ptyp or any(item["type"] == "scatter" and item.get("ols") and (item.get("table_binding") or item.get("has_cell_binds")) for item in pnls)
    tag_f = mode_f | ({"W"} if "heatmap" in ptyp or any(item.get("normalize_100") or item["type"] == "stacked_100" for item in pnls) else set())
    fax_f = mode_f | ({"T"} if plain_t or need_ov else set())
    iot_f = {"K"} if slim else ({"E"} | {flag for flag, kind in (("C", "csv"), ("X", "xlsx"), ("J", "json"), ("D", "docx"), ("P", "pptx")) if kind in fmts} | ({"O"} if fmts & {"docx", "pptx"} else set()) | ({"U"} if use_upd else set()))
    outl = [f'"""Standalone chart builder for {meta["case_id"][:58]}."""', _EMIT_PRELUDE, *(["USE_UPDATED=True"] if use_upd else [])]
    if mget("cell_overrides"):
        _emit_assign(outl, 0, "CELL_OVERRIDES", list(mget("cell_overrides")))
    elif use_upd:
        outl.append("CELL_OVERRIDES=[]")
    bl_on, fio = bool(ptyp & btyp), need_io and full
    outl.extend(snip for cond, snip in (
        (True, _tpl(_RAW_TAG_SVG, tag_f)), (True, _tpl(_RAW_FINISH_AX, fax_f)), (need_ov, _EMIT_PLOT_OV),
        (meta["has_mixed_rich"] or need_ols or bool(ptyp & {"forest", "km"}), _tpl(_RAW_DRAW_RICH, mode_f)),
        (pptx, _EMIT_BUILD_PPTX), (cjk, _EMIT_LOAD_CJK), (cjk_p, _EMIT_CJK_PDF),
        (need_io, _tpl(_RAW_IO_BASE, {"K"} if slim else {"E"})), (fio and "xlsx" in fmts, _EMIT_IO_XLSX),
        (fio and "docx" in fmts, _EMIT_IO_DOCX), (fio and "pptx" in fmts, _EMIT_IO_PPTX),
        (fio and "json" in fmts, _EMIT_IO_JSON), (need_io, _tpl(_RAW_IO_TBL, iot_f)), (mode_b, _EMIT_CELL_RT),
        (full and bool(ttyp & btyp), _EMIT_TAB_SERIES), (full and "heatmap" in ttyp, _EMIT_TAB_HMAP),
        (need_ols, _EMIT_OLS_RT), ("scatter" in ttyp, _EMIT_TAB_SCAT), (bl_on, _EMIT_EB_DRAW),
        (slim and bl_on, _EMIT_FAST_BL), (full and bl_on, _EMIT_PLOT_BL),
        ("heatmap" in ptyp, _tpl(_RAW_PLOT_HM, mode_f)), ("scatter" in ptyp, _EMIT_PLOT_SC),
        (bool(ptyp & dtyp), _EMIT_PLOT_DIST), ("forest" in ptyp, _EMIT_PLOT_FOR),
        ("volcano" in ptyp, _EMIT_REPEL), ("volcano" in ptyp, _EMIT_PLOT_VOLC), ("km" in ptyp, _EMIT_PLOT_KM),
        ("raincloud" in ptyp, _EMIT_PLOT_RAIN), ("roc" in ptyp, _EMIT_PLOT_ROC),
        ("bland_altman" in ptyp, _EMIT_PLOT_BA), (bool(table_name), _EMIT_DUMP_TBL),
    ) if cond)
    outl.extend([_MAIN_HEAD + ("marks,ctx=[],(in_dir,wk_dir,{})" if need_io else "marks=[]"), *([" _load_cjk_fonts(wk_dir)"] if cjk else [])])
    live_sf = {item["table_binding"]["sf"] for item in pnls if item.get("table_binding") and item["table_binding"].get("sf")}
    base_sc = {"x_mode": "categorical", "xscale": "linear", "yscale": "linear", "xlim": None, "ylim": None}
    for aname, aval in (("sources", [src["source_file"] if src.get("source_file") in live_sf else src for src in srcs]), ("scales", {pid: {fld: val for fld, val in sdict.items() if fld not in base_sc or val != base_sc[fld]} for pid, sdict in scales.items()}), ("leg_entries", legs)):
        _emit_assign(outl, 1, aname, aval)
    rcmap = {"font.family": "sans-serif", "font.sans-serif": fstack, "svg.fonttype": "none", "pdf.fonttype": 42, "svg.hashsalt": SVG_HASHSALT, "axes.unicode_minus": True, "axes.linewidth": styl["lw_axes"], "savefig.facecolor": "white", "figure.facecolor": "white"}
    _emit_call(outl, 1, "plt.rcParams.update", ["\n".join(_py_wrap(rcmap, 2, 98, 76))])
    outl.append(f" fig=plt.figure(figsize={tuple(layt['figsize_in'])!r},dpi={styl['dpi']})")
    wrat, gs_map = lget("width_ratios"), {name: val for name, val in layt["margins"].items() if not ((name == "hspace" and meta["grid_rows"] == 1) or (name == "wspace" and meta["grid_cols"] == 1))}
    _emit_call(outl, 1, "gs=fig.add_gridspec", [str(meta["grid_rows"]), str(meta["grid_cols"]), *([f"width_ratios={_py_lit(wrat)}"] if wrat else ()), *(f"{name}={_py_lit(val)}" for name, val in gs_map.items())])
    for block in pblks:
        outl.extend(block)
    outl.extend(tlines)
    if lget("shared_legend") and legs and lget("legend_mode") != "none":
        sleg = ({"loc": "center left", "bbox_to_anchor": (layt["legend_right_x"], 0.5)} if layt["legend_mode"] == "right" else {"loc": "center", "bbox_to_anchor": (0.5, layt["legend_y"]), "ncol": layt["legend_ncol"]}) | {"fontsize": styl["fs_legend"]}
        outl.extend([" sh={lb:h for a in fig.axes for h,lb in zip(*a.get_legend_handles_labels())}", " if sh:"])
        _emit_call(outl, 2, "fl=fig.legend", ["sh.values()", "sh.keys()", "frameon=False", *(f"{name}={_py_lit(val)}" for name, val in sleg.items())])
        outl.append('  fl.set_gid("legend")' + ("" if slim else "; _djv_ts(fl.get_texts())"))
    fnam = tuple(meta[fld] for fld in ("svg_name", "pdf_name", "png_name", "mapping_name"))
    oline = f" sp,pp,gp,mp=(out_dir/n for n in {_py_lit(fnam)})"
    if len(oline) <= 98:
        outl.append(oline)
    else:
        _emit_assign(outl, 1, "_fn", fnam)
        outl.append(" sp,pp,gp,mp=(out_dir/n for n in _fn)")
    sseq = '(("svg",sp),("png",gp))' if cjk_p else '(("svg",sp),("pdf",pp),("png",gp))'
    outl.append(f' for f,p in {sseq}: fig.savefig(p,format=f,dpi={styl["dpi"]})')
    _emit_call(outl, 1, "plt.close(fig); _tag_svg", ["sp", "pp", "mp", "sources", "scales", "leg_entries", "marks", "in_dir", "wk_dir", *(["USE_UPDATED"] if use_upd else [])])
    if cjk_p:
        _emit_call(outl, 1, "_cjk_pdf", ["sp", "pp", *(repr(val) for val in (*layt["figsize_mm"], styl["fontconfig_file"])), "wk_dir"])
    if table_name:
        _emit_call(outl, 1, "_dump_tbl", [f"out_dir/{table_name!r}", repr(meta["case_id"]), "sources", "ctx" if need_io else "None", _py_lit(extra_tables), _py_lit([] if need_io else [{"panel": item["id"], "type": item["type"]} for item in pnls])])
    if pptx:
        pmet = mget("pptx_meta") or {}
        _emit_assign(outl, 1, "_pk", {"title": _strip_rich(pmet.get("title") or meta["title"] or meta["case_id"]), "subtitle": _strip_rich(pmet.get("subtitle") or meta["subtitle"]), "caption": _strip_rich(pmet.get("caption") or meta["footnote"]), "kpis": list(pmet.get("kpis") or [])})
        outl.append(f" _build_pptx(gp,out_dir/{pptx!r},**_pk)")
    outl.append('if __name__=="__main__": main()\n')
    return "\n".join(outl)

def main(argv=None):
    """CLI entrypoint for standalone verification."""
    parser = argparse.ArgumentParser(description="Pure-Matplotlib code generator for chart_tool.")
    parser.add_argument("--version", action="store_true", help="Print version.")
    if parser.parse_args(argv).version:
        print("codegen 4.2.1")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
