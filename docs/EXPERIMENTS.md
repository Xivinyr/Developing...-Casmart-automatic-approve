# 腾讯文档附件方案实验记录

日期：2026-11-25（Asia/Shanghai）。源码仓库：Xivinyr/Developing...-Casmart-automatic-approve；功能分支：`codex/tencent-attachments`。本轮无真实腾讯链接、导出样例或 OAuth 凭证；所有成功结果的范围均为本机合成实验。

## 实验环境及复现

Windows；Python 3.12.14（Codex 随附运行时），Node 使用随附运行时，Playwright 1.62.1，独立 Chromium 151.0.7922.34。默认 Python WindowsApps 别名不可执行，改用随附 Python 绝对路径；Playwright 使用随附 Node 包（NODE_PATH），浏览器安装至被忽略的 `.local/pw-browsers`。

```powershell
python -m unittest discover -s tests -v
$env:PYTHONPATH = (Get-Location).Path
python tests/benchmark.py
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local/pw-browsers'
node browser/smoke.cjs
node --check browser/authorized.mjs
```

实际执行时 `python` 替换为 `load_workspace_dependencies` 返回的 Python 绝对路径。浏览器首次运行因缺少可执行文件失败；普通安装被本机网络权限拒绝，经允许扩大执行权限后下载官方 Chromium，再运行 localhost smoke 通过。没有修改浏览器依赖目录。

## 本轮输出

单元测试：**9/9 通过**，最近一次 `Ran 9 tests in 0.056s / OK`。

| 验证点 | 结果与证据范围 |
| --- | --- |
| XLSX rels / drawing | 非顺序 sheetA→drawing7；相对 media 关系；oneCellAnchor/twoCellAnchor 起始坐标均通过 |
| 单元格内嵌图 | 合成 cellimages.xml + DISPIMG 名称→关系→图片通过；现代 vm/richData 仅警告 |
| 合并与同名隔离 | V2:V3 为一条记录；同名 V4 独立，共两条；跨类型横向合并不猜测 |
| 保存与去重 | 授权模拟 Fetch 返回 PDF 时保存 4 个文件，记录内重复图片 1 个；跨记录保留相同图片 |
| 图片质量 | 3 个输出 PNG 与 ZIP 内 PNG 的 SHA-256 逐个相同；只证明不重编码，未验证腾讯导出前后原图质量 |
| 发票与错误 | 文件名文字仍标缺失；登录 HTML 拒绝保存；外链未下载有明确错误；日志无签名 URL |
| 重跑 | 独立 run 目录，原文件保留；排他写入 |
| 剪贴板解析 | 中文 CF_HTML 字节偏移、rowspan/colspan、img/br、Data URL 通过；未从真实腾讯网页读取 Windows 剪贴板 |
| 配置 | 唯一表头映射、商品列、缺失表头拒绝、工作表选择通过 |
| API 请求构建 | 固定官方 V3 GET URL、环境认证头及范围限制通过；未做真实 API 请求 |

30 轮小型合成文件（3 行、2 记录），XLSX 解析+分类落盘中位耗时 **3.848 ms**。命令：`python tests/benchmark.py`。未联网获取 PDF；磁盘缓存、夹具大小影响数值，不能外推真实报账表性能。暂未测真实网络速度，其他路线不作速度排名。

命令行端到端验证：`python -m attachments xlsx .local/cli-fixture.xlsx --config config.example.json`，实际保存 3 个图片、1 个外链待获取错误、2 条记录存在缺失，退出码 2（预期）。证据位于本机已忽略的 `outputs/run-20261125-204704-77856e71/manifest.json`；该测试没有模拟 PDF 获取。

Chromium localhost smoke 实际输出：

```json
{"browser":"151.0.7922.34","cookieFetch":"PASS","download":"PASS","unauthorized401":"PASS","scope":"localhost synthetic only"}
```

通过本机 HTTP 服务验证：仅带合成授权 Cookie 的 Fetch 成功、正常链接触发 download 事件并逐字节核对、本机未授权请求返回 401。没有接入腾讯生产网页；未验证真实 UI 菜单、登录态持久化后的再次登录、CORS、缩略图/原图、Blob 有效期或页面选区复制。

## 方案比较及当前决策

| 方案 | 覆盖情况 | 可靠性与速度证据 | 复杂度与局限 |
| --- | --- | --- | --- |
| XLSX ZIP/XML（推荐默认） | drawing 和 DISPIMG 合成验证；合并与多图可映射 | 本地可复现、无登录依赖；小夹具中位 3.848 ms | 低到中；只能取导出保留资源，vm/richData、OLE 尚未支持；PDF 链接不等于内嵌文件 |
| 官方 Open API（保留候选） | 核实普通表格 V3 范围读取；只读探测入口 | 官方接口、OAuth 明确；真实可用性与速度未测 | 中到高；需应用权限与用户授权，普通 CellValue 文档未列图片/文件字段，不能保证完整附件 |
| Playwright 下载（回退第一步） | Chromium 本机 download + Cookie Fetch 通过 | 仅证明正常授权机制及落盘可行 | 中；真实腾讯 UI 待适配，当前手动导出；页面/跨域规则可能变化 |
| Ctrl+C / CF_HTML + 浏览器 Fetch（回退第二步） | HTML 合成合并、图片及链接解析；Windows读取入口完成 | 本地解析通过；线上复制载荷及图片质量未知 | 中到高；依赖复制格式、手动选区、当前登录页面、CORS 和资源有效期 |

推荐：先正常导出 XLSX，离线提取并复核缺失清单；缺失时尝试浏览器正常下载或剪贴板 Fetch。API 暂不作为默认。各方案尚无真实在线附件总数作为分母，因此**不报告线上覆盖率百分比**。

## 待用户样例与下一轮验收

- 脱敏普通在线表格链接/导出 XLSX，至少含 T/U/V/W、多图、纵向合并、同名不同订单、纯文字发票及实际 PDF 链接。
- 用户在独立 Chromium 手动登录/验证；无需提供密码或旧浏览器配置。
- 对照真实附件清单逐项核对数量、坐标、订单归属、缺失与 PDF；比较网页原文件及导出图片的字节/尺寸，必要时目视检查清晰度。
- 如选择 API，用户在平台完成应用权限及 OAuth 授权；核验真实 fileId、sheetId、范围响应与图片/附件字段。不要在聊天发送令牌。
- 获得真实结构后，再决定实现 richData、OLE、自动导出菜单或其他格式；当前线上验收待完成。

## 来源

- 本地只读来源：课题主项目 AGENTS.md；Obsidian Projects_Manager/AGENTS.md 与 System/维护约定；原飞书 `demo_feishu_download_selenium_merged_cells_backup.py`（商品识别、合并、哈希规则）。未读取 .feishu-edge-profile。
- [腾讯官方 V3 范围接口](https://docs.qq.com/open/document/app/openapi/v3/sheet/get/get_range.html)：GET 路径、只读 scope、认证头、范围限制。
- [腾讯官方普通表格资源模型](https://docs.qq.com/open/document/app/openapi/v3/sheet/model/spreadsheet.html)：区分普通表格与智能表；CellValue 未列图片或文件类型，附件能力仍待核验。
- [腾讯官方应用权限](https://docs.qq.com/open/document/app/scope.html)：应用权限、审核及权限变更后重新授权。
- [腾讯官方 OAuth 与接口介绍](https://docs.qq.com/open/document/app)：授权前提；未将智能表或收集表附件能力套用于普通表格。
- [Playwright 官方认证说明](https://playwright.dev/python/docs/auth)：独立上下文与本地认证状态，禁止提交登录状态。
- [susu5/tencent-sheet-images 技术参考](https://github.com/susu5/tencent-sheet-images/blob/main/references/xlsx_image_format.md)：仅参考腾讯导出布局及 ZIP/XML 路线；未复制第三方实现，也未将其说明视为本项目实测。

## 2026-12-09 飞书附件入口验证

开发目录：E:/Sync_Active/90_Developing...-Casmart-automatic-approve；分支 codex/feishu-attachments。Windows，Python 3.12.15（reimbursement_auto）、Node.js 24.22.3、Playwright 1.62.1；浏览器使用现有 .local/pw-browsers 的独立 Chromium。未读取旧 .feishu-edge-profile。

### 合成验证

- Python 回归：发现 138 项，111 项通过，27 项需显式启用的送审/删除/签收浏览器场景跳过。输出 Ran 138 tests in 1.662s / OK (skipped=27)。
- Node / Chromium 共 13 项不同用例通过：飞书 4 项、供应商及选区 6 项、腾讯发票直链 1 项、腾讯下载控件 1 项、自动选区 1 项。最后针对受影响文件的 11 项全部通过，输出 tests 11 / pass 11 / fail 0；其余两项在首轮通过。
- 飞书完整合成路径：HTML 选区 → 坐标核对 → 浏览器正常 Fetch → snapshot → Python 分类，保存 3 张 PNG、1 份 PDF，supplier 正确、无缺项，输出文件与来源字节逐一一致。
- PDF 预览返回登录 HTML 时不保存，清除该失败预览资源后，唯一同名 PDF 仍可由浏览器下载或本地补齐。重名和多个下载控件跳过；夹具中删除按钮点击数为 0。
- 主菜单验证知识库链接的 sheet 查询参数原样传入独立飞书脚本。无效链接退出码为 2。代码语法及 git diff --check 通过。
- 既有 Node 测试使用环境变量 PYTHON 选择解释器；首次未指定时两项因 WindowsApps 别名返回 9009，指定真实 Python 后通过。飞书落盘夹具补齐与生产相同的 --supplier-column K 后通过。

复现时先激活 reimbursement_auto，设置 PLAYWRIGHT_BROWSERS_PATH 为项目 .local/pw-browsers，PYTHON 与 TEST_PYTHON 为该环境的 python.exe，再运行：

~~~powershell
python -B -m unittest discover -s tests -v
node --test browser/feishu.test.mjs browser/selection_download.test.mjs browser/selection_metadata.test.mjs browser/auto_selection.test.mjs tests/selection_invoices.test.mjs
~~~

### 真实腾讯导出验证

本轮未执行；上述腾讯验证仅为合成回归。

### 线上授权验证

用户提供真实飞书知识库表格链接和界面截图，确认附件列仍为 T/U/V/W。独立浏览器访问后转到 accounts.doubao.com 登录页，自动审批拒绝访问该独立认证来源，未继续登录或下载。用户随后明确反馈“已经我自己测试过了，可以用，暂时不用验证了”，按要求停止线上验证。用户自行测试可用与本轮自动合成验证分开记录；未报告真实附件覆盖率或原图质量核验结果。

操作说明与官方依据见 [飞书附件说明](FEISHU_ATTACHMENTS.md)。


## 2026-12-09 22:18 飞书供应商必填回归

### 合成验证

本轮用户要求只修改代码，使下次输出带供应商，不修改已经输出的批次。开发目录、Python 3.12.15、Node.js 24.22.3 和 Playwright 1.62.1 沿用上述环境。

飞书的手动选区现在要求含供应商的完整范围（默认 K 到 W）。只复制 T 到 W 时在资源获取与分类前返回 supplier_range_required，提示重新选区；原表对应供应商为空时继续按现有 supplier_missing 检查。正常选区复用腾讯的行号、显式合并格与 supplier 保存逻辑，终端新增供应商已写入条数。腾讯四列下载保持兼容。修复前的四列选区未携带供应商，属于缺陷触发条件。

- Python：111 项通过，27 项需显式启用的业务浏览器用例跳过；实际输出 Ran 138 tests in 1.206s / OK (skipped=27)。
- Node / Chromium：11 项通过，0 失败；命令为 node --test browser/selection_metadata.test.mjs browser/feishu.test.mjs。新增飞书供应商必填/腾讯四列兼容回归；飞书合成选区经浏览器获取附件并分类后，已实际调用 build_supplier_plan，成功生成含 1 件商品、4 个文件的签收计划。供应商合并格和新 manifest 的既有用例通过。
- node --check browser/attachment_task.mjs 与 git diff --check 通过。没有操作签收网页。

### 真实本地批次诊断

只读核对本机用户提到的批次：共 9 条商品，0 条含 supplier；相应选区快照仅有 20/21/22/23 列（T/U/V/W），没有 K 列。这是本轮诊断证据，不是修复后的真实下载验收。按用户要求，现有清单及附件保持原样。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未执行真实飞书复制下载或采购签收。下次需结束旧飞书下载任务，重新启动 E 盘入口并复制 K 到 W。


## 2026-12-09 22:27 采购签收启动异常修复

分支 codex/fix-receipt-button-startup，继续使用 E 盘开发副本。用户截图显示登录并进入列表后，终端报告“正在查找可用的签收按钮”，随后因 AttributeError 停止；网页仍显示签收链接。

### 合成验证

- 先新增两个默认运行的页面等待测试，修复前均复现相同异常：songshen 模块没有 APPROVAL_EMPTY_RECHECK_SECONDS，位置 order_receipt.py 的空列表等待路径。列表暂时无按钮时立即失败，未进入等待签收按钮出现的过程。
- 签收改用自身的 RECEIPT_LIST_STABLE_SECONDS=1.0 和 RECEIPT_EMPTY_RECHECK_SECONDS=3.0，避免依赖送审模块已移除的参数。保留送审首个无按钮页停止的规则；songshen.py 未修改。
- 常规回归：发现 142 项，114 项通过、28 项需显式启用的浏览器场景跳过。输出 Ran 142 tests in 1.471s / OK (skipped=28)。
- 断网 Edge 签收回归：12 项全部通过，输出 Ran 12 tests in 91.224s / OK。包括截图式订单抬头、三行商品及纵向合并的金额/归属/供应商/操作列，实际点击“签收”链接后进入表单；该截图式场景在上传前取消，事件只有打开。
- 原有按钮延迟出现、后一页才有签收入口、合并表格、同供应商全部材料汇总、单区及分类上传、供应商变化、上传失败、取消和不明确回执不重试均通过。
- 新增异常定位测试确认提示包含源文件、行号和安全属性名，不包含原始异常的私有消息。git diff --check 通过。

环境：Windows，reimbursement_auto 的 Python 3.12.15，Edge / msedgedriver 158.0.4370.61。合成页面使用 data:，浏览器显式断网，不使用线上订单及登录状态。

命令：
~~~powershell
python -B -m unittest discover -s tests -q
$env:CASMART_RECEIPT_BROWSER_TEST = '1'
$env:CASMART_TEST_EDGEDRIVER = '本机匹配 Edge 的 msedgedriver.exe 路径'
python -B -m unittest discover -s tests -p test_order_receipt_browser.py -v
~~~

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未操作真实采购单据。用户截图作为缺陷线索；修复后的真实签收仍待本人重新启动 E 盘任务验证。已有输出清单及附件未改写，上传和最终签收继续保留原有人工确认。


## 2026-12-09 22:37 签收初始化范围误判修复

分支 codex/fix-receipt-scope-loading。用户反馈上一轮启动异常修复后，继续在查找签收入口时报告“筛选或分页范围发生变化”。

### 合成验证

- 已定位范围在 read_page_once 第一次读取时即被锁定，早于筛选控件、默认值和列表 iframe 完成初始化；同时范围包含所有可见 iframe，辅助区域出现也会误判。
- 新增 3 项定向 Edge 测试（其中 1 项含两个子场景），在修复前复现 4 个相同报错：初始筛选控件异步生成、默认值回填、签收 iframe 延迟出现、根页面上新增无关辅助 iframe。
- 修复后，ReceiptPage 将本次范围和页面内容一起等待稳定，再建立初始基线；初始化范围变动会重启稳定计时。范围只核对签收列表及其祖先页面。基线锁定后，筛选变化仍会在点击前停止，原入口位置/内容复核保留。
- 定向验证 7 项通过，含 3 项页面等待常规测试和 4 项浏览器用例。新增默认运行的用例验证范围变化会重新计时并锁定最终范围。
- 常规回归：发现 147 项，115 项通过、32 项需显式启用的浏览器用例跳过。实际输出 Ran 147 tests in 1.308s / OK (skipped=32)。
- 完整断网 Edge 签收回归：16 项全部通过，Ran 16 tests in 98.187s / OK。包括新初始化场景、真正改变筛选后零点击、截图式合并行签收入口、分页、材料汇总、上传反馈、供应商变化、取消和不明确回执不重试。
- git diff --check 通过；order_list.py、songshen.py 和已有批次文件未修改。

环境：Windows，Python 3.12.15（reimbursement_auto），Edge / msedgedriver 158.0.4370.61。浏览器使用 data: 和 srcdoc 合成页面并显式断网。生产代码的 Casmart 同源及窗口检查保留；测试子类仅为本地夹具允许 null origin。

复现命令：
~~~powershell
python -B -m unittest discover -s tests -q
$env:CASMART_RECEIPT_BROWSER_TEST = '1'
$env:CASMART_TEST_EDGEDRIVER = '本机匹配 Edge 的 msedgedriver.exe 路径'
python -B -m unittest discover -s tests -p test_order_receipt_browser.py -v
~~~

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未操作真实网页、上传材料或签收，用户截图作为缺陷线索。真实环境需本人结束旧任务后从 E 盘主菜单重新运行采购单据签收；继续使用已有分类批次即可。


## 2026-12-09 23:17 真实签收上传布局适配

分支 codex/receipt-real-upload-layout。用户提供保存的签收网页及资源，反馈输入“上传”后报告多个上传区分类不明确。

### 保存网页结构核对与真实材料本地预检

已直接核对所提供 HTML 及页面使用的上传/反馈脚本。实际是共用验货图片区，另有视频输入和隐藏签名输入；最终签收按钮位于表单外。旧通用识别把多个不同用途的输入当作材料分类区，从而误停。

新增适配明确识别 detailForm / uploadImg / img_ul / btnSave 的关系，只选择材料图片输入。页面限制为最多 30 张、单张 10 MiB、PNG/JPG。用户保存网页的 DOM 去除脚本、内联事件和外链后，在显式断网 Edge 中回放。读取该 DOM 的供应商后，使用用户当前批次构建计划，12 张实际图片经原有哈希/大小/类型检查及真实控件预检通过。此项未实际上传任何真实文件，原 HTML、资源和材料未改写或加入 Git。

### 合成验证

- 常规回归：发现 154 项，117 项通过，37 项需显式启用的浏览器用例跳过。Ran 154 tests in 1.266s / OK (skipped=37)。
- 新上传布局 5 项断网 Edge 验证通过，Ran 5 tests in 17.753s / OK：其中 1 项为上述实际保存 DOM 与真实批次只读预检；其余覆盖 12 张合成图片逐张上传/成功、上传失败不重试、额外图库图片停止、审批流选择出现后不重复点击最终按钮。
- 既有完整签收浏览器回归 16 项通过，Ran 16 tests in 116.327s / OK。
- 类型/数量/大小预检已移动到询问“上传”之前，新增回归确认控件不兼容时不会请求上传确认或发送文件。
- 原网页 done 回调生成 img_inDB / img_li_img，无原文件名。程序逐张关联本地文件与新成功图库元素/图片地址，不把缩略图计数伪装成服务端字节校验。
- 隐藏文件输入无法使用 Selenium clear；已改用浏览器允许的空 value 清除本程序上一张已确认的本地选择，图库内容不变。多张连续上传回归通过。
- layui 的带成功图标“操作成功”反馈已适配；保留原显式成功与不明确结果不重试规则。git diff --check 通过。

环境：Windows，Python 3.12.15、Selenium 4.54.0、Edge / msedgedriver 158.0.4370.61。默认测试：python -B -m unittest discover -s tests -q。显式设置 CASMART_RECEIPT_BROWSER_TEST=1、CASMART_TEST_EDGEDRIVER 和可选保存页面/材料路径，分别运行 test_casmart_uploads.py 与 test_order_receipt_browser.py。私有路径通过环境变量传入，原页面不作为 Git 夹具。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未连接真实上传或签收接口。最终线上结果需本人重新运行 E 盘采购签收任务核验。页面可能返回审批流选择，已保留人工接续，不自动代选或重复提交。


## 2026-12-09 23:33 单次签收确认与审批流接续

分支 codex/receipt-single-confirm-workflow。用户截图显示 12 张图片均已上传，输入“签收”后出现唯一已选的“审批流类型选择”弹窗；另明确要求预检后先上传，只在最终签收时保留一次终端确认。

### 单次终端确认验证

流程改为供应商匹配及预检 → 自动上传 → 上传成功后终端确认一次“签收” → 网页签收及必要的审批流接续。常规用例断言确认只调用一次、调用时上传已完成；回车取消只阻止最终签收，已上传材料仍可能暂存。上传失败和预检失败时不会请求最终确认。主菜单、CLI 和操作说明已同步。

### 审批流自动接续验证

按保存网页模板及原生回调识别 workflowForm / flowId 与弹窗“确定”。只有唯一、已选、无额外附件或合同等字段的流程会自动确认，且必须在本次用户已输入“签收”的请求之后。签收、审批流确定各只点一次；多流程、未选择或额外材料保留当前页面人工接续。等待带成功图标的“保存成功”或明确签收反馈后，报告“签收及审批流已提交”，不将请求提交等同后续审批完成。

### 合成回归结果

- 常规回归发现 157 项，117 项通过、40 项需显式启用的浏览器用例跳过；最终 Ran 157 tests in 1.668s / OK (skipped=40)。
- 新图片/审批流断网 Edge 套件 8 项全部通过，Ran 8 tests in 37.715s / OK，含保存网页与实际批次的只读预检。覆盖 12 张逐张上传后唯一已选流程自动确定、多流程/未选/额外材料不自动提交、确认失败图标、确认回执丢失不重试。
- 原签收套件的 13 个用例本轮首轮通过。3 个取消用例（其中一个包含两个子场景）仍按旧流程期望“只打开未上传”，已更新为用户要求的“已上传但未签收”，定向重跑 Ran 3 tests in 20.808s / OK；其余生产代码未再修改。原 16 个用例本轮均已验证通过。
- 先前 30 项定向测试包含常规签收及新套件，29 通过、1 项保存网页因未传路径跳过；最终保存网页与材料路径显式传入后的完整 8 项已全部通过。
- git diff --check 通过。浏览器显式断网，生产代码只点击原生按钮，不直接请求审批流接口。

环境沿用 Python 3.12.15、Edge / msedgedriver 158.0.4370.61。常规命令 python -B -m unittest discover -s tests -q；显式设置 CASMART_RECEIPT_BROWSER_TEST=1、CASMART_TEST_EDGEDRIVER 与可选保存页面/材料环境变量，执行 test_casmart_uploads.py、test_order_receipt_browser.py。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

用户提供的真实截图与日志证明上一版已完成 12 张材料上传并打开审批流弹窗。本轮工具未点击当前真实弹窗或重传附件；已告知当前这单可以直接点现有弹窗“确定”接续。新增单次终端确认和自动审批流确定仍待下一次真实运行验收。


## 2026-12-09 连续自动签收与空页翻页

### 自动处理与材料匹配验证

用户已明确授权取消终端确认，按本批次信息核对后自动上传、签收并继续查找。签收任务逐单匹配供应商、完整商品名及同名记录数，只汇总当前单据所需的文件；匹配不到的整单跳过。成功后重新读取列表，已处理入口和已用材料不再复用。最终提交回执不明时停止，不返回列表重试。附件分类模块仍不提交业务。

### 翻页与列表变化验证

签收支持原生分页，当前页无入口时再检查下一页；连续两页无入口或已到末页则结束。断网浏览器首轮发现相邻空页都没有行元素时原翻页检查不能完成，已补充稳定新页码作为空页翻页凭据；非空页仍核对新内容或重绘后的行。每单成功后从本次保存的列表地址重新定位按钮，避免页数缩减后复用旧行号。

### 合成回归

常规回归发现 175 项，130 项通过、45 项需显式启用的浏览器用例跳过，最终 Ran 175 tests in 1.346s / OK (skipped=45)。新增常规用例覆盖：同供应商不同单据仅取当前商品、混入无关商品整单跳过、同名记录数量歧义、已用记录不复用、回执不明不导航不重试、入口去重、两页无入口停止。

新增断网 Edge 的 5 个批量场景已验证：无关单据跳过后跨页处理两张同供应商单据并适应列表缩页；后续同名单据不复用材料；混有无关商品不部分上传；上传后商品变化不得点击签收；连续两页无入口时不进入第三页。首轮测试的 data: 地址无法模拟真实导航，已修正仅测试夹具的完整页面标记；另一次失败仅为测试期望文件名未规范化 Windows 反斜杠路径，修正后该场景定向通过，生产代码未因此修改。

环境沿用 Python 3.12.15、Edge / msedgedriver 158.0.4370.61。命令 python -B -m unittest discover -s tests -q；显式启用 CASMART_RECEIPT_BROWSER_TEST 后执行 test_receipt_batch_browser、test_casmart_uploads、test_order_receipt_browser。所有业务浏览器测试显式断网，不调用真实上传/签收接口。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

用户新截图证明上一版已完成单商品的 4 张图片上传、签收及唯一审批流确认，并看到网页成功提示。本轮工具没有执行线上签收或修改现有批次；新连续自动处理逻辑尚待本人下次运行验收。已保存的真实 HTML 和当前实际批次仅用于断网 DOM 读取与上传控件/材料预检，不等同线上验证。


分栏表单适配回归中，原有 24 项图片/审批流/单页浏览器套件先有 23 项通过，单页/分栏组合用例的分栏子场景被错误跳过：供应商仅在合并表格列中展示，整页标签回退把商品列标题当作供应商。现已改为按明确供应商列表头展开纵向合并、读取各商品行的供应商，并与原生商家字段优先规则合用；不以清单中供应商的全文子串作为自动签收证据。商品列跨行或跨列含义不明确时不自动匹配。最终定向回归覆盖单页/分栏表单、缺少商品明细、多供应商/已有材料、原生跨单连续处理及保存页面。

最终定向 5 项全部通过，Ran 5 tests in 76.806s / OK；此前批量 5 项中的 Windows 路径断言修正后，单项重跑 Ran 1 test in 42.340s / OK。累计验证 29 个不同的断网浏览器用例（8 项原生上传/审批流、16 项原单页适配、5 项批量调度）；具体失败与修正范围见上文。git diff --check 与暂存区检查通过。


## 2026-12-10 当前页优先与签收分页范围修复

### 当前页优先验证

用户报告启动签收后直接翻页，随后报“筛选或分页范围发生变化”，第一页仍有多个待签收条目。源码显示上一版执行任务先 scan 全部分页，再打开第一条记录；因此后页异常会阻止第一页处理。现改为 next_entry 逐页查找，发现当前页首个未检查入口即返回处理，本页所有入口均已检查后才访问后页。成功后仍重新读取列表，不复用已检查入口或已用材料。只读 check-list 保持分页预览。

新增常规用例断言：本页有新入口时不得调用下一页；本页检查完后才能翻页；前两页都有已检查入口时仍能找后页的新入口；连续两页无入口结束；同页无法区分的重复入口停止。浏览器事件顺序断言首次打开单据发生在下一页读取之前，并覆盖先检查第一页两条无关单据、再跨页签收本批次商品。

### 分页范围验证

旧通用范围脚本读取了 Layui 的 layui-laypage-skip 跳页输入框。按该原生结构构建的断网页面上，把页码输入从 1 改为 2 会改变旧范围签名，复现正常翻页被认成筛选变化。签收现使用独立范围脚本，仅排除跳页输入区域；真实筛选、排序、每页条数及列表区域仍受核对。自动送审、删除及旧脚本未改。

浏览器检查：跳页框变化后旧范围签名确实变化、新签收范围保持一致且可以打开原条目；翻页自动回填跳页框时继续成功；供应商筛选或每页条数变更时均在打开单据前停止。原空页稳定等待及连续两页无入口规则保留。

### 合成验证结果

常规回归 Ran 183 tests in 1.371s / OK (skipped=48)，135 项通过、48 项按环境开关跳过。断网 Edge 定向场景包含批量签收套件 8 项及原有真实筛选变化、后页首个入口 2 项；最终 Ran 10 tests in 155.862s / OK。使用 Python 3.12.15、Edge / msedgedriver 158.0.4370.61；运行 python -B -m unittest discover -s tests -q，浏览器开启 CASMART_RECEIPT_BROWSER_TEST=1、CASMART_TEST_EDGEDRIVER 后执行 test_receipt_batch_browser 及指定单页回归。浏览器显式断网，没有真实业务请求。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未读取或提交真实列表页面；问题依据用户日志截图和描述、现有源码及 Layui 结构的断网复现。新修复待下次本人真实运行验收。现有附件、manifest、登录凭证与旧飞书 profile 未改动或读取。


## 2026-12-10 返回列表重载与整页拦截移除

### 返回列表后继续处理验证

用户日志已显示一单四张图片上传、签收及审批流提交成功，但程序在主动返回列表后报筛选或分页范围变化。返回函数沿用签收前 scope，read_page_once 又要求新旧整页状态相等，网页重建控件 ID 或回填默认值即被拦截。该约束不适合连续签收；现取消签收任务的整页状态相等拦截，快照仅用于等待当前页面稳定。主动返回清空旧快照及上一单图片回执，再读取新列表。

上一版批量浏览器夹具覆盖了 return_to_list，未直接检验生产返回逻辑。本轮改为执行生产 ReceiptBrowser.return_to_list，仅将 Selenium driver.get 导航替换为本机页面载入；新用例模拟每次返回重建筛选控件 ID、随后 300 ms 回填不同默认值，连续处理两张单据并检查各上传一次、流程确认一次及材料总数。

### 单据及材料核对验证

列表筛选或每页条数变化时，不单凭整页快照停止；点击前重读并核对目标行。真实目标行替换为另一单，仍由行指纹核对在点击前停止；供应商或商品在上传后变化，仍不得签收。供应商、完整商品明细、文件哈希、逐张上传回执、来源/登录/窗口及结果不明不重试规则保留。自动送审、删除、附件模块与旧飞书脚本未改。

### 合成验证结果

常规回归 Ran 186 tests in 1.356s / OK (skipped=50)，136 项通过、50 项浏览器开关用例跳过。浏览器本轮定向执行 10 个批量场景及原单页筛选刷新、上传后供应商变化 2 项，全部通过：Ran 12 tests in 160.201s / OK。环境为 Python 3.12.15、Edge / msedgedriver 158.0.4370.61。浏览器显式断网；命令 python -B -m unittest discover -s tests -q，以及设置 CASMART_RECEIPT_BROWSER_TEST=1、CASMART_TEST_EDGEDRIVER 后运行 test_receipt_batch_browser 和指定单页用例。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

用户截图证实上一版的一单上传和签收/审批流已成功受理，返回列表时才停止；不能据此认为整批完成。本轮未访问或提交真实网页，未改写实际附件或 manifest；新增重载继续逻辑待本人重启 E 盘任务复验。

## 2026-12-11 终端交互迁入主窗口

### 合成验证

主窗口统一显示实时日志；附件 c/p/q 改为下载、补票和结束按钮；补票可用本次下载或文件夹选择框；删除预览、刷新、数量确认和取消均在 GUI 完成。签收批次也由主窗口选择。任务进程和附件 Python 子进程隐藏控制台，双击“启动报账系统.vbs”优先使用已登记的报账环境。

Python 3.12.15 / Node.js v24.22.3，Windows 本机：`PYTHONUTF8=1` 后运行 `python -B -m unittest discover -s tests -q`，201 项中 151 通过、50 项既有业务浏览器用例按开关跳过。包含真实 Python/Node 管道的 UTF-8 交互、实际删除预览入口、旧请求回复丢弃、EOF 取消、Tk 按钮禁重复、发票路径/取消、签收参数经真实解析器预检、启动失败恢复及中止进程树。首次旧诊断子进程测试受默认 GBK/UTF-8 不一致影响，统一测试环境后通过；桌面任务本身显式设置 UTF-8。

`node --test browser/*.test.mjs tests/*.test.mjs` 涵盖 17 个不同用例，其中 3 个新增交互用例；所有用例最终通过。首次 3 个 Python 分类关联用例使用到 Windows 的 python 别名而返回 9009；设置 `TEST_PYTHON` 和 `CASMART_TEST_PYTHON` 为专用环境后，定向重跑飞书/选区 11 项全部通过。其余 6 项在首次已通过，未重复运行。浏览器夹具拦截合成域名，不使用真实登录状态。

computer-use 实际窗口检查通过：VBS 无 CMD 启动；在隔离合成任务中点击下载、补票、使用本次 PDF、刷新删除预览及取消，日志正确保留、任务结束后菜单恢复。没有点击真实单据。`git diff --check` 通过。源码未修改 songshen.py、签收业务规则或旧飞书独立脚本；附件模块仍不提交报账业务。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未执行真实认证、下载、上传、送审、签收或删除；GUI 接入后的实际站点操作仍待本人使用验收。未读取旧 .feishu-edge-profile，未修改真实材料、凭证或已有分类批次。

## 2026-12-11 记住常用表格入口

### 合成验证

用户希望批量下载不再每次寻找表格链接。GUI 现在分别保存飞书/腾讯入口和默认批次名：首次设置后直接打开，不再弹链接框；旁边“入口设置”可预填修改，工作表及选区继续在浏览器手动切换。设置以 UTF-8 原子替换写入 `.local/sheet-entries.json`，已核对 Git 忽略；不读取浏览器历史或旧 profile。

Windows / Python 3.12.15 / Node.js v24.22.3，`PYTHONUTF8=1` 下运行 `python -B -m unittest discover -s tests -q`：Ran 204 tests in 3.626s / OK (skipped=50)，154 项通过、50 项既有业务浏览器测试按开关跳过。模拟重启验证完整链接及工作表参数恢复后不再弹框；修改飞书入口不影响腾讯；取消不改已存值；损坏设置和无效域名重新要求设置，不启动错误入口。本轮未改动浏览器分类/下载代码，17 项 Node/浏览器用例仅为上一轮历史结果，本轮未重复执行。

### 真实腾讯导出验证

本轮未执行。

### 线上授权验证

本轮未执行真实登录、下载或报账操作。没有运行中的附件任务可供沿用入口；首次使用新设置仍需填一次链接，之后跨重启保留。实际站点使用待本人验收。

## 2026-12-11 自定义读取列、整表复制与商品名称

### 合成验证

GUI 新增“读取列设置”，商品名称默认 A、供应商 K、四类附件 T/U/V/W，支持任意不同列、首条数据行和可选结束行。在线与本地 XLSX 共用本机 .local/attachment-columns.json；各任务生成独立配置快照，补票沿用启动时设置。GUI 在线任务采用 A1 起点的整表复制，表头和其他列在取图前排除。指定商品列时清单 product 和目录名保留该列原值，另存 product_column 来源；空商品名在分类落盘前报错，不退回发票名。独立 CLI 的旧四列/供应商选区仍兼容，旧批次不改写。

Windows / Python 3.12.15 / Node.js v24.22.3。`PYTHONUTF8=1`，专用 Python 执行 `-B -m unittest discover -s tests -q`：Ran 212 tests in 6.004s / OK (skipped=50)，162 项通过，50 项既有业务浏览器用例按开关跳过。新增验证包括列号/重叠/行范围检查、GUI 设置保存与取消、本地 XLSX 传入列设置、配置快照冻结、真实 clipboard 入口的 A1/自定义发票列标记，以及商品末尾数字保留、不同发票名不参与签收匹配、商品名缺失时零输出。

Node/浏览器共 19 个不同用例最终通过。先执行 whole_sheet、selection_metadata、task_input 共 12 项；再执行 feishu、auto_selection、selection_download、selection_invoices 共 7 项。调整整表配置不采用旧 requestedStart 后，whole_sheet 与 selection_metadata 的 9 项定向复验全部通过，不重复计数。测试使用 CASMART_TEST_PYTHON / TEST_PYTHON 指向专用环境，浏览器只访问被拦截的合成域名。

新的 whole_sheet 端到端用例执行生产 Python HTML 解析/snapshot → JS 选区预检 → 真实 Chromium/Edge Fetch 取图 → Python 分类 → PDF 补齐 → 生产签收材料匹配。配置采用非连续 B/E/C/D/G/I，整表含改名表头、额外列/图片、商品纵向合并及跨商品的供应商合并。只发起 9 个配置图片请求，表头和无关资源零请求；下载/补票/再次补票均保留商品原名 T12 100 与另一个商品 304，行分组为 [2,3] 和 [4]。对应 PDF 使用完全不同文件名；真实 match_batch_plan 按原商品名成功，以发票名匹配失败。此验证只构造材料计划，没有线上上传或签收。

缺商品名、缺供应商、漏列和数据行横向合并均在浏览器取图前停止；结束行能排除表尾并裁剪供应商合并。GUI 生产窗口的六类列输入、数据行和结束行、商品名提示已由 computer-use 实际检查。git diff --check 通过。未改动送审、签收点击规则或旧飞书脚本。

### 真实腾讯导出验证

本轮未执行。HTML/XLSX 及浏览器验证均为合成输入，不代表真实腾讯新导出成功。

### 线上授权验证

本轮未执行真实认证、文档下载、上传、送审或签收。新版已打开读取列设置，后续实际模板和网页剪贴板仍待本人使用验收；浏览器需提供 HTML 表格剪贴板。未读取旧 .feishu-edge-profile，未改写既有报账批次、凭证或实际附件。

## 2026-12-13 整表与签收处理优化

### 本地合成验证

以 `1223475` 为基线，在同一台机器、同一 Python 3.12 环境对每个场景各运行 5 次，计时取中位数。

| 合成输入及测量范围 | 基线 | 优化后 |
| --- | ---: | ---: |
| 500 行 × 48 列，另加表头，默认六列配置，整表解析后 `json.dumps(snapshot(...))` 的 ASCII 长度 | 1,385,107 字节 | 173,221 字节 |
| 同上，解析和序列化合计 | 190.7 毫秒 | 174.4 毫秒 |
| 1000 个商品名、500 个两行合并的空供应商格，分类到临时目录，含清单写入 | 315.0 毫秒 | 33.3 毫秒 |

第一组数据格均为 `example`，无图片。第二组保留全部 1000 条缺件记录，没有附件文件写入。结果用于比较本地数据处理，不预测网络下载和业务网页用时。整表仍按原始面积限制输入，保留定位用的空表头坐标，忽略非目标列、范围外文字和无关资源。内嵌附件字节只编码一次。旧批次不改写。

另用固定随机种子 144 生成 120 组不同纵向合并、首尾行及记录列的合成数据，逐组比较基线与新分类器的完整报告，120 组均相同。

默认 Python 没有 Selenium 时曾在签收材料模块导入阶段失败。将名称规范化移到标准库模块后，Node 联测使用默认 Python 即可完成。单独用 `python -S` 运行只读预检，并通过实际 Tk 按钮和子进程分别检查完整与损坏的合成批次。运行测试可用以下命令。

~~~powershell
conda activate reimbursement_auto
python -m unittest discover -s tests
node --test --test-concurrency=2 browser/*.test.mjs tests/*.test.mjs
~~~

### 真实腾讯导出验证

本轮未使用真实腾讯导出文件。合成 XLSX、HTML 及页面拦截测试只覆盖本地样例。

### 线上授权验证

本轮未执行真实登录、下载、上传、送审、删除或签收。网页实际字段、授权和上传限制仍需现场验收。
