# DataValid_PP

本项目当前包含三类能力：

1. 基础校验：检查 Excel 字段、日期、金额、收入/支出、账号级分类组合。
2. 前端校验工作台：上传 Excel 后在页面中查看错误、在线修改、重新校验。
3. 历史异常报表：把多个月 Excel 导入 SQLite，输出趋势、异常增减、新增组合、缺失组合。

## 基础校验

运行：

```powershell
py src\run_precheck.py --step basic --input "C:\Users\Administrator\Desktop\银行流水解析6月.xlsx" --output output\june_basic_issues.xlsx
```

核心配置：

```text
config/bank_statement_rules.json
config/category_account_rules.csv
```

账号级分类组合按以下字段判断：

```text
公司名称 + 币种 + 银行名称 + 银行账号 + 收支大类 + 收支小类
```

## 前端校验工作台

启动：

```powershell
py -m uvicorn webapp.app:app --host 127.0.0.1 --port 8765
```

打开：

```text
http://127.0.0.1:8765/
```

当前版本是原型：批次数据保存在内存中，刷新服务后会丢失。

## 历史异常报表

脚本：

```text
scripts/history_anomaly_report.py
```

示例：用 4月、5月、6月文件生成历史库和报表。

```powershell
py scripts\history_anomaly_report.py --reset-db `
  --inputs "C:\Users\Administrator\Desktop\银行流水解析4月.xlsx" `
           "C:\Users\Administrator\Desktop\银行流水解析5月.xlsx" `
           "C:\Users\Administrator\Desktop\银行流水解析6月.xlsx" `
  --db data\history_transactions.db `
  --output output\history_anomaly_report.xlsx
```

输出：

```text
data/history_transactions.db
output/history_anomaly_report.xlsx
```

报表 sheet：

- `总览`
- `按月份趋势`
- `本月大类排行`
- `本月小类排行`
- `本月账号排行`
- `异常增长减少`
- `本月新增组合`
- `本月缺失组合`
- `组合月度明细`

默认使用同期对比：

```text
--compare-mode same-period
```

含义：如果目标月只有 1-5 号数据，历史月份也只取 1-5 号参与对比，避免用完整月和半个月直接比较。

如果需要完整月对比：

```powershell
py scripts\history_anomaly_report.py --compare-mode full-month ...
```

默认异常阈值：

- 环比增长超过 `100%`：异常增长
- 环比下降超过 `70%`：异常减少
- 当前值高于近 3 月均值 `3 倍`：异常增长
- 当前值低于近 3 月均值 `30%`：异常减少

可调整：

```powershell
--increase-pct 1.0
--decrease-pct -0.7
--avg-multiple 3.0
--low-avg-ratio 0.3
```

## 后续接 BI

建议把以下表同步到公司 BI：

```text
history_transactions      明细事实表
monthly/category/account  聚合指标表
anomaly_report            异常结果表
```

当前 SQLite 是本地原型，后续可以迁移到 MySQL/PostgreSQL 或公司数仓。
