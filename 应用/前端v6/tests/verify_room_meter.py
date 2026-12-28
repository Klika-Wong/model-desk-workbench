"""Native meter parity without logging data, credentials or project paths."""
from pathlib import Path
import json,sys, tempfile, os, unittest, time
from datetime import date,timedelta,datetime
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'协作核心'))
from room_meter import RoomCompanyUsage
import company_usage as native
def verify():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'CLAUDE_CONFIG_DIR':folder+'/no-cli'}):
        home=Path(folder)
        codex=home/'sessions'
        cache=home/'index'
        log=codex/'2026/05/01/fake.jsonl'
        log.parent.mkdir(parents=True)
        day=datetime.now(native.ZONE).date()
        def reading(d,a):
            return json.dumps(dict(timestamp=d.isoformat()+'T04:00:00Z', type='event_msg',payload=dict(type='token_count',info=dict(total_token_usage=dict(input_tokens=a,output_tokens=1))))).encode()+b'\n'
        def check(d=day):
            ref=native.CompanyUsage(home,codex).today(d)
            test=RoomCompanyUsage(home,codex,store=cache)
            got=test.today(d)
            assert ref==got,'meter parity failed'
            return test.files.hits,got['calls']
        log.write_bytes(reading(day-timedelta(days=1),2))
        assert check()==(0,0)
        assert check()==(1,0)
        assert b'fake.jsonl' not in (cache/'empty.v2').read_bytes()
        assert check(day+timedelta(days=1))==(1,0)
        assert check(day-timedelta(days=1))==(0,1)
        assert check()==(0,0)
        assert check()==(1,0)
        with log.open('ab') as file:file.write(reading(day,7))
        assert check()==(0,1)
        assert check()==(0,1)
        log.write_bytes(b'')
        assert check()==(0,0)
        assert check()==(1,0)
        log.write_bytes(b'{"token_count" broken}\n')
        assert check()==(0,0) and check()==(0,0)
        (cache/'empty.v2').write_bytes(b'incomplete')
        log.write_bytes(reading(day,8))
        assert check()==(0,1)
        log.write_bytes(reading(day+timedelta(days=1),7))
        assert check()==(0,0)
        assert check(day+timedelta(days=1))==(0,1)
        busy=RoomCompanyUsage(home,codex,store=cache)
        expected=native.CompanyUsage(home,codex)
        assert busy._records(day-timedelta(days=1),day+timedelta(days=1))==expected._records(day-timedelta(days=1),day+timedelta(days=1))
        assert busy.today(day)==expected.today(day)
        assert busy.today(day+timedelta(days=1))==expected.today(day+timedelta(days=1))
        (home/'file').write_bytes(b'f')
        assert RoomCompanyUsage(home,codex,store=home/'file').today(day)==native.CompanyUsage(home,codex).today(day)
        log.unlink()
        assert check()==(0,0)
    print('PASS day, range, append, truncation, delete, parse failure, corrupt or unavailable index')
    with tempfile.TemporaryDirectory() as folder:
        import test_company_usage as suite
        class Isolated(RoomCompanyUsage):
            def __init__(self,*args,**kwargs):super().__init__(*args,store=Path(folder),**kwargs)
        suite.CompanyUsage=Isolated
        tests=unittest.defaultTestLoader.loadTestsFromModule(suite)
        result=unittest.TestResult();tests.run(result)
        print('Native meter cases',result.testsRun,'errors',len(result.errors),'failures',len(result.failures))
        if not result.wasSuccessful():raise AssertionError('native suite')

if __name__ == '__main__':
    verify()
