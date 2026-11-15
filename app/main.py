"""Small local web UI for submitting a video and viewing its transcript."""
import asyncio
import os
from pathlib import Path
import shutil
import tempfile
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, FileResponse
from app import storage
from app.processing import process_video
from app.stt import STTError

app = FastAPI(title='Конспект встреч')
if not os.environ.get('OPENROUTER_API_KEY'):
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=True)
PRESENTATION_DIR = Path(__file__).resolve().parents[1] / 'presentation'
_busy = False
_lock = asyncio.Lock()


@app.on_event('startup')
def startup():
    storage.recover_interrupted()


@app.get('/', response_class=HTMLResponse)
def index():
    return FileResponse(PRESENTATION_DIR / 'index.html', media_type='text/html')


@app.get('/index.html', response_class=HTMLResponse)
def index_page():
    return FileResponse(PRESENTATION_DIR / 'index.html', media_type='text/html')


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/workspace.html', response_class=HTMLResponse)
def workspace():
    return FileResponse(PRESENTATION_DIR / 'workspace.html', media_type='text/html')


@app.get('/styles.css')
def styles():
    return FileResponse(PRESENTATION_DIR / 'styles.css', media_type='text/css')


@app.get('/legacy-ui', response_class=HTMLResponse)
def legacy_ui():
    return '''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Расшифровка встреч</title>
<style>body{font:16px system-ui;max-width:900px;margin:40px auto;padding:0 18px;color:#172033}form,article{padding:20px;border:1px solid #d9dfeb;border-radius:12px;margin:18px 0}button{padding:10px 16px;cursor:pointer}pre{white-space:pre-wrap}.status{color:#53627a}article h2{font-size:18px}</style>
<h1>Расшифровка встреч</h1><form id="upload"><label>Видео MP4 или WebM (до 100 МБ)<br><input name="file" type="file" accept="video/mp4,video/webm,.mp4,.webm" required></label> <button>Загрузить и обработать</button><p id="msg" class="status"></p></form><section id="meetings"></section>
<script>const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));function transcript(m){return (m.transcript?.utterances||[]).map(u=>`Спикер ${Number.isInteger(u.speaker)?u.speaker+1:'не определён'}: ${u.text}`).join('\\n')}function saveTranscript(id){let m=window.meetings.find(x=>x.id===id),blob=new Blob(['\\ufeff'+transcript(m)],{type:'text/plain;charset=utf-8'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=(m.file_name||'расшифровка').replace(/\\.[^.]+$/,'')+'-расшифровка.txt';a.click();URL.revokeObjectURL(a.href)}async function refresh(){let r=await fetch('/api/meetings'),a=await r.json();window.meetings=a;document.querySelector('#meetings').innerHTML=a.map(m=>`<article><h2>${esc(m.file_name)}</h2><p>${esc(new Date(m.created_at).toLocaleString())} · ${esc(m.status)}</p>${m.error?`<p>${esc(m.error.message)}</p>`:''}${m.status==='done'?`<details><summary>Расшифровка и конспект</summary><h3>Конспект</h3><pre>${esc(JSON.stringify(m.summary,null,2))}</pre><h3>Полная расшифровка</h3><button onclick="saveTranscript('${esc(m.id)}')">Скачать расшифровку (.txt)</button><pre>${esc(transcript(m))}</pre></details>`:''}</article>`).join('');if(a.some(x=>x.status==='processing'))setTimeout(refresh,2000)}document.querySelector('#upload').onsubmit=async e=>{e.preventDefault();let msg=document.querySelector('#msg');msg.textContent='Загрузка и обработка…';let r=await fetch('/upload',{method:'POST',body:new FormData(e.target)}),j=await r.json();msg.textContent=r.ok?'Готово':(j.detail||'Ошибка');refresh()};refresh();</script></html>'''


@app.get('/api/meetings')
def meetings():
    return storage.list_meetings()


@app.post('/upload')
async def upload(file: UploadFile = File(...)):
    global _busy
    if Path(file.filename or '').suffix.lower() not in {'.mp4', '.webm'}:
        raise HTTPException(400, 'Выберите видео MP4 или WebM.')
    async with _lock:
        if _busy:
            raise HTTPException(409, 'Дождитесь завершения текущей обработки.')
        _busy = True
    meeting = None
    try:
        meeting = storage.create_meeting(file.filename)
        with tempfile.TemporaryDirectory(prefix='meeting-upload-') as temp:
            path = Path(temp) / Path(file.filename).name
            with path.open('wb') as out:
                while data := await file.read(1024 * 1024):
                    out.write(data)
            result = await asyncio.to_thread(process_video, path)
        meeting.update(result, status='done')
    except Exception as exc:
        if meeting is None:
            meeting = storage.create_meeting(file.filename)
        meeting.update(status='error', error={'code': getattr(exc, 'code', 'processing_error'), 'message': str(exc), 'detail': str(exc)})
    finally:
        if meeting is not None:
            storage.save(meeting)
        _busy = False
    return meeting
