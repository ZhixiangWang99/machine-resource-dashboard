# 接入和排障

## 从空目录启动

在技能根目录运行下列命令。目标目录换成用户指定的新位置。已有项目直接检查已有服务和配置，切勿覆盖。

```powershell
python -c "import shutil; shutil.copytree('assets/dashboard', 'D:/MachineBoardRun')"
Set-Location D:/MachineBoardRun
python -B board.py --port 8879
```

默认清单禁用示例节点。确认 [本地服务](http://127.0.0.1:8879/api/live) 返回空 hosts。服务端无登录保护，保留回环监听。当前项目若已使用其他端口，以启动参数为准。
接入有权限的 Linux 测试机。远端需 python3 及 昇腾设备管理工具 `npu-smi`。核验 SSH 主机指纹并登记到 known_hosts。使用最小权限账号，先确认能读取目标设备和允许查看的进程目录。默认 OpenSSH 批处理密钥模式，可用 key_file 指定本机密钥路径。
仅编辑运行目录 hosts.json，填写唯一稳定的 id、environment、name、address、port、user。保持 skip_cmdline 为 true，改 enabled 为 true 后保存。不要复用退役机器的 id。密码模式设 auth 为 password，先在运行目录执行以下命令，由用户在本机隐藏输入。凭据存入系统密钥环 MachineBoardShare，不能把密码作为参数或写入清单。

```powershell
python -m pip install -r requirements-password.txt
python board.py --credential lab-01
```

每 30 秒重载清单。检查两轮采样时间递增、卡数与驱动输出一致，再看时间线。Ctrl+C 停止前台进程，库保留在运行目录。关闭浏览器不停止采集，电脑休眠或网络不可达会缺样。桌面通知面向 Windows。保留原目录与日志，验证完成前不要替换现有部署。

## 从症状到证据

| 问题 | 验证路径 |
| --- | --- |
| 看板全灰 | 先查本地 HTTP 服务和 /api/live 的 error、now、hosts，再按 id 查 /api/samples?host=lab-01。多机同刻中断检查采集进程、休眠、VPN 路由及 SSH 错误，不能仅凭颜色断言 VPN 故障。 |
| 单机断采 | 区分连接超时、密钥校验、认证拒绝、远端 Python 和驱动错误。密码模式在探针传输错误时自动分段重试一次，查看 note。持续 180 秒告警，同批合并，恢复记录中断时长。确认新采样连续成功再报恢复。 |
| 任务未识别 | 查 /api/records?days=1&unknown=1 和 /api/timeline?day=YYYY-MM-DD。对仍存活且获准读取的 PID 核对 pwdx 与进程启动身份。只有路径中唯一的独立“字母加八位数字”目录可推断工号。共享目录、仓库作者和登录账号不能证明提交人。历史进程退出后沿用当时证据。 |
| 空闲为何未提醒 | 示例仅针对整机八卡。北京时间周一至周五 09–12 点，下午 14 点至周一二四 21 点、周三五 19 点。窗口内八卡实测空闲累计 15 分钟提醒，断采、未知或单卡占用暂停，两卡以上占用清零。换窗口、重启或设备变化需重新计时。 |
| 已部署训练为何没跑 | 若另有调度系统，检查调度进程、暂停标记、白名单、有效期、排期、时间窗、剩余时长及实际阈值。核查是否有外部任务，查看对应轮次的启动回执、日志时间、递增 step、loss 及退出原因。只有启动命令无法证明已经训练。 |

模板不附带模型或自动训练执行器。对已有训练系统，先只读确认实际策略。只有明确授权且时段无冲突、目标卡全空、数据新鲜、退出时间可控时才考虑执行。只操作能匹配本轮标识与进程身份的自有任务。暂停新启动与停止当前轮次分别核实。

## 来源

看板沿用 MachineBoard 项目。设备解析器与精简的 Linux 采集探针来自 [Infra Workbench](https://github.com/addsubmuldiv/infra-workbench)，保留 [MIT 许可](../assets/dashboard/infra-workbench/LICENSE)。
