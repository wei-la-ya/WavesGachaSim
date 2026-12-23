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
卡池列表从 `https://wh.loping151.site` 获取，封面图来自库街区 CDN（`*.kurobbs.com`）。角色元素与武器类型通过 XWUID 公开的模型接口（`get_char_model` / `get_weapon_model`）实时查询，不直接读取 XWUID 的 `data/` 目录文件，也无需手动维护角色/武器映射表；立绘优先使用插件内置 `texture2d`，缺失时回退 XWUID 资源。

版本与使用范围说明：
- 开启 `GachaSimInjectHelp`（把模拟抽卡帮助附加到 XWUID 帮助图）需要包含 commit `d58516e5` 及以上的 gsuid_core 版本；未包含该接口的 Core 会自动跳过挂载，不影响其他功能。Web 修改该开关后需重载本插件生效。
- 本插件面向单平台使用（同平台多 Bot 可用）：保底、选池与特征码数据未按 `bot_id` 隔离，跨平台使用相同 `user_id` 会共享数据。

## ⚙️ 配置说明

插件提供以下配置项（可在 Web 管理后台修改）：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `GachaSimEnabled` | ✅ 开启 | 模拟抽卡总开关 |
| `GachaSimDailyLimit` | 300 | 每日抽卡次数上限（0 为无限制） |
| `GachaSimMasterUnlimited` | ✅ 开启 | 主人（pm=0）无限抽取 |
| `GachaSimEnableBailian` | ❌ 关闭 | 百连功能开关（开启会增加渲染压力，谨慎开启） |
| `GachaSimBailianMerge` | ✅ 开启 | 百连结果使用合并转发发送（关闭则拼成一条多图消息） |
| `GachaSimTextFallback` | ✅ 开启 | 渲染失败时使用文本回退 |
| `GachaSimPoolMode` | 跟随接口 | 卡池选择模式（跟随接口 / 手动指定） |
| `GachaSimManualPool1` | 空 | 手动指定模式下的卡池 1（填 UP 角色名，留空用当期 UP） |
| `GachaSimManualPool2` | 空 | 手动指定模式下的卡池 2（留空不启用） |
| `GachaSimManualPool3` | 空 | 手动指定模式下的卡池 3（留空不启用） |
| `GachaSimUserSwitchAll` | ✅ 开启 | 用户可切换全部卡池（关闭则仅限配置范围内） |
| `GachaSimInjectHelp` | ❌ 关闭 | 把模拟抽卡帮助挂载到 XWUID 帮助图（需含 `d58516e5`+ 的 Core 与 XWUID；Web 修改后重载本插件生效） |

## 📂 项目结构

```
WavesGachaSim/
├── __init__.py                 # 插件入口
├── pyproject.toml              # 项目配置
├── README.md                   # 用户文档
├── ICON.png                    # 插件图标
└── WavesGachaSim/
    ├── __init__.py             # 命令处理逻辑
    ├── gacha_service.py       # 抽卡核心算法
    ├── pool_manager.py        # 卡池管理
    ├── data_manager.py        # 数据层封装
    ├── models.py              # 数据库模型
    ├── api.py                 # API 请求
    ├── draw_gacha_result.py   # 图片渲染
    ├── gacha_sim_config.py    # 配置项
    ├── gacha_help/
    │   ├── help.json          # 帮助信息
    │   └── get_help.py        # 帮助图生成
    ├── config/
    │   ├── standard_pools.json # 常驻池配置
    │   └── weapons_3star.json # 3星武器列表
    ├── templates/assets/       # 卡框与图标素材
    └── texture2d/             # 图片素材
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
