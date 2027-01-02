import sys,pymupdf
sys.path.insert(0,sys.argv[1]+'/code'); from checks import PAGES,load
for p in PAGES:
    n,i=p.split('-'); d=pymupdf.open(f'{sys.argv[1]}/pdf/{n}.pdf'); o=pymupdf.open(); o.insert_pdf(d,from_page=int(i)-1,to_page=int(i)-1); o.save(f'{sys.argv[1]}/page/{p}.pdf',garbage=3,deflate=True)
print(len(load()),'항목',len(PAGES),'쪽')
