"""Display prose as extracted text and native table regions as images.

This is a read-only projection. Parsed page text, chunks and financial facts
are never replaced by an image or by the display projection.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import pymupdf


@dataclass(frozen=True)
class TablePage:
    compact: str
    char_tables: tuple[int, ...]
    regions: tuple[tuple[float, ...], ...]


def _grids(page):
    horizontal=[];vertical=[]
    for drawing in page.get_drawings():
        for item in drawing['items']:
            if item[0]=='l':
                a,b=item[1:3]
                if abs(a.y-b.y)<1 and abs(a.x-b.x)>15:
                    horizontal.append((min(a.x,b.x),max(a.x,b.x),(a.y+b.y)/2))
                elif abs(a.x-b.x)<1 and abs(a.y-b.y)>5:
                    vertical.append(((a.x+b.x)/2,min(a.y,b.y),max(a.y,b.y)))
            elif item[0]=='re':
                r=item[1]
                if r.width>15:
                    horizontal.extend(((r.x0,r.x1,r.y0),(r.x0,r.x1,r.y1)))
                if r.height>5:
                    vertical.extend(((r.x0,r.y0,r.y1),(r.x1,r.y0,r.y1)))
    parent=list(range(len(horizontal)+len(vertical)))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    def union(a,b):parent[root(a)]=root(b)
    for i,(left,right,y) in enumerate(horizontal):
        for j,(x,top,bottom) in enumerate(vertical):
            if left-1.5<=x<=right+1.5 and top-1.5<=y<=bottom+1.5:
                union(i,len(horizontal)+j)
    groups={}
    for i,line in enumerate(horizontal):groups.setdefault(root(i),{'h':[],'v':[]})['h'].append(line)
    for i,line in enumerate(vertical):groups.setdefault(root(len(horizontal)+i),{'h':[],'v':[]})['v'].append(line)
    regions=[]
    for group in groups.values():
        hs,vs=group['h'],group['v']
        ys={round(h[2]) for h in hs};xs={round(v[0]) for v in vs}
        if not (len(ys)>=2 and len(xs)>=3):continue
        rect=pymupdf.Rect(min(h[0] for h in hs),min(min(ys),min(v[1] for v in vs)),
            max(h[1] for h in hs),max(max(ys),max(v[2] for v in vs)))
        if rect.width>35 and rect.height>8:regions.append(rect)
    # Overlapping cell backgrounds belong to one table, not separate images.
    merged=[]
    for rect in sorted(regions,key=lambda r:(r.y0,r.x0)):
        matches=[r for r in merged if (r+(-1,-1,1,1)).intersects(rect)]
        for old in matches:rect|=old;merged.remove(old)
        merged.append(rect)
    return sorted(merged,key=lambda r:(r.y0,r.x0))


def _page_projection(page) -> TablePage:
    regions=_grids(page)
    raw=page.get_text('rawdict')
    chars=[c for b in raw['blocks'] for line in b.get('lines',[]) for span in line['spans'] for c in span['chars'] if not c['c'].isspace()]
    compact=''.join(c['c'] for c in chars)
    native=''.join(page.get_text().split())
    if compact!=native:
        # An uncertain text mapping must not hide any original characters.
        return TablePage(native,tuple([-1]*len(native)),())
    assigned=[]
    for char in chars:
        r=pymupdf.Rect(char['bbox']);center=pymupdf.Point((r.x0+r.x1)/2,(r.y0+r.y1)/2)
        assigned.append(next((i for i,table in enumerate(regions) if table.contains(center)),-1))
    # Require real table text, and expand enough to keep whole glyph boxes.
    valid=[];remap={}
    for i,rect in enumerate(regions):
        inside=[pymupdf.Rect(c['bbox']) for c,t in zip(chars,assigned) if t==i]
        if not inside:continue
        # Highlighted prose is often made from many adjacent gray rectangles.
        # It is not a table: require actual dark rules in both directions or
        # at least two text rows with separated cells (shaded borderless table).
        h_rules=False;v_rules=False
        for drawing in page.get_drawings():
            color=drawing.get('color') or drawing.get('fill')
            if color is None:continue
            dark=(sum(color)/len(color)<.65) if len(color)!=4 else (color[3]>.35)
            if not dark:continue
            r=drawing['rect']
            if not (r+(-1,-1,1,1)).intersects(rect):continue
            if r.width>15 and r.height<2:h_rules=True
            if r.height>5 and r.width<2:v_rules=True
        rows=[]
        for r in sorted(inside,key=lambda r:(r.y0,r.x0)):
            y=(r.y0+r.y1)/2
            row=next((row for row in rows if abs(row[0]-y)<3),None)
            if row is None:rows.append([y,[r]])
            else:row[1].append(r)
        separated=0
        for _,row in rows:
            row.sort(key=lambda r:r.x0)
            if any(b.x0-a.x1>10 for a,b in zip(row,row[1:])):separated+=1
        if not (h_rules and v_rules) and separated<2:continue
        for box in inside:rect|=box
        crop=rect+(-2,-2,2,2)
        for char,t in zip(chars,assigned):
            if t==i:continue
            r=pymupdf.Rect(char['bbox'])
            if r.y1<=rect.y0 and r.y0<crop.y0<r.y1:crop.y0=r.y1+.2
            if r.y0>=rect.y1 and r.y0<crop.y1<r.y1:crop.y1=r.y0-.2
        unrotated=pymupdf.Rect(0,0,page.cropbox.width,page.cropbox.height)
        crop=crop & unrotated
        if page.rotation:crop=crop*page.rotation_matrix
        remap[i]=len(valid);valid.append(tuple(crop))
    return TablePage(compact,tuple(remap.get(i,-1) for i in assigned),tuple(valid))


@lru_cache(maxsize=24)
def _load(path: str,mtime_ns: int,size: int) -> tuple[TablePage,...]:
    with pymupdf.open(path) as doc:
        if doc.needs_pass:return ()
        return tuple(_page_projection(page) for page in doc)


def table_pages(path: Path) -> dict[int,TablePage]:
    try:
        path=path.resolve();stat=path.stat()
        return dict(enumerate(_load(str(path),stat.st_mtime_ns,stat.st_size),1))
    except (OSError,ValueError,RuntimeError):return {}


def text_and_tables(text: str,page_number: int,projection: TablePage | None) -> list[dict]:
    """Remove characters from display text only when present in the table image."""
    compact=''.join(text.split())
    if not compact or projection is None or not projection.regions:
        return [{'kind':'text','text':text}] if text.strip() else []
    offset=projection.compact.find(compact)
    if offset<0 or projection.compact.find(compact,offset+1)>=0:
        return [{'kind':'text','text':text}]
    blocks=[];pending=[];shown=set();position=offset
    def flush():
        value=''.join(pending).strip();pending.clear()
        if value:blocks.append({'kind':'text','text':value})
    for char in text:
        if char.isspace():
            pending.append(char);continue
        table=projection.char_tables[position];position+=1
        if table<0:pending.append(char)
        elif table not in shown:
            flush();blocks.append({'kind':'table','text':'','page_number':page_number,'table_index':table});shown.add(table)
    flush()
    return blocks


def apply_table_blocks(citation,projections: dict[int,TablePage]):
    for passage in [*citation.source_passages,*citation.source_context]:
        if passage.page_start!=passage.page_end:continue
        passage.display_blocks=text_and_tables(passage.text,passage.page_start,projections.get(passage.page_start))
        passage.original_layout=any(b['kind']=='table' for b in passage.display_blocks)
