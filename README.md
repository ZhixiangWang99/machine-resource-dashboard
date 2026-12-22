# MachineBoard · 机器管理看板

集中查看多台昇腾 NPU 服务器的空闲卡、占用进程和历史卡时。适合训练团队找整机、查任务、按排期复盘资源使用情况。

![算力总览（模拟数据）](assets/screenshots/overview.png)

## 两分钟体验

需要 Python 3.10+ 和支持 JSON 函数的 SQLite。在仓库根目录运行以下命令。演示只用模拟数据，无需连接服务器。

```sh
python -B scripts/demo.py --check
python -B scripts/demo.py --port 8878
```

打开 [本地演示](http://127.0.0.1:8878/)，按 Ctrl+C 结束。演示数据存在临时目录中。

## 看板能回答哪些问题

| 问题 | 查看位置 |
| --- | --- |
| 哪台机器能放下一个八卡任务？ | 算力总览按机器展示各卡占用、计算利用率和 HBM。 |
| 昨晚是谁在用？ | 每日时间线支持 W/S 缩放、A/D 平移。悬停黄色片段查看任务和工作目录。 |
| 一周用了多少卡时？ | 使用记录按工号或全部任务排名，卡时统计支持 CSV 导出。 |
| 为什么机器变灰？ | 采样记录展示异常与恢复。持续中断 3 分钟后合并提醒。 |

![每日时间线（模拟数据）](assets/screenshots/timeline.png)
![使用记录（模拟数据）](assets/screenshots/records.png)

绿色表示空闲，黄色表示占用，灰色斜纹表示缺少有效采样。工号根据进程工作目录推断。无法确认时保留任务信息。占卡和计算利用率分别统计。

## 接入真实服务器

按[接入与排障指南](references/operations.md)将模板复制到仓库外的独立目录，修改副本中的 hosts.json。远端 Linux 需要 Python 3、SSH 和 npu-smi。默认每 30 秒采集一次，支持热更新机器清单。页面没有登录保护，请保留本机监听。不要提交生产清单、凭据或数据库。

- [排期与卡时统计](references/accounting.md)
- [作为 Agent 技能使用](SKILL.md)

本版本只做监控、统计和提醒，不会自动拉起或停止训练。

## 测试

```sh
python -m pip install pytest
python -m pytest -q tests
```

## 许可与致谢

项目使用 [Apache-2.0](LICENSE)。采集相关代码参考并包含 [Infra Workbench](https://github.com/addsubmuldiv/infra-workbench) 的部分代码，保留其 [MIT 许可](assets/dashboard/infra-workbench/LICENSE)。
