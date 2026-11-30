# 开发自测报告：织界增量：仅控制面部署与成员语音路由

> 填写要求：引用真实证据路径；无法执行的检查必须标为“未验证”并说明原因。

## 构建或运行检查

{{BUILD_OR_RUN_RESULTS}}

## 自动化测试

{{AUTOMATED_TEST_RESULTS}}

**待 F 阶段执行（不是通过记录）：** TASK-001 的最近正式证据针对采样修订前版本。保留原记录和尝试次数；本机补充运行不替代 F 证据。合法进入 `F_SELF_TEST` 后，为当前代码树登记必跑回归并执行：

```text
python -B zhijie.py add-check zhijie-peer-voice --check-id direct-media-regression --stage F_SELF_TEST --command "python -B probes/direct/run.py"
python -B zhijie.py verify zhijie-peer-voice --check-id direct-media-regression --actor self_tester --role self_tester --timeout 90
```

届时填入实际证据路径、结果和未覆盖范围；不以本机音频代替原生三端验证。

## 异常与边界检查

{{EXCEPTION_AND_BOUNDARY_RESULTS}}

## 设计符合性

{{DESIGN_COMPLIANCE}}

## 安全检查

{{SECURITY_REVIEW}}

## 未完成实现检查

{{PLACEHOLDER_AND_TODO_REVIEW}}

## 结论与证据

{{SELF_TEST_CONCLUSION_AND_EVIDENCE}}
