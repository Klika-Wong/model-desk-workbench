import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

import mcp_center as center


class CenterTests(unittest.TestCase):
    def test_cli_precedence(self):
        import codex_cli
        with patch("codex_cli.shutil.which",return_value="custom-cli"):
            self.assertEqual(codex_cli.executable(),"custom-cli")

    def test_http_discovery(self):
        import socket
        import threading
        import time
        import uvicorn
        from mcp.server.fastmcp import FastMCP
        service=FastMCP("sample",stateless_http=True,json_response=True)
        @service.tool()
        def sample_tool():
            return "ok"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            url="http://127.0.0.1:%d/mcp"%sock.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(service.streamable_http_app(),log_level="error"))
            worker=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
            worker.start()
            try:
                for _ in range(100):
                    if server.started: break
                    time.sleep(.02)
                added=center.manage(self.project,dict(self.sample,kind="http",url=url,env=[]))
                self.assertEqual(added["servers"][0]["tools"],[dict(name="sample_tool",readOnly=False)])
            finally:
                server.should_exit=True
                worker.join(5)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.start = patch.dict(os.environ, {"LOCALAPPDATA":str(self.root)})
        self.start.start()
        self.addCleanup(self.start.stop)
        self.sample = dict(project=str(self.project), action="add", name="sample", kind="stdio",
                           command=sys.executable, args=["sample.py"], env=["DEMO_VAR"])
        self.catalog = [dict(name="read",readOnly=True),dict(name="write",readOnly=False)]

    def add(self):
        with patch("mcp_center.discover",return_value=self.catalog):
            return center.manage(self.project,self.sample)["servers"][0]

    def change(self, record, action="grant", **fields):
        return center.manage(self.project,dict(project=str(self.project),name="sample",
                             revision=record["revision"],action=action,**fields))["servers"]

    def test_grants_and_stale_updates(self):
        s = self.add()
        self.assertFalse(center.servers(self.project,"codex"))
        granted = self.change(s,enabled=True,hosts=["codex"],allowed=["read","write"])[0]
        self.assertEqual(center.permitted(granted,"codex",True),["read"])
        self.assertFalse(center.servers(self.project,"claude"))
        self.assertFalse(center.servers(self.root,"codex"))
        specs = center.servers(self.project,"codex")
        self.assertEqual(tomllib.loads(center.codex_config(specs))["mcp_servers"]["sample"]["args"], specs["sample"]["args"])
        with self.assertRaises(ValueError):
            self.change(s,"delete")
        with patch("mcp_center.discover",return_value=[dict(name="read",readOnly=False)]):
            tested=self.change(granted,"test")[0]
        self.assertEqual(tested["allowed"],[])
        self.assertFalse(center.servers(self.project,"codex"))
        self.assertFalse(self.change(tested,"delete"))

    def test_invalid_transports_and_project_switch(self):
        for url in ("http://remote.invalid/mcp","https://user@example.org","https://example.org/?k=x"):
            with self.assertRaises(ValueError):
                center.validate(dict(self.sample,kind="http",url=url))
        with self.assertRaises(ValueError):
            center.manage(self.root,self.sample)
        with self.assertRaises(ValueError):
            center.validate(dict(self.sample,args=["--password","placeholder"]))
        self.assertEqual(center.validate(dict(self.sample,kind="http",url="https://example.org/mcp"))["kind"],"http")

    @unittest.skipUnless(os.name=="nt","Windows DPAPI")
    def test_private_binding(self):
        saved = self.change(self.add(),"save_value", variable="DEMO_VAR",value="fixture-value")[0]
        self.assertEqual(saved["saved"],["DEMO_VAR"])
        self.assertNotIn("sealed",saved)
        key = center.scope(self.project)
        self.assertNotIn("fixture-value",center.config_path(key).read_text())
        record = center.load(key)["sample"]
        self.assertEqual(center.credential(key,record,"DEMO_VAR"),"fixture-value")
        with self.assertRaises(ValueError):
            center.credential(center.scope(self.root),record,"DEMO_VAR")
        self.assertEqual(self.change(saved,"clear_value",variable="DEMO_VAR")[0]["saved"],[])

    def test_real_stdio_and_revocation(self):
        script = self.root/"demo.py"
        script.write_text("""from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
server = FastMCP('fixture')
@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup():
    return 'sample-output'
@server.tool()
def change():
    return 'not-allowed'
server.run()
""",encoding="utf8")
        entry=center.manage(self.project,dict(self.sample,args=[str(script)]))["servers"][0]
        granted=self.change(entry,enabled=True,hosts=["codex"],allowed=["lookup"])[0]
        spec=center.servers(self.project,"codex")["sample"]
        async def probe():
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            params=StdioServerParameters(**spec,env={"LOCALAPPDATA":str(self.root)})
            async with stdio_client(params) as (r,w):
                async with ClientSession(r,w) as client:
                    await client.initialize()
                    self.assertEqual(list(await center.tools(client)),["lookup"])
                    self.assertFalse((await client.call_tool("lookup",{})).isError)
                    self.change(granted,enabled=False,hosts=["codex"],allowed=["lookup"])
                    self.assertTrue((await client.call_tool("lookup",{})).isError)
        asyncio.run(asyncio.wait_for(probe(),timeout=40))
        calls=center.manage(self.project)["calls"]
        self.assertTrue(any(c["status"]=="completed" for c in calls))
        self.assertNotIn("sample-output",json.dumps(calls))

    def test_interpreter_path_keeps_venv_and_rejects_a_changed_target(self):
        original = Path(sys.executable)
        if os.name == "nt":
            self.assertEqual(center.validate(self.sample)["command"], str(original.resolve()))
            return
        env = self.root / "isolated venv"
        program = env / "bin" / "python3"
        program.parent.mkdir(parents=True)
        program.symlink_to(original)
        data = dict(self.sample, command=str(program))
        self.assertEqual(center.validate(data)["command"], str(original.resolve()))
        (env / "pyvenv.cfg").write_text("home = fixture\n", encoding="utf8")
        entry = center.validate(data)
        self.assertEqual(entry["command"], str(program))
        self.assertEqual(entry["command_target"], str(original.resolve()))
        self.assertNotIn("command_target", center.view(dict(entry, tools=[])))

        async def connect():
            async with center.connect(entry, "unused"):
                self.fail("unexpected connection")

        (env / "pyvenv.cfg").unlink()
        with self.assertRaisesRegex(ValueError, "重新登记"):
            asyncio.run(connect())
        (env / "pyvenv.cfg").write_text("home = fixture\n", encoding="utf8")
        program.unlink()
        other = env / "other"
        other.touch()
        program.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "重新登记"):
            asyncio.run(connect())
