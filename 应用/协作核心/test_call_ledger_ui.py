import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from call_ledger import CallLedger
from project_connector import Exchange
from workbench_ui import create_ui_server


class CallPageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name).resolve()
        (self.root/'工作台新界面').mkdir()
        self.ledger=CallLedger(self.root)
        self.meta=dict(task_id='fixture',phase='review',attempt=1,agent='fixture',model='fixture',usage_profile='fixture-v1')

    def tearDown(self): self.temp.cleanup()

    def test_paging_total_order_and_unknowns(self):
        for i in range(55): self.ledger.begin(f'call-{i:03}',self.meta)
        self.ledger.finish('call-054','failed',None,[])
        a=self.ledger.page(); b=self.ledger.page(offset=50)
        self.assertEqual(a['total'],55)
        self.assertEqual(len(a['calls']),50)
        self.assertEqual(len(b['calls']),5)
        self.assertFalse({r['id'] for r in a['calls']} & {r['id'] for r in b['calls']})
        latest=a['calls'][0]
        self.assertEqual(latest['id'],'call-054')
        self.assertIsNone(latest['result']['duration_ms'])
        self.assertIsNone(latest['review'])
        self.assertIsNone(a['calls'][1]['result'])

    def test_bounds(self):
        for limit,offset in [(0,0),(101,0),(True,0),(1,-1),(1,True),(1,1000001)]:
            with self.assertRaises(ValueError): self.ledger.page(limit,offset)
        self.assertEqual(self.ledger.page()['calls'],[])

    def test_http_readonly_endpoint_and_origin(self):
        self.ledger.begin('call',self.meta)
        server=create_ui_server(Exchange(self.root),port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}/api/workbench/calls'
        try:
            with urlopen(base+'?limit=1&offset=0',timeout=5) as response:
                page=json.load(response)
            self.assertEqual(page['project'],str(self.root))
            self.assertEqual(page['total'],1)
            for query in ['?limit=101','?offset=-1','?limit=x','?limit=1&limit=2','?other=1','?limit=']:
                with self.subTest(query=query):
                    with self.assertRaises(HTTPError) as error: urlopen(base+query,timeout=5)
                    self.assertEqual(error.exception.code,400)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base,headers={'Origin':'https://example.invalid'}),timeout=5)
            self.assertEqual(error.exception.code,403)
            self.assertEqual(self.ledger.get('call')['result'],None)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=5)


if __name__=='__main__': unittest.main()
