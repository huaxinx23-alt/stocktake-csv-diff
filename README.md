# 库存盘点对账 · stocktake-csv-diff

在本地对比账面库存和实盘数量。适合手工盘点后的第一轮核对。不联网、不依赖第三方 Python 包，不修改原文件，不写入 ERP。

**先核对盘点范围。** 两份表要覆盖同一实际范围。只盘 A-01 库区，就把账面表也筛到 A-01：同一 SKU 在 A-01 有 6 件、在 A-02 有 4 件，A-01 实盘 6 件应与账面 6 件对比，而不是与全仓 10 件对比。即使两份表的仓库名称相同，工具也无法判断这类范围不一致。

## 快速试用（Windows PowerShell，Python 3.9+）

在项目目录打开 PowerShell，运行：

```powershell
py -3 stockdiff.py examples/book.csv examples/count.csv -o report.xlsx
```

用 Excel 人工核对时优先输出 `.xlsx`，它会把 SKU 存成文本，保留前导零。CSV 适合程序处理；若不同的仓库和 SKU 组合在 CSV 中会显示相同，工具会停止并建议改用 `.xlsx`。

Linux/macOS 可用 `python3` 替代 `py -3`。输出必须是尚未存在的路径。若用其他程序捕获命令的输出和报错，按 UTF-8 读取。示例全是虚构数据。完整报告应有 7 行：一致 1 行、盘亏 2 行、盘盈 1 行、未盘 2 行、账面无记录 1 行。

示例中自发仓的 00017 少了 3 件，云仓的 00017 一致；00020 明确实盘为 0，算盘亏；00019 实盘空白，算未盘；00022 在实盘表中没有记录，也算未盘；00021 没有账面记录，单列待查，不擅自按账面 0 算盘盈。

若只想处理异常，不必在 Excel 里手动筛选。加上 `--exceptions-only`：

```powershell
py -3 stockdiff.py examples/book.csv examples/count.csv -o exceptions.csv --exceptions-only
```

示例异常报告应有 6 行，不含表头。筛选会省略「一致」行，但仍保留未盘及账面无记录；终端汇总仍统计全部 7 行。全部一致时，异常 CSV 只有表头。

## 在 Excel 里核对

可以直接打开上面的完整报告 `report.xlsx`。若只想在 Excel 里看异常，另存为 `exceptions.xlsx`，不会覆盖完整报告：

    py -3 stockdiff.py examples/book.csv examples/count.csv -o exceptions.xlsx --exceptions-only

Excel 报告中仓库、SKU、状态是文本，件数仍是数字。前导零和长 SKU 不会被当作数字改写；源 CSV 若已经丢了数字，工具无法还原。

## 复用其他仓库的导入规则（命令行）

不同系统把同一列叫「区域」「配送仓」或「库区」时，不必每次手工改 CSV。按两份表分别配置仓库（warehouse）、SKU（sku）、代表物理件数的数量（quantity）。先复制 [虚构示例规则](examples/import-profile/profile.json)，在 headers 写下该来源的完整表头，在 columns 指定用哪三列。不要把「可售」「已预留」误选成物理库存。

示例把「内部货号」和「扫码编号」都映射为 SKU，因为示例里的扫码值本来就是同一套内部货号。导入规则只选列，不转换编号。如果扫码得到的是条码或供应商货号，请先按已核实的对照表换成内部 SKU，再导出用于对账的 CSV；编号文字相同也不代表是同一商品。

账面和实盘不能指向同一份文件的同一个数量列。若系统把两种数量放在同一个 CSV，可以传入同一文件，但要为两边明确指定不同的数量列。

    py -3 stockdiff.py examples/import-profile/book.csv examples/import-profile/count.csv --profile examples/import-profile/profile.json -o review.xlsx

列顺序可以变；新增、缺失或重复列都会停止，不产生报告。先核实新表头含义再改规则，不自动挑相似列。规则文件只含列名，不需要上传库存或订单。省略 --profile 时仍按原有标准列名识别。当前桌面预览分支尚不支持导入规则。

## 输入约定

- 账面：`仓库,SKU,账面数`；实盘：`仓库,SKU,实盘数`。也支持 `warehouse,sku,expected` / `warehouse,sku,counted`。可以有其他列。
- 如果某个仓库名只出现在一份表里，命令会提示来源和行数。请核对名称或导出范围；工具不会自动把不同仓库视为同一个。
- 单位是物理整件，不是销售包；同一个仓库 + SKU 在每份表中只能出现一次。工具不猜重复行是拆分数量还是重复录入。
- 默认 UTF-8（接受 BOM）。旧版 Excel 导出如果是 GBK，可对对应文件指定 `--book-encoding gb18030`、`--count-encoding gb18030`。输入只支持逗号分隔 CSV；XLSX 仅支持输出。
- 仓库和 SKU 比较时去掉首尾空白，不改变内部字符或大小写，SKU 保留前导零。两份表的原始写法若仅去掉首尾空白后才匹配，终端会提示受影响的组合数，即使只导出异常也是如此。
- Excel 打开 CSV 报告时用“自文本/CSV”导入并将 SKU 列设为文本。程序会给有常见公式前缀的仓库/SKU 加单引号，报告用于人工核对，不应回导当主数据。
- 只有两边都有数字时才计算 `实盘 − 账面`。缺失、未盘和零分别处理。

## 验证

```powershell
py -3 -m unittest discover -s tests -v
```

## 许可证

[MIT](LICENSE)。反馈时请使用虚构数据，不要附上真实库存或订单。
