# 腾讯文档附件模块使用说明

2026-11-25：可运行 MVP。原 `songshen.py` 保留，模块不导入或调用送审代码。旧飞书两个脚本原地保留，未复制私有仓库或浏览器配置。业务规则依据原合并单元格版本的 T/U/V/W、商品识别、合并与哈希去重逻辑独立实现。

## 从主程序运行

在项目目录运行 `python main.py`，选“腾讯网页选区分类”，填写网页链接和可选批次名。在独立浏览器打开当月工作表后，回到任务窗口输入 `a`。程序默认从 K2 选到 W 列末行，同时读取 K 列供应商和 T 到 W 列附件。图片下载、分类时，供应商直接写入该商品记录的 `supplier` 字段。中途的空行保留，末尾空白去掉。

自动选区需要网页提供可定位和核对的单元格地址框。已知末行时，可输入 `a 35`。也可手动复制本批 K 到 W 列的数据行，再输入 `c`。手动选区从配置起始行开始计算。范围缺列、商品缺供应商或网页控件无法核对时，任务会提示重新选择。

选区中的供应商文字随商品保存，附件仅从配置的附件列下载，其他列用于核对坐标。供应商纵向合并时，归属按同一份选区的行号和合并格继承。使用批次名时，分类目录写到 `outputs/批次-批次名/` 下，每次运行另建目录。可从主窗口打开输出目录，结束后输入 `q`。

已有 XLSX 时，可从主菜单单独选择“本地 XLSX 附件分类”。该入口按工作簿和配置处理。

## 下载并补齐发票

在“腾讯网页选区分类”任务通过 `a` 或 `c` 成功读到选区后，终端会提示“已触发自动检查”。程序按 V 列的完整文件名尝试匹配当前网页上的直接链接或可确认的附件下载控件。即使找不到入口或下载失败，也会显示检查结果。直链在后台读取，网页可能没有可见动作。若网页只绘制了图标、未提供可核对的信息，或同名无法区分，清单仍会列为缺项。

如果表格只保留文件名，可沿用旧飞书脚本的流程：

1. 选中 K 到 W 列的数据行（不含表头），按 Ctrl+C 后输入 `c`。
2. 在表格的附件浮窗或预览页下载清单中仍缺的 PDF。下载结束后输入 `p` 并回车归类。如果原件已存进本地文件夹，输入 `p` 后粘贴文件夹路径即可。

程序按 V 列完整文件名匹配本地 PDF。重名、文件名变化或无效内容会留作缺项。每次补齐生成新的分类目录，可用结果目录里的清单复核。命令行也可在 XLSX、HTML 或 snapshot 提取时加 `--invoice-dir "PDF 文件夹路径"`。

## 命令行入口

需要 Python 3.10+，离线附件入口只使用 Python 标准库。

```powershell
python -m attachments xlsx "data/报账表.xlsx" --config config.example.json
python -m unittest discover -s tests -v
```

从腾讯文档普通在线表格通过正常菜单导出 XLSX，放入已忽略的 `data/`。输出位于 `outputs/run-日期-随机标识/`，分为工作表、记录起始行、商品、附件类型；`manifest.json` 保存哈希、字节数、分类、缺失项，`errors.jsonl` 保存脱敏错误。退出码 0 表示无缺失、错误或格式警告；2 表示需复核或输入失败。必须人工检查清单与图片。

T=订单截图、U=支付记录、V=发票、W=开箱实物图。V 的纯文件名只识别商品，不算已取得发票。PDF 只有实际取得 `%PDF-` 开头的字节才保存；当前是文件签名检查，不是完整 PDF 有效性校验。

配置支持 `sheet`、`header_row`、`start_row`、`end_row`、`product_column`、`record_column`、`supplier_column`、`columns`、`headers`、`required`。`headers` 非空时替代固定列映射，格式是 `{"订单截图":"实际表头"}`，要求表头唯一；可指定部分附件列。`required` 单独指定必需类型。默认开始第 2 行，结束于最后有内容行。

配置中的 `supplier_column` 默认是 `K`。供应商位于其他列时，填写实际列字母，在线选区会据此扩展。完整 XLSX 也可把它设为 `null`，按唯一的“供应商”或“*供应商名称”等表头识别。同一商品记录出现多个供应商时，清单会标记冲突。选区快照保留供应商，输入 `p` 重新归类发票时，新清单也会包含该字段。

建议用明确商品列识别名称。未指定时复用旧脚本的「发票文件名去扩展名及末尾金额」规则，含末尾数字的商品可能误识别，须配置商品列。不同起始行同名商品始终分开。只有记录列（优先）、商品列或发票列的显式纵向合并才归入同一记录；不按相同文字自动合并，未合并的跨行同订单需先人工整理。跨类型横向合并不自动猜分类，记录警告及缺失。

去重范围为同记录同类型；跨类型、跨记录保留相同字节，避免丢失业务归属。每次运行独立目录，文件以排他模式创建，无自动覆盖。

## 在线浏览器与剪贴板

需 Node.js 20+ 和 Playwright。Windows 已有 Edge 时可直接使用独立的附件浏览器配置。安装包后可运行：

```powershell
npm install --no-package-lock
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local/pw-browsers'
node browser/authorized.mjs "https://docs.qq.com/sheet/你的表格" "python" "config.example.json" "T"
```

如需安装独立 Chromium，在同样设置了 `PLAYWRIGHT_BROWSERS_PATH` 的终端执行 `npx playwright install chromium --no-shell`。已安装该 Chromium 时，在线任务优先使用它。

第二参数可填写 Python 可执行文件绝对路径。第四参数是剪贴板选区的左上列，随后可选填批次名和 `--selection-only`，行为与主菜单相同。命令行兼容不加此参数时的在线 XLSX 导出处理。

选区 Ctrl+C 后在终端输入 `c`，读取 Windows `HTML Format`，解析 rowspan/colspan、img src、a href，使用当前表格页面正常 Fetch 获取资源，再交给相同分类模块。Fetch 遵循 CORS 与服务端权限；失败如实记录，不绕过验证，不扫描私有网络接口。可多次复制，最后输入 `q`。原站若只复制 canvas/私有格式且无 HTML，会明确失败。

本地登录状态保存在 `.local/chromium-profile/` 或 `.local/edge-attachments-profile/`，与日常浏览器配置分开。快照可能包含原始链接或签名，仅在 `.local` 保存，不应分享或提交。Blob URL 有效期受页面限制，跨域资源可能被 CORS 阻止。若图片只是缩略图，当前 Fetch 保存的也只是该资源，不能宣称原图。

单独离线验证 HTML：`python -m attachments html .local/selection.html --start-row 2 --start-col K --supplier-column K`；Windows 剪贴板入口：`python -m attachments clipboard --start-col K --supplier-column K`。脱离浏览器时外链不会自动联网，缺失资源记录 `online_fetch_required`。

在线 XLSX 中的发票链接必须在当前权限下可直接读取，页面预览、需跳转的链接和纯文件名仍会列为缺项。命令行的本地 XLSX 模式只离线读取。

## Open API 只读探测

官方范围接口：`GET /openapi/spreadsheet/v3/files/{fileId}/{sheetId}/{range}`；需要 `scope.sheet.readonly` 或 `scope.sheet`。请求头为 Access-Token、Open-Id、Client-Id。OAuth 授权与应用权限需实际配置，网页登录 Cookie 不可替代。

通过本机环境变量设置 `TENCENT_ACCESS_TOKEN`、`TENCENT_OPEN_ID`、`TENCENT_CLIENT_ID`（不要在代码、命令历史或聊天中粘贴真实令牌），然后：

```powershell
python -m attachments.openapi FILE_ID SHEET_ID K2:W100
```

响应仅写 `.local/openapi-response.json`，待人工核对业务返回码、范围、图片/链接字段。该命令不是附件提取成功标志。范围限制：行≤1000、列≤200、总单元格≤10000；禁止认证头重定向转发。未取得授权，本轮不请求私人文档接口，也未实现未经证实的附件 API。

## 目前边界

支持 drawing oneCellAnchor/twoCellAnchor 的起始格映射、共享字符串、inlineStr、合并格、相对/绝对关系路径、同格多图、cellimages.xml + DISPIMG 名称映射。图片原字节保存，不重编码。

Excel 现代 `vm` rich-value 单元格图片仅检测并警告，尚未实现 metadata/richData 关系链；absoluteAnchor 无单元格坐标时也警告，不猜位置。OLE 附件、公式 HYPERLINK、非标准私有图片索引暂不支持。合成测试不代表完整 Excel 文件兼容性，也不代表腾讯导出真实性；低层夹具专为 XML 方言回归构造。

源码仓库公开。真实表格、附件、manifest、快照、浏览器配置、凭证与下载均须留在已忽略目录。未触碰旧 `.feishu-edge-profile`，未清理 Git 历史。用户于 2026-11-25 明确要求：每次提交后推送到 GitHub；原 MVP 功能分支已同步。

验证证据与方案比较见 [EXPERIMENTS.md](EXPERIMENTS.md)。
