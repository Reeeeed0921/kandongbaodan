from io import BytesIO
import uuid
import pymupdf
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.api.auth import get_auth_store
from app.api.policies import get_storage
from app.main import app
from app.services.auth_store import AuthStore
from app.services.policy_storage import PolicyStorage
from app.services.pdf_page_image import render_original_page, visual_clip, PageImageError


@pytest.fixture
def page_case(tmp_path,monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings,'auth_mock_enabled',True)
    monkeypatch.setattr(settings,'app_env','test')
    storage=PolicyStorage(tmp_path/'uploads');auth=AuthStore(tmp_path/'auth.sqlite3')
    token,user=auth.create_mock_session();pid=str(uuid.uuid4());auth.bind_policy(pid,user.id)
    folder=storage.policy_dir(pid);folder.mkdir(parents=True);path=folder/'original.pdf'
    with pymupdf.open() as pdf:
        page=pdf.new_page(width=400,height=300)
        page.draw_rect((30,30,180,100),fill=(1,0,0))
        page.draw_rect((180,30,340,100),fill=(0,0,1))
        page.insert_text((40,70),'ROW 1 COLUMN 1')
        page.insert_text((190,70),'ROW 1 COLUMN 2')
        second=pdf.new_page(width=400,height=300);second.insert_text((50,80),'SECOND PAGE')
        second.set_rotation(90)
        pdf.save(path)
    old=dict(app.dependency_overrides)
    app.dependency_overrides[get_auth_store]=lambda:auth
    app.dependency_overrides[get_storage]=lambda:storage
    try:
        with TestClient(app) as client:
            yield client,path,pid,token
    finally:
        app.dependency_overrides.clear();app.dependency_overrides.update(old)


def test_page_endpoint_preserves_real_pixels_columns_and_auth(page_case):
    client,path,pid,token=page_case;url=f'/api/v1/policies/{pid}/document-pages/1/image'
    assert client.get(url).status_code==401
    headers={'Authorization':f'Bearer {token}'}
    response=client.get(url,headers=headers)
    assert response.status_code==200 and response.headers['content-type']=='image/png'
    assert 'no-store' in response.headers['cache-control']
    actual=Image.open(BytesIO(response.content))
    with pymupdf.open(path) as source:
        expected=source[0].get_pixmap(matrix=pymupdf.Matrix(2.5,2.5),colorspace=pymupdf.csRGB,alpha=False)
    assert actual.size==(1000,750)
    assert actual.tobytes()==expected.samples
    assert actual.getpixel((200,120))==(255,0,0)
    assert actual.getpixel((600,120))==(0,0,255)
    assert client.get(url.replace(pid,str(uuid.uuid4())),headers=headers).status_code==404


@pytest.mark.parametrize('page',[0,-1,3,9999])
def test_out_of_range_does_not_return_another_page(page_case,page):
    client,_,pid,token=page_case
    response=client.get(f'/api/v1/policies/{pid}/document-pages/{page}/image',headers={'Authorization':f'Bearer {token}'})
    assert response.status_code==404


def test_rotation_and_corrupt_source_fail_safely(page_case):
    _,path,_,_=page_case
    with Image.open(BytesIO(render_original_page(path,2))) as image:
        assert image.size==(750,1000)
    path.write_bytes(b'corrupt pdf')
    with pytest.raises(PageImageError) as error:render_original_page(path,1)
    assert error.value.status_code==422


def test_focused_grid_keeps_merged_header_caption_and_note_without_page_whitespace(tmp_path):
    path=tmp_path/'grid.pdf'
    with pymupdf.open() as pdf:
        page=pdf.new_page(width=600,height=800)
        page.insert_text((60,80),'Table 1 - original chart')
        for y in [90,120,150,180,210]:page.draw_line((60,y),(500,y))
        for x in [60,500]:page.draw_line((x,90),(x,210))
        for x in [200,350]:page.draw_line((x,120),(x,210))
        page.insert_text((70,110),'MERGED AGE HEADER')
        page.insert_text((70,140),'GROUP A');page.insert_text((210,140),'1');page.insert_text((360,140),'0')
        page.insert_text((60,230),'Note: mandatory qualifying condition')
        # Use a Unicode note marker from the same source, not a generated label.
        page.insert_text((60,247),'End of table note')
        pdf.save(path)
    before=path.read_bytes()
    with pymupdf.open(path) as source:
        rect=visual_clip(source[0]);assert rect.y0<80 and rect.x0<=60 and rect.x1>=500 and rect.y1>=250
        assert rect.height<300 and rect.width<500
        expected=source[0].get_pixmap(matrix=pymupdf.Matrix(3,3),clip=rect,colorspace=pymupdf.csRGB,alpha=False)
    image=Image.open(BytesIO(render_original_page(path,1,focus_visual=True)))
    assert image.tobytes()==expected.samples
    assert path.read_bytes()==before


def test_focused_endpoint_keeps_auth_and_rotated_page(page_case):
    client,path,pid,token=page_case;url=f'/api/v1/policies/{pid}/document-pages/2/image?focus_visual=true'
    assert client.get(url).status_code==401
    response=client.get(url,headers={'Authorization':f'Bearer {token}'})
    assert response.status_code==200
    assert response.content==render_original_page(path,2,focus_visual=True)
