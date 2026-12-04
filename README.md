# Model Desk Workbench

在 Windows 桌面管理多个工作目录、查看模型用量、派发任务和核对产物。当前界面使用 PySide6、React 和本机服务。项目记录保存在各工作目录的 SQLite 数据库中。

## 启动

已部署的工作台双击根目录的 `启动工作台.cmd`。首次从源码安装需要 Windows、Python 3.12、Node.js 22 与 Git。在仓库根目录运行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .runtime/venv
.runtime/venv/Scripts/python.exe -m pip install -r .runtime/requirements.lock
npm.cmd --prefix 应用/前端v6 ci
npm.cmd --prefix 应用/前端v6 run build
.\启动工作台.cmd
```

## 用量地图

在「模型与用量 → 全部项目用量地图」选择月份、数据来源和指标。每行对应一个已登记目录，每列对应 UTC+8 的一天。点项目名查看整月明细，点日期查看当天调用。明细包含时间、宿主、型号、结果和实测 Token。查看其他项目时，当前任务和终端仍绑定原工作目录。

工作台调用和已导入的原生日志各自汇总。原生日志可在项目明细中同步。OpenCode 会话累计与额度在「当前项目采集与额度」查看。带星号的合计表示部分调用有计量，未知值显示为问号或“未知”。

窄窗口默认显示七天，可翻周或切回整月。项目详情按 Esc 或点「全部项目」返回原表。左侧「快速查找」（Ctrl+K）可按项目名称、目录或操作定位；用方向键选择，Enter 打开。

## 任务和资料

工作区首页可挂载来源、查看历史迁移收据、更新项目文档。进入「任务执行」可查看每轮派发的上下文和目录规则、比对产物、退回重做并验收。反馈草稿在当前窗口内按项目保留。

## 验证

```powershell
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_v6_backend.py
npm.cmd --prefix 应用/前端v6 test
```

接口说明见 [V6 契约](应用/协作核心/v6_contract.md)。历史版本保留在 Git 提交记录中。模型执行端需按各宿主自己的安装、登录和额度情况配置。
