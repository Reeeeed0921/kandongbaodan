"""Real official PDFs: text stays selectable; table pixels keep row relations."""
from collections import Counter
from io import BytesIO
import hashlib,json,os
from pathlib import Path
import pymupdf
from PIL import Image
import pytest
from app.parsers.pdf_parser import clean_text
from app.services.table_projection import table_pages,text_and_tables
from app.services.pdf_page_image import render_original_page,PageImageError

CORPUS=Path(os.environ.get('ONLINE_POLICY_CORPUS','__not_configured__'))
CASES={'picc_liability':[13],'taikang_accident':[8],'cpic_outpatient':[14,15],
       'taikang_annuity':[3,4],'picc_accident':list(range(10,20)),'fosun_maternity':[16]}
pytestmark=pytest.mark.skipif(not (CORPUS/'samples.json').is_file(),reason='real public PDF corpus not configured')

@pytest.mark.parametrize('key',CASES)
def test_hybrid_keeps_every_source_character_and_analysis_text(key):
    path=CORPUS/'samples'/f'{key}.pdf';before=hashlib.sha256(path.read_bytes()).hexdigest()
    projections=table_pages(path)
    with pymupdf.open(path) as doc:
        for page in doc:
            text=clean_text(page.get_text());projection=projections[page.number+1]
            blocks=text_and_tables(text,page.number+1,projection)
            plain=''.join(b['text'] for b in blocks)
            table=''.join(c for c,t in zip(projection.compact,projection.char_tables) if t>=0)
            count=lambda value:Counter(''.join(value.split()))
            assert count(plain)+count(table)==count(text)
            if page.number+1 in CASES[key]:assert any(b['kind']=='table' for b in blocks)
        if key=='fosun_maternity':
            # Highlighted ordinary exclusions must remain extracted prose.
            assert not projections[7].regions
            blocks=text_and_tables(clean_text(doc[6].get_text()),7,projections[7])
            assert all(b['kind']=='text' for b in blocks)
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before

@pytest.mark.parametrize('key',CASES)
def test_table_only_image_uses_real_grid_and_text_is_left_outside(key):
    path=CORPUS/'samples'/f'{key}.pdf';projections=table_pages(path)
    with pymupdf.open(path) as doc:
        for pno in CASES[key]:
            projection=projections[pno];assert projection.regions
            for index,bounds in enumerate(projection.regions):
                rect=pymupdf.Rect(bounds);scale=min(3,2200/max(rect.width,rect.height))
                pix=doc[pno-1].get_pixmap(matrix=pymupdf.Matrix(scale,scale),clip=rect,colorspace=pymupdf.csRGB,alpha=False)
                actual=Image.open(BytesIO(render_original_page(path,pno,table_index=index)))
                assert actual.tobytes()==pix.samples
        if key=='taikang_annuity':
            # Real page 4 has prose, a 2-row benefit-rate table, then prose.
            blocks=text_and_tables(clean_text(doc[3].get_text()),4,projections[4])
            kinds=[b['kind'] for b in blocks]
            assert kinds==['text','table','text']
            table_text=''.join(c for c,t in zip(projections[4].compact,projections[4].char_tables) if t>=0)
            assert all(term in table_text for term in ('3年交','5年交','30%','50%'))
            assert '30%' in clean_text(doc[3].get_text())  # retained for RAG
    with pytest.raises(PageImageError):render_original_page(path,CASES[key][0],table_index=999)
