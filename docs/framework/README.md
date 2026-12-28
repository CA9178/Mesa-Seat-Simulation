# 第二阶段任务一 · 官方框架验证报告

2026-12-29 ｜ Windows AMD64，Python 3.15.3 ｜ 任务一实测通过，等待确认

依据为 [AGENTS.md](../../AGENTS.md)、[V1.2 设计报告](../需求分析与系统架构设计报告.md) 和 [第一阶段验收报告](../第一阶段正式验收报告.md)。仅使用项目虚拟环境内的官方发行版。没有改写参考仓库、任务书或实现自习室模型。

## 1. 依赖变更

[Mesa](https://github.com/projectmesa/mesa) 3.5.5 与 [Streamlit](https://github.com/streamlit/streamlit) 1.69.0 均保持原版本，许可证均为 Apache License 2.0。Mesa 3.5.5 安装包 METADATA 的 examples 组声明 altair、matplotlib、networkx、pytest、scipy、solara ≥ 1.65.2 和 starlette。按该组安装缺失的 NetworkX 3.7、Solara 1.69.2、pytest 9.2.0 及其依赖。

安装前固定原有版本并做 dry-run。对比[安装前](before.txt)与[安装后](after.txt)，原 45 个发行包版本全部保留，新增 50 个，共 95 个。pip check 无依赖冲突。见[安装输出](install.log)和[核验记录](verification.log)。核验记录中套接字返回 10013 表示沙箱拒绝连接，页面验证另在沙箱外通过本机回环地址进行。

## 2. 实际运行证据

| 检查 | 观察与结论 | 证据 |
|---|---|---|
| 官方 Schelling 界面 | 无头 Chrome 打开官方 app.py，读取参数区与 Happy agents。点击 STEP 后时间 0.0 → 1.0，Happy agents 226 → 270 | [初始截图](schelling.png) · [单步截图](step.png) · [初始文字](schelling.txt) · [单步文字](step.txt) · [服务日志](schelling.log) |
| 官方 Schelling 模型 | 固定 rng=42，采集初始状态及 5 步。各步人口均为 322，happy 由 241 变为 317 | [输入](input.json) · [逐步输出](output.csv) · [验证脚本](check_example.py) |
| Streamlit Hello | Chrome 页面显示 Welcome to Streamlit!、侧栏导航和学习链接。验证范围为基础首页 | [截图](hello.png) · [页面文字](hello.txt) · [服务日志](hello.log) |
| pytest | 采集范围、人口守恒和指标范围检查通过，同一输入两次运行的完整数据表相等。2 passed | [测试日志](pytest.log) |

浏览器示例直接打开官方页面，未手动重置种子。两张 Schelling 截图取自同一会话。固定种子测试另行构造官方 SchellingScenario，输入来自本示例，不作为自习室参数。两条运行路径的数值不要求相同。Solara 在本地 HTTP 下提示 Cookie 回退为 SameSite=Lax，未影响单步交互。验证后已停止两个服务。

## 3. 复核方法

在项目根目录使用 PowerShell。以下安装命令记录当时的流程，已安装的环境可直接运行验证。若要固定此次新增依赖的版本，可在其他同平台兼容环境中改用 after.txt 作为约束。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -c docs/framework/before.txt "mesa[examples]==3.5.5" --dry-run
& $py -m pip install -c docs/framework/before.txt "mesa[examples]==3.5.5"
& $py -m pip check
& $py -B docs/framework/check_example.py
& $py -B -m pytest -p no:cacheprovider -v docs/framework/check_example.py
```

重新执行模型脚本会更新 output.csv。以下服务逐个启动，在浏览器中访问对应端口，完成检查后按 Ctrl+C 退出。

```powershell
$env:SOLARA_TELEMETRY_ENABLED = 'false'
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = 'false'
$env:MPLBACKEND = 'Agg'
& $py -B -u -m solara run .venv/Lib/site-packages/mesa/examples/basic/schelling/app.py --host 127.0.0.1 --port 18765 --no-open --production
& $py -B -u -m streamlit hello --server.headless=true --server.address=127.0.0.1 --server.port=18501
```

打开 http://127.0.0.1:18765 后点击 STEP 核对时间推进。打开 http://127.0.0.1:18501 核对 Hello 首页。本轮两个测试仅验证框架，未计为 P0 独立业务测试。
