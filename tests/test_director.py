"""Contract, timing, image authorization and real FFmpeg overlay parity."""
import json
import subprocess
import sys
from pathlib import Path
import pytest
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from videokit import prepared,storyboard,timeline,sources
from videokit.render import director as d,compose,draw,encode
from videokit.schemas import Timeline


def graph():
    ev=prepared.parse_evidence([dict(url='https://example.org/test',id='ref',quote='原始文字内容仅供本机测试使用。')])
    shots=[dict(bg='#101010',voiceover='请跟着这个移动的红点观察画面。',evidence_ids=['ref'],layers=[
        dict(shape='rect',box=[100,150,100,100],move=[1000,0],color='#ff0000'),
        dict(shape='rect',box=[100,400,300,100],color='#00ff00',time=[.4,.7]),
        dict(shape='ellipse',box=[200,420,60,60],color='#0000ff')]) for _ in range(3)]
    return ev,shots


def test_director_timeline_replay():
    ev,shots=graph(); shots[1]['poster']=0
    board=prepared.parse_scenes(shots,ev)
    assert all(s.layout=='canvas' for s in board.scenes)
    plan=timeline.build(board,{s.id:('a.wav',4.65) for s in board.scenes},'silent',180,800,450)
    replay=Timeline.model_validate_json(plan.model_dump_json())
    assert replay.scenes[1].poster==0 and replay.scenes[1].layers==shots[1]['layers']
    assert not timeline.check_verbatim(plan,board)
    r=draw.SceneRenderer(replay,replay.scenes[1],1,3,'')
    assert r.background_at(7.5).getpixel((320,100))==(255,0,0)
    assert encode._static_key(replay,225,1,0) is None
    assert storyboard.from_llm({'scenes':shots},ev).scenes[0].layout=='canvas'


@pytest.mark.parametrize('patch',[{'box':[1,2,1700,90]},{'opacity':0},{'move':[1800,0]},{'time':[.9,.4]},{'shape':'oval'},{'stroke':-1},{'color':'blue'},{'code':'ignore'},{'box':[True,1,2,3]},{'move':[float('nan'),1]}])
def test_layer_validation(patch):
    ev,shots=graph();shots[2]['layers'][0].update(patch)
    with pytest.raises(prepared.PreparedError,match='scene #3: layer 1'):
        prepared.parse_scenes(shots,ev)


def test_director_rights_and_sources(tmp_path):
    ev,shots=graph();(tmp_path/'photo').mkdir()
    for key in ['a','b']:
        file=f'photo/{key}.png'; Image.new('RGB',(540,610),'#345678').save(tmp_path/file)
        shots[0]['layers'].append(dict(file=file))
    with pytest.raises(prepared.PreparedError,match='license'):
        prepared.parse_scenes(shots,ev,tmp_path)
    ledger={f'photo/{k}.png':dict(license='CC0',credit=f'author_{k}') for k in 'ab'}
    (tmp_path/'photo/_ledger.json').write_text(json.dumps(ledger))
    board=prepared.parse_scenes(shots,ev,tmp_path)
    text=sources.build(board,ev,'director');assert text.count('原图：')==2 and 'author_b' in text
    shots[1]['layers']=[dict(file='photo/../test.jpg',license='CC0')]
    with pytest.raises(prepared.PreparedError):prepared.parse_scenes(shots,ev,tmp_path)


def test_proof_selected_frames(tmp_path):
    _,shots=graph();shot=shots[0];shot['number']=4
    shot['layers'].append(dict(shape='polygon',points=[[0,0],[.9,.8],[.3,.4]],box=[140,140,400,400],opacity=.55))
    path=tmp_path/'board.jpg'; result=d.proof(dict(shots=[shot],times=[0,.5,1],captions=True),tmp_path,path)
    assert result['frames']==3 and Image.open(path).size==(1280,780)
    with pytest.raises(ValueError):d.proof(dict(shots=[shot]*9,times=[0,.5,1]),tmp_path,path)


def test_ffmpeg_layer_clock_matches_proof(tmp_path):
    ev,shots=graph();board=prepared.parse_scenes(shots,ev)
    plan=timeline.build(board,{s.id:('a.wav',3.65) for s in board.scenes},'silent',180,800,450)
    planner=compose._Planner(plan,'',tmp_path,tmp_path/'assets');jobs=planner.plan();assert len(jobs)==3
    j=jobs[0];assert j['kind']=='canvas' and len(j['overlays'])==3
    compose._run_segment(planner,j,30,True)
    buf=subprocess.check_output(['ffmpeg','-v','error','-i',j['out'],'-vf',"select='eq(n,12)+eq(n,60)+eq(n,108)'",'-vsync','0','-f','rawvideo','-pix_fmt','rgb24','-'])
    size=800*450*3;assert len(buf)==size*3
    art=list(d.pieces(shots[0]['bg'],shots[0]['layers'],tmp_path,(800,450)))
    for i,t in enumerate([.1,.5,.9]):
        actual=Image.frombytes('RGB',(800,450),buf[size*i:size*(i+1)])
        expected=d.frame(art,t)
        for pt in [(round(75+t*500),100),(70,220),(115,225),(201,96)]:
            assert max(abs(a-b) for a,b in zip(actual.getpixel(pt),expected.getpixel(pt)))<22
