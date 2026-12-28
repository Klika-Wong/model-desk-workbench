"""Run against the room build only. All requests stay inside ASGI and carry no project data."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
import tempfile

import httpx

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'协作核心'))
import v6_server

async def check(folder):
    dist=root/'前端v6/dist'
    fake=SimpleNamespace(dispatch=lambda *args: {})
    with patch.object(v6_server,'WorkbenchService',return_value=fake):
        app=v6_server.create_app(folder,dist_dir=dist)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1') as client:
        unauth=await client.get('/cabin/standard/gemini.webp')
        assert unauth.status_code==403
        client.headers['x-wb-nonce']=app.state.auth_nonce
        checked=0
        for file in (dist/'cabin').rglob('*'):
            if not file.is_file():continue
            p=file.relative_to(dist)
            resp=await client.get('/'+p.as_posix())
            assert resp.status_code==200,p
            allow=(p.suffix in ('.webp','.svg') and 'actors' not in p.parts)
            expected='private, max-age=300' if allow else 'no-store'
            assert resp.headers.get('cache-control')==expected,p
            checked+=1
        for path,status in [('/',200),('/api/v6/habitat/preferences',200),('/api/v6/cabin/sky.svg',200),
                            ('/cabin/cast/nosuchfile.webp',404),('/cabin/missing.json',404)]:
            resp=await client.get(path)
            assert resp.status_code==status and resp.headers.get('cache-control')=='no-store',path
        post=await client.post('/api/v6/habitat/snapshot',json={})
        assert post.status_code==200 and post.headers.get('cache-control')=='no-store'
        bad=await client.get('/cabin/partners-12.webp',headers={'origin':'https://invalid.example'})
        assert bad.status_code==403
        print('PASS',checked,'packaged cabin files, API, index, error, origin and unauthenticated requests')
with tempfile.TemporaryDirectory() as tmp:
    asyncio.run(check(Path(tmp)))