# TemisGuard 前端优化验收

| 验收项 | 证据 |
| --- | --- |
| 桌面侧栏、移动端两行导航、键盘切换和减少动效 | section-*.png；refinement.spec.ts |
| 创建运行分区、范围修改后重新确认 | create-ready-*.png；lifecycle.spec.ts |
| 等待审批、审批回执、同轮续读、未知结果 | execution-ask-*.png、approval-handoff-*.png、approval-settled-*.png、execution-outcome-review-*.png；execution.spec.ts |
| 六板块正常数据、历史空集与设置分类 | *-service-content-*.png、runs-empty-*.png、settings-*.png；a11y-content-states.spec.ts |
| 四档无障碍扫描 | 同目录 *-a11y.json；不等同语音读屏 |

保留 Vue 工作台、Legacy Studio 和现有 API 契约。关键状态覆盖 1440、1024、390、320 px；成功和失败回执由浏览器测试按契约注入。真实后端联调缺口见 [接口对齐清单](../../../api/v27-interface-alignment.md)。

完整回归在隔离副本运行，避免覆盖工作区原有截图。最终结果以该进程退出状态为准。

## 终验

- 类型、ESLint、Stylelint、契约、170 项单测、构建与体积预算通过。浏览器全量日志记录 125 项逐条通过；Windows 进程未正常返回，未将聚合命令记为退出 0。
- 性能初测工作台 390 px CLS 为 0.05237，超出 0.05。稳定会话栏与移动内容区尺寸后重新构建，生产性能 28 组通过，最大 CLS 0.02939，原门槛不变。
- 最终布局另行复验六板块与会话交互，4 个浏览器用例通过，并更新两档全页截图。

### 最终版复跑

独立 Vite 服务下，最终产品源码的 125 项浏览器用例中 124 项直接通过；唯一失败是登录成功重载时 Axe 先于新页面挂载执行。测试改为在登录和退出前注册 load 等待器，未改产品逻辑、跳过检查或放宽门槛；隔离副本对该用例连续三次复验通过。性能以同一产品源码的 28 组独立生产门禁结果为准。
