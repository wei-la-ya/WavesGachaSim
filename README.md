# 🌊 WavesGachaSim 鸣潮模拟抽卡插件

<p align="center">
  <img src="https://img.shields.io/badge/Version-1.1.0-blue?style=flat-square" alt="Version">
  <img src="https://img.shields.io/badge/License-GPL--3.0-green?style=flat-square" alt="License">
  <img src="https://img.shields.io/badge/Python-3.11+-orange?style=flat-square" alt="Python">
</p>

> 基于 gsuid_core 框架的鸣潮（Wuthering Waves）模拟抽卡插件，原生支持图片渲染、保底机制、特征码系统！

## ✨ 功能特性

- 🎰 **限定角色/武器池十连抽** - 模拟官方卡池，支持当期 UP 角色
- 🎯 **常驻角色/武器池** - 经典唤取模拟
- 🛡️ **保底机制** - 完整还原鸣潮保底规则（5星 80 抽、4星 10 抽）
- 💫 **50/50 歪卡机制** - 限定角色池经典体验
- 🔢 **特征码系统** - 9 位数字用户标识
- 📅 **每日抽卡限制** - 可配置的每日抽卡上限
- 🖼️ **精美图片渲染** - 原生 PIL 绘制（Core 线程池执行），失败自动回退文本
- 🔄 **卡池自动更新** - 每日自动从 API 获取最新卡池

## 📋 命令列表

| 命令 | 功能说明 |
|------|----------|
| `ww抽卡` | 限定角色十连抽 |
| `ww抽卡百连` | 限定角色一百连抽（默认关闭，需在配置内开启百连开关，会造成渲染压力上升，谨慎开启） |
| `ww抽卡百连武器` | 限定武器一百连抽（同需开启百连开关，也可发 `ww抽卡百连 武器`） |
| `ww抽卡百连常驻` | 常驻角色一百连抽（同需开启百连开关，也可发 `ww抽卡百连 常驻`） |
| `ww抽卡百连常驻武器` | 常驻武器一百连抽（同需开启百连开关，也可发 `ww抽卡百连 常驻武器`） |
| `ww抽卡武器` | 限定武器十连抽 |
| `ww抽卡常驻` | 常驻角色十连抽 |
| `ww抽卡常驻武器` | 常驻武器十连抽 |
| `ww切换卡池` | 切换限定角色池（输入编号或名称，无参数查看可选列表） |
| `ww切换武器卡池` | 切换限定武器池（输入编号或名称，无参数查看可选列表） |
| `ww模拟绑定` | 查看或绑定 9 位特征码 |
| `ww更新卡池` | 强制从 API 刷新卡池（仅主人） |
| `ww模拟抽卡帮助` | 查看帮助信息 |

## 📦 安装方法

```bash
# 在 gsuid_core 插件目录执行
git clone https://github.com/wei-la-ya/WavesGachaSim.git
```

本插件**必装依赖 XutheringWavesUID**（已在 `pyproject.toml` 的 `[tool.gsuid] require_plugins` 中声明）：通过商店安装本插件或启动 Core 时，框架会自动补装 XWUID，并按依赖拓扑顺序先加载 XWUID 再加载本插件。
卡池列表从 `https://wh.loping151.site`（个人维护的卡池接口，非库洛官方域名）获取；封面图来自库洛官方 CDN（`*.kurobbs.com`、`*.kurogame.com`，仅允许 https 白名单域名），统一转为 **webp** 缓存到 `data/WavesGachaSim/pool_pics/`。卡池更新与插件启动时会提前把当期卡池封面缓存好；选池时优先直接读本地 webp 缓存，仅个别未缓存时才兜底现场下载转 webp（极端下载失败才画占位封面）。角色元素与武器类型通过 XWUID 的模型接口（`get_char_model` / `get_weapon_model`）实时查询，不读取 XWUID `data/` 下的 JSON 配置；立绘优先使用插件内置 `texture2d`，未内置的立绘/武器图标只读回退 XWUID 本地资源目录，仍无图时显示名称占位。

版本与使用范围说明：
- 开启 `GachaSimInjectHelp`（把模拟抽卡帮助附加到 XWUID 帮助图）需要包含 commit `d58516e5` 及以上的 gsuid_core 版本；未包含该接口的 Core 会自动跳过挂载，不影响其他功能。Web 修改该开关后需重载本插件生效。
- 本插件面向单平台使用（同平台多 Bot 可用）：保底、选池与特征码数据未按 `bot_id` 隔离，跨平台使用相同 `user_id` 会共享数据。
- 卡池上下架时间按北京时间（UTC+8）判断，不受服务器本地时区影响；卡池列表每日首次使用时自动从接口刷新，接口失败或断网时沿用本地缓存兜底，也可发 `ww更新卡池` 强制刷新。
- 跨插件依赖说明：对 XWUID 的查询统一封装在 `WavesGachaSim/xwuid_bridge.py`（通过 Core 规范包路径 `plugins.XutheringWavesUID...` 惰性调用，不重复执行 XWUID 入口）。若 XWUID 后续版本重构内部接口导致调用失败，对应元素/类型图标、立绘回退或特征码显示会自动降级，不影响抽卡与保底计算。
- 每日计数历史行仅保留近 7 天，启动或热重载时自动清理；十连与百连在图片完全无法生成且关闭 `GachaSimTextFallback` 时不扣次数、不保存保底。

## ⚙️ 配置说明

插件提供以下配置项（可在 Web 管理后台修改）：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `GachaSimEnabled` | ✅ 开启 | 模拟抽卡总开关 |
| `GachaSimDailyLimit` | 300 | 每个用户每天每种卡池类型的抽数上限（0 为无限制） |
| `GachaSimMasterUnlimited` | ✅ 开启 | 主人（pm=0）不受每日抽卡次数限制 |
| `GachaSimEnableBailian` | ❌ 关闭 | 百连功能开关（开启会增加渲染压力，谨慎开启） |
| `GachaSimBailianMerge` | ✅ 开启 | 百连结果使用合并转发发送（关闭则拼成一条多图消息） |
| `GachaSimTextFallback` | ✅ 开启 | 渲染失败时回退为纯文本；关闭且结果完全无法生成时不扣次数、不存保底 |
| `GachaSimPoolMode` | 跟随接口 | 卡池选择模式（跟随接口 / 手动指定；手动指定只在当期未过期卡池中匹配下方角色名） |
| `GachaSimManualPool1` | 空 | 手动指定模式下的卡池 1（填 UP 角色名，仅匹配当期未过期卡池，留空用当期 UP） |
| `GachaSimManualPool2` | 空 | 手动指定模式下的卡池 2（仅匹配当期未过期卡池，留空不启用） |
| `GachaSimManualPool3` | 空 | 手动指定模式下的卡池 3（仅匹配当期未过期卡池，留空不启用） |
| `GachaSimUserSwitchAll` | ✅ 开启 | 开启用户可切全部当期限定池；关闭仅限手动指定范围（手动配置均未命中当期池时回退全部当期池） |
| `GachaSimInjectHelp` | ❌ 关闭 | 把模拟抽卡帮助挂载到 XWUID 帮助图（需含 `d58516e5`+ 的 Core 与 XWUID；Web 修改后重载本插件生效） |

## 📂 项目结构

```
WavesGachaSim/
├── __init__.py                 # 外层入口声明
├── __nest__.py                 # 嵌套加载声明
├── pyproject.toml              # 项目配置（含 require_plugins 依赖声明）
├── README.md                   # 用户文档
├── LICENSE                     # GPL-3.0 许可证全文
├── ICON.png                    # 插件图标
├── tests/                      # 离线单元测试（pytest）
└── WavesGachaSim/
    ├── __init__.py             # 命令处理逻辑
    ├── pool_types.py           # 共享 TypedDict 与卡池结构
    ├── xwuid_bridge.py         # XWUID 跨插件接口统一桥接
    ├── version.py              # 版本号
    ├── gacha_service.py        # 抽卡核心算法
    ├── pool_manager.py         # 卡池管理
    ├── data_manager.py         # 数据层封装
    ├── models.py               # 数据库模型与索引迁移
    ├── api.py                  # API 请求
    ├── draw_gacha_result.py    # 图片渲染
    ├── gacha_sim_config.py     # 配置项
    ├── gacha_help/
    │   ├── help.json           # 帮助信息
    │   └── get_help.py         # 帮助图生成
    ├── config/
    │   ├── standard_pools.json # 常驻池配置
    │   └── weapons_3star.json  # 3星武器列表
    ├── templates/assets/       # 卡框与图标素材
    └── texture2d/              # 内置图片素材
```

## 🤝 致谢

- [gsuid_core](https://github.com/gsuid_core/gsuid_core) - 核心框架
- [XutheringWavesUID](https://github.com/Loping151/XutheringWavesUID) - 资源图片与卡池数据来源
- [AstrBot鸣潮模拟抽卡插件](https://github.com/Ruafafa/astrbot_plugin_ww_gacha_sim) - 部分样式与资源参考使用来源
- [抽卡资源](https://github.com/TomyJan/WutheringWaves-UIResources) - 角色与武器抽卡资源来源于此
- **Claude**
- **Gemini**
- **ChatGPT**
- **Minimax**
- **豆包**
- **DeepSeek**
- **Kimi**
- **Qwen**
- **Grok**

## 📄 License

本插件基于 **GPL-3.0-or-later** 许可证开源。

---

<p align="center">
  <sub>Made with ❤️ for Wuthering Waves players</sub>
</p>
