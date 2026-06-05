# DataValid_PP

这个项目把校验拆成两个独立步骤：

1. 基础校验：只检查 Excel 自身字段是否合规，不连接数据库。
2. 历史比对：只和数据库里的历史流水比对，用来发现重复上传或历史金额变化。

## 你的 Excel 如何读取

当前配置针对 `银行流水解析4月.xlsx` 的 `银行解析` sheet：

- 表头行：第 3 行
- 读取底稿字段：A-N 列
- 忽略人工审查字段：O-T 列
- 忽略空列：U 列
- `收支类型` 是可选列，有这个列就保留，没有这个列也不报错

这些都在 `config/bank_statement_rules.json` 里配置。

## 如何配置基础校验规则

打开：

```text
config/bank_statement_rules.json
```

常用配置：

- `excel.sheet_name`: 要读取的 sheet 名
- `excel.header_row`: 表头在第几行
- `excel.ignored_columns`: 不读取的列名，例如你手工添加的 O-T 检查项
- `basic_validation.required_columns`: 必须存在且不能为空的字段
- `basic_validation.optional_columns`: 可有可无的字段，例如 `收支类型`
- `basic_validation.date_columns`: 日期字段
- `basic_validation.amount_columns`: 金额字段
- `basic_validation.amount_pair`: 收入/支出二选一规则
- `basic_validation.allowed_values`: 字段允许值白名单

## 如何配置数据库历史比对

历史比对配置在同一个 JSON 的 `history_compare`：

```json
"history_compare": {
  "enabled": true,
  "table": "historical_bank_transactions",
  "key_columns": ["公司名称", "币种", "日期", "银行名称", "银行账号", "收支大类", "收支小类", "备注"],
  "amount_columns": ["支出金额", "收入金额"]
}
```

意思是：

- 用 `key_columns` 拼出一条流水的唯一标识
- 如果数据库已经有同样 key，报 `DUPLICATE_HISTORY`
- 如果同样 key 的收入/支出金额和数据库不一致，报 `HISTORY_AMOUNT_CHANGED`

后续接真实数据库时，先不要改基础校验，只替换 `HistoryComparator._load_existing()` 的查询来源即可。

## 运行命令

基础校验：

```powershell
python src\run_precheck.py --step basic --input "C:\Users\Administrator\Desktop\银行流水解析4月.xlsx" --output output\basic_issues.xlsx
```

历史比对：

```powershell
python src\run_precheck.py --step history --input "C:\Users\Administrator\Desktop\银行流水解析4月.xlsx" --db data\precheck_rules.db --output output\history_issues.xlsx
```

两个步骤一起跑：

```powershell
python src\run_precheck.py --step all --input "C:\Users\Administrator\Desktop\银行流水解析4月.xlsx" --db data\precheck_rules.db --output output\all_issues.xlsx
```
