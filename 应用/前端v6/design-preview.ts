import type { Plugin } from "vite";

// The visual editor runs the same React components, backed only by example data.
const project = { name: "工作台设计预览", path: "示例工作区", primary: true };
const samples: Record<string, unknown> = {
  bootstrap: {
    project_epoch: 0, active_project: project, projects: [project], hosts: {}, runs: [],
    pool: { entries: [], workflow: { enabled: false, paid_allowed: false, model_scope: "all" } },
  },
  workspace: {
    project: project.path, home: project.path,
    document: { exists: true, path: "示例 · 项目文档", content: "# 工作台界面\n在 Claude 预览中点选标题、按钮或侧栏，再输入修改意见。" },
    sources: [], migrations: [],
    inventory: [{ path: "示例工作区", counts: { "任务": 3, "调用": 24 }, errors: [] }],
    runtime_paths: { tasks: "示例任务", memory: "示例记忆" },
  },
  "workspace/legacy-tasks": { tasks: [] },
  "workspace/legacy-memory": { entries: [] },
  runs: { runs: [] },
  "usage/atlas": { projects: [], hours: [], calls: [], model_slots: {} },
};

export function designPreview(): Plugin {
  return {
    name: "workbench-design-preview",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/api/v6", (req, res) => {
        const path = new URL(req.url || "/", "http://localhost").pathname.slice(1);
        if (path === "events" && req.method === "GET") {
          res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store" });
          res.write(": design preview\n\n");
          return;
        }
        const ok = req.method === "GET" && Object.hasOwn(samples, path);
        res.writeHead(ok ? 200 : 403, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify(ok ? samples[path] : { ok: false, error: "此操作需要正式工作台，设计预览仅展示示例数据。" }));
      });
    },
  };
}
