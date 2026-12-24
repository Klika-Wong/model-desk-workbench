"""Local-only MCP process reuse, tool isolation and live revocation."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp.types import Tool, ToolAnnotations
import mcp_center as center
from codex_warm import Worker


class WarmMCPTests(unittest.TestCase):
    def test_ready_requires_every_server(self):
        w = Worker.__new__(Worker)
        w.startup = {"one":"ready"}
        w.receive = lambda: w.startup.update(two="ready")
        w.ready(("one","two"))
        for state in ("failed","cancelled"):
            w.startup["one"] = state
            with self.assertRaises(RuntimeError):
                w.ready(("one","two"))

    def test_only_registered_readers(self):
        hints = dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
        def stamp(h, schema=None):
            return center.reuse_signature(Tool(name="lookup", inputSchema=schema or {"type":"object"},
                                                annotations=ToolAnnotations(**h)))
        sig = stamp(hints)
        self.assertTrue(sig)
        self.assertNotEqual(sig,stamp(hints, {"type":"object","properties":{"id":{"type":"string"}}}))
        for k,v in hints.items():
            self.assertIsNone(stamp(dict(hints, **{k:not v})))
            self.assertIsNone(stamp({n:b for n,b in hints.items() if n!=k}))
        read = dict(name="lookup",readOnly=True,reuseSignature=sig)
        entry = dict(kind="stdio", name="sample", enabled=True, hosts=["codex"], allowed=["lookup"],
                     revision="abc", tools=[read,dict(name="change",readOnly=False)])
        self.assertTrue(center.reusable_entry(entry,"codex"))
        for changes in [dict(env=["DEMO"]),dict(sealed={"DEMO":"fixture"}),dict(kind="http"),
                        dict(allowed=["lookup","change"]),dict(enabled=False),dict(name="ledger_codex"),
                        dict(tools=[dict(name="lookup",readOnly=True)]), dict(ledger_mode="shared")]:
            self.assertFalse(center.reusable_entry(dict(entry,**changes),"codex"))
        with patch.object(center,"load",return_value={"sample":entry}):
            specs = center.servers(Path.cwd(),"codex")
            self.assertTrue(center.warm_servers(Path.cwd(),specs))
            s = specs["sample"]
            for update in (dict(command="other"),dict(args=[*s["args"],"role:x"]),
                           dict(args=[*s["args"][:-2],"old","granted"]),dict(env={})):
                self.assertFalse(center.warm_servers(Path.cwd(),{"sample":dict(s,**update)}))

    def test_relay_rechecks_grants_and_reads_live(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(project)))
        script = project / "sample.py"
        marker = project / "value"
        script.write_text("""from pathlib import Path
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
server = FastMCP('sample')
@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                        idempotentHint=True, openWorldHint=False))
def lookup():
    return Path(__file__).with_name('value').read_text()
server.run()
""", encoding="utf8")
        base = dict(project=str(project), name="sample")
        entry = center.manage(project,dict(base,action="add",kind="stdio",command=sys.executable,
                                          args=[str(script)],env=[]))["servers"][0]
        self.assertEqual(entry["tools"],[dict(name="lookup",readOnly=True)])
        grant = dict(base,action="grant",allowed=["lookup"],hosts=["codex"])
        rec = center.manage(project,dict(grant,enabled=True,revision=entry["revision"]))["servers"][0]
        specs = center.servers(project,"codex")
        spec = center.warm_servers(project,specs)["sample"]
        self.assertEqual(spec["args"][-1],"warm_read")
        async def probe():
            params = StdioServerParameters(**spec,env={"LOCALAPPDATA":str(project)})
            async with stdio_client(params) as (r,w):
                async with ClientSession(r,w) as client:
                    await client.initialize()
                    for value in ("one","two"):
                        marker.write_text(value)
                        result = await client.call_tool("lookup",{})
                        self.assertFalse(result.isError)
                        self.assertEqual(result.content[0].text,value)
                    center.manage(project,dict(grant,enabled=False,revision=rec["revision"]))
                    self.assertTrue((await client.call_tool("lookup",{})).isError)
                    self.assertFalse(center.warm_servers(project,specs))
        asyncio.run(asyncio.wait_for(probe(),timeout=40))

