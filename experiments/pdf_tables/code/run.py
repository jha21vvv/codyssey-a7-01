"""도구 하나로 15쪽을 읽어 표(격자) 목록을 JSON으로 남긴다. 병합으로 비어 있는 칸은 None/'' 그대로."""
import sys,json,time,re,warnings,logging
warnings.filterwarnings('ignore'); logging.disable(logging.WARNING)
S,tool=sys.argv[1:3]; sys.path.insert(0,S+'/code'); from checks import PAGES
def md_tables(t):
    out=[];cur=[]
    for l in t.splitlines()+['']:
        l=l.strip()
        if l.startswith('|'):
            c=[x.replace('\\|','|') for x in re.split(r'(?<!\\)\|',l.strip('|') if l.count('|')<2 else l[1:-1] if l.endswith('|') else l[1:])]
            if not all(re.fullmatch(r'\s*:?-{2,}:?\s*',x) for x in c): cur.append(c)
        elif cur: out.append(cur);cur=[]
    return out
def f(path):
    if tool=='pymupdf':
        import pymupdf; return [t.extract() for t in pymupdf.open(path)[0].find_tables().tables],None
    if tool=='pdfplumber':
        import pdfplumber
        with pdfplumber.open(path) as d: return d.pages[0].extract_tables(),None
    if tool=='pdfplumber-edge':   # 옆선이 없는 표: 가로선의 양 끝을 세로선으로 더해 준다
        import pdfplumber
        with pdfplumber.open(path) as d:
            p=d.pages[0]; hs=[e for e in p.edges if e['orientation']=='h' and e['width']>p.width*.08]
            xs=[]
            for x in sorted([e['x0'] for e in hs]+[e['x1'] for e in hs]):
                if not xs or x-xs[-1]>3: xs.append(x)
            ends=[xs[0],xs[-1]] if xs else []
            L=[{'x0':x,'x1':x,'top':min(e['top'] for e in hs),'bottom':max(e['bottom'] for e in hs),'object_type':'line','height':1,'width':0,'orientation':'v'} for x in ends]
            return p.extract_tables({'explicit_vertical_lines':ends}),None
    if tool.startswith('camelot'):
        import camelot
        fl=tool.split('-')[1]; kw={}
        if tool.endswith('-fine'): kw={'line_scale':50}
        if tool.endswith('-split'): kw={'split_text':True}
        return [t.df.values.tolist() for t in camelot.read_pdf(path,pages='1',flavor=fl,**kw)],None
    if tool.startswith('img2table'):
        from img2table.document import PDF
        r=PDF(path).extract_tables(ocr=None,implicit_rows=False,borderless_tables=tool.endswith('borderless'))
        return [t.df.where(t.df.notna(),None).values.tolist() for t in r[0]],None
    if tool=='pymupdf4llm':
        import pymupdf4llm; m=pymupdf4llm.to_markdown(path,show_progress=False); return md_tables(m),m
    if tool=='own-md':
        from to_md import page_md; m=page_md(path); return md_tables(m),m
    if tool=='pymupdf4llm-legacy':
        import pymupdf4llm; pymupdf4llm.use_layout(False); m=pymupdf4llm.to_markdown(path,show_progress=False); return md_tables(m),m
    if tool=='markitdown':
        from markitdown import MarkItDown; m=MarkItDown().convert(path).text_content; return md_tables(m),m
    if tool=='docling':
        global conv
        if 'conv' not in globals():
            from docling.document_converter import DocumentConverter,PdfFormatOption
            from docling.datamodel.pipeline_options import PdfPipelineOptions,TableFormerMode
            from docling.datamodel.base_models import InputFormat
            o=PdfPipelineOptions(do_ocr=False,do_table_structure=True); o.table_structure_options.mode=TableFormerMode.ACCURATE
            conv=DocumentConverter(format_options={InputFormat.PDF:PdfFormatOption(pipeline_options=o)})
        m=conv.convert(path).document.export_to_markdown(); return md_tables(m),m
R={}
for p in PAGES:
    t=time.time()
    try: tb,md=f(f'{S}/page/{p}.pdf'); err=None
    except Exception as e: tb,md,err=[],None,repr(e)[:300]
    R[p]={'tables':[[[None if c is None else str(c) for c in r] for r in x] for x in tb],'sec':round(time.time()-t,2),'err':err}
    if md is not None: open(f'{S}/out/{tool}-{p}.md','w',encoding='utf-8').write(md)
    json.dump(R,open(f'{S}/out/{tool}.json','w',encoding='utf-8'),ensure_ascii=False)
print(tool,'초',round(sum(r['sec'] for r in R.values()),1),'오류',{p:r['err'] for p,r in R.items() if r['err']})
