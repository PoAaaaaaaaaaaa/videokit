"""Real 1080p AI scene graph CI smoke; no network or speech engine needed."""
import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
import verify_ci_photo_job as ci


def build(root):
    folder = old(root)
    path = folder / 'job.json'
    job = json.loads(path.read_text())
    for i, s in enumerate(job['scenes']):
        s.pop('layout'); s.pop('keywords'); s.pop('on_screen')
        s['evidence_ids'] = ['ev_01']
        s['bg'] = ['#0f253d', '#050913']
        s['layers'] = [{'shape':'ellipse','box':[120,80,520,520],'color':'#07646a'},
                       {'text':f'图层 {i+1:02d}','box':[160,180,700,260],'size':108}]
        if 'visual' in s:
            v=s.pop('visual')
            s['layers'] += [{k:v[k] for k in ('file','credit','source','license','label','url')} | {'box':[780,50,780,700],'fit':'contain'}]
        if i==2:
            s['layers'].append({'file':'photo/s11.jpg','license':'本地合成夹具','box':[40,490,300,210],'time':[.3,.9]})
            s['poster']=.67
        if i in (0,1,4):
            s['layers'] += [{'shape':'rect','box':[50,650,1300,3],'color':'#c6e7eb'},
                            {'shape':'ellipse','box':[50,622,60,60],'move':[1240,0],'color':'#f59038'},
                            {'text':'分段显示','box':[790,280,650,160],'time':[.4,.85]},
                            {'shape':'rect','box':[850,450,200,15],'color':'#b0e4aa'}]
        if i==1:
            s['transition']='dissolve'
    path.write_text(json.dumps(job,ensure_ascii=False))
    return folder


old=ci._make_job
if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='vk-ci-director-') as tmp:
        root=Path(tmp)
        with patch.object(ci,'_make_job',build), patch.object(ci.tts_provider,'synthesize'):
            assert ci.run(root)==0
        work=next((root/'outputs').iterdir())
        base=ci.timeline_stage.load(work)
        assert all(s.layers for s in base.scenes)
        assert (work/'covers'/'cover_16x9_director.png').exists()
        sources=(work/'sources.md').read_text()
        assert sources.count('原图：')==2 and 'AI 自由分镜' in sources
        clip=next(work.glob('*16x9.mp4'))
        frames=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','packet=pts_time,dts_time','-of','json',str(clip)]))['packets']
        assert len(frames)==round(base.duration*30)
        assert all(abs(float(p[k])-i/30)<.001 for i,p in enumerate(frames) for k in ('pts_time','dts_time'))
        print('director OK; PTS/DTS:',len(frames))
