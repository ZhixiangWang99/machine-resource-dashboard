---
name: machineboard
description: This skill should be used when the user asks to find idle Ascend NPU cards across hosts, inspect device occupancy and task ownership in MachineBoard, diagnose missing samples, calculate card-hours for a schedule, or run the local dashboard demo.
version: 1.0.0
domain: common
function: diagnose
tags: [ascend, npu, monitoring, machineboard]
metadata:
  triggers: ["查看昇腾空闲卡", "统计机器占用卡时"]
---

# MachineBoard 昇腾 NPU 多机算力看板

本技能仅面向昇腾 NPU。用看板回答哪台机器有空卡、谁在用、用了多久。只查询已授权的机器。查看已有看板时，直接用它的地址，不再启动另一套采集服务。

## 需要哪些信息

- 查空卡时，确认需要几张卡、是否必须在同一台机器上。没有指定数量时，按机器列出空卡。
- 查历史时，确认机器和北京时间范围。按团队统计时，还需要团队的排期和共享规则。
- 只想体验功能时，用模拟数据。真实看板不可用时，直接报告原因，不能改用模拟数据回答。

下面的命令从本技能所在目录执行，使用 Python 3.10 或更高版本，SQLite 需要支持 JSON 函数。

## 哪台机器有空卡

打开“算力总览”，或读取看板的 `GET /api/live`。检查每台机器的最近采样时间、在线状态和卡号。只列出最近 90 秒内有有效采样且明确标为空闲的卡。

例如，用户要在一台机器上跑八卡任务，两台机器各空四张。应回答“暂时没有一台机器能跑。第一台空出 0 至 3 号卡，第二台空出 4 至 7 号卡。”空闲不代表已获准使用。

以下截图均使用模拟数据。绿色表示空闲，黄色表示占用。

![算力总览，两台机器各有四张空卡](assets/screenshots/overview.png)

## 谁在用，跑了多久

1. 在“每日时间线”选择日期，找到机器和卡号。把鼠标停在黄色时段上，查看起止时间和任务目录。绿色表示空闲，灰色斜纹表示缺少有效记录。
2. 在“使用记录”按工号或任务查询。选定时间后查看时长排名。切到“全部排名”可看到没有工号的任务。
3. 指明工号是否来自进程工作目录。目录中没有唯一工号时，保留可见的任务名和路径，注明无法确认使用人。不要根据共享账号或代码作者猜测。

在时间线上把鼠标停在黄色片段上，可以看到这次任务的起止时间和工作目录。

![每日时间线，悬停查看使用人和任务目录](assets/screenshots/timeline.png)

在“使用记录”里选择“全部排名”，没有工号的任务也会按任务名列出。

![使用时长排行榜和任务明细，示例中 eval.py 没有可识别的工号](assets/screenshots/records.png)

## 看板变灰了怎么办

对照 `GET /api/samples?host=lab-01` 和最近的成功采样，将示例 ID 换成实际机器 ID。区分连接失败、认证失败和驱动查询失败。给出受影响机器、首次失败时间、是否恢复和下一步检查。详见[接入和排障](references/operations.md)。

## 怎样按排期统计

按[统计口径](references/accounting.md)准备整机排期表，用只读方式查询运行目录里的数据库。

```bash
python -B scripts/report.py "运行目录/usage.sqlite3" "排期.csv"
```

按机器给出占用、空闲和未知卡时。注明时间范围、覆盖率和计算分母。缺失记录不能当成空闲。占用时长不能用来推算芯片的计算负载。

## 如何演示或接入新机器

演示前先运行自检。自检通过后，按需启动模拟看板。

```bash
python -B scripts/demo.py --check
python -B scripts/demo.py
```

打开 [本机演示页](http://127.0.0.1:8878/)，确认两台模拟机器各有八张卡。端口冲突时使用 `--port` 指定可用端口。按 Ctrl+C 退出。演示使用临时数据库，不连接真实服务器。

首次接入时按[接入和排障](references/operations.md)复制模板到独立目录，先核对一台机器的两轮采样。默认只在本机查看。不要公开凭据、真实工号、任务目录或数据库。该技能提供监控和提醒，不启动或停止训练。
