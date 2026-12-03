# SBCST 服装在 KK 与 KKS 中使用四项以外骨骼权重的实施与验收计划

2026-12-01。用户已确认采用同一份「四权重 S＋完整例外附件」。原版 KK 用 CPU 计算例外点，沿用服装的 SkinnedMeshRenderer（下称 SMR）。KKS 在装载时将完整权重写回原生 Mesh。按最新范围，首轮通过 Studio MCP 在 KKS CharaStudio 验证五骨当帧画面，再在原版 KK CharaStudio 验证混合蒙皮。

目标是追踪一项来自 Blender 的骨骼权重，直到角色实际显示的那一帧，并量出恢复完整例外行对动骨交界处急折和撕裂的影响。普通玩家装上服装 zipmod 后可使用原有 S 网格。运行扩展只在能找到匹配附件的服装上启用增强。这里的「未装扩展」仍以服装本来需要的 Sideloader、动骨植入等依赖已就绪为前提。

## 四条链路

| 链路 | 已核实的起点 | 实现交付物 | 通过的证据 |
|---|---|---|---|
| 1. 原版 KK 运行时 | 5.6 的原生 Mesh 每点最多四项。已查 SMR 程序集，蒙皮没有可覆写的 C# 虚函数 | 可选 KK 插件，在服装实例里混合原生四权重与例外点完整蒙皮 | Maker、正常游戏、Studio 的实际画面和相同帧骨矩阵，含换装及重绑 |
| 2. KKS 运行时 | 本机主程序、CharaStudio、独立 VR 均为 2019.4.9f1，支持可变权重 | 可选 KKS 插件，恢复原生 Mesh，管理当前画质档和目标 SMR | 最终 Mesh 读回含第五项，正确的画质设置持续到绘制，同一入口拍到预期位移 |
| 3. 导入与发布 | KK 工程 5.6.2f1，维护方 KKS 工程 2019.4.9f1。两套 BlenderFBX 后处理都有四槽读写分支 | Blender 侧来源数据、Unity 最终索引附件、可直接使用的 S Prefab 与正式 zipmod | FBX、导入后、构建前后及游戏最终实例均能定位同一例外点、同一根骨 |
| 4. 验收 | 旧五骨样例的离线矩阵对照得到 1 cm。本轮许可证激活后，5.6 编辑器已能构建正式包并执行 BakeMesh | 五骨测试服装、同帧真实服装 S/SX 对照、逐入口证据与性能记录 | 先在 Studio 画面量出 1 cm，再对真实交界带分别报告改善、无变化和退化 |

## 1. 固定 S、例外集与完整参考

- **S** 直接取研究 31 所用的已存四权重。可行行已经过 SBCST 的支持骨选择。只有冲突例外行使用最大的四项再归一。**E** 直接取同部件的存档例外标记 `exceptions_S`。用 S 的非零项数筛选无法识别这些行。
- **SX** 在 E 内取截断前 S_u 的整行，在 E 外逐元素取 S。沿用 31 实现对 S_u 的骨列顺序和行归一口径。恢复内容包括所有身体骨、动骨及其原份额，可能有第六项及更多项。SU 在所有顶点使用 S_u，会同时改变普通行。这里的比较始终使用 S/SX。[研究 31，权重集与一致性检查](../research/31_四骨截断改进与姿态超出分解探索方案.md)
- 首件已选 **His503 的 hs03 pleated skirt**。输入清单有 16,761 个源顶点、5,615 个例外，S_u 全部行的最大影响数为 9。备选 **AfterBell 的 Afterbell_Outer** 有 23,776 个源顶点、11,659 个例外，S_u 最大为 14。两者在研究 29 的交界带并集 U 内分别有 5,569、7,052 个改动行。构建和耗时按整件 E 及其 Unity 拆点统计，收益按固定 U 评价。两件均为已曝光病例。[轮次 31 输入清单](<../../../Neon Vertex/Garment-Transfer-Tests/weight-dynband-trunc-20261201/inputs/manifest31.json>)、[研究 30 的部件计数与可见病例](../research/30_动骨交界带源侧基线探索结果.md)

冻结每件服装的静止几何、三角化和拓扑、S、S_u、E、顶点及骨列身份和文件摘要。将 E 表示成布尔掩码，在源精度核对 `SX[~E] == S[~E]` 及 `SX[E] == 31 的完整参考[E]`。沿用 31 的 C1 检查历史截断及浮点并列。把相同数据送入导出和离线验算两端，避免用最终读回反向生成预期值。后续新的 SBCST 导出应在影响数约束与清理前保留完整行，并随四项结果保留例外记录。[输入整理](<../../../Neon Vertex/Garment-Transfer-Tests/weight-dynband-trunc-20261201/scripts/inputs31.py>)、[SX 构造](<../../../Neon Vertex/Garment-Transfer-Tests/weight-dynband-trunc-20261201/scripts/trunc31.py>)、[插件的影响数策略](../kk_vrc_cloth_tools/influence_policy.py)

## 2. 共用资产、顶点对应和发布

### 附件内容与失配处理

每个发布用 SMR 提供一份描述，按完整服装、半脱状态、子部件及高模／低模的**实际 Mesh** 区分。建议 v1 用一个显式命名的二进制 `.bytes`（Unity `TextAsset`）随 S 所在的 AssetBundle 发布。扩展按服装实际命中的列表记录、虚拟 Bundle 名和 Prefab 资产名查附件，再按相对路径定位 SMR。构建时登记命名表。角色实例 ID 只用于本次装载的缓存。

| 数据 | 需要保存或校验的内容 |
|---|---|
| 版本及资产身份 | 格式版本、zipmod GUID、Bundle/Prefab、SMR 相对路径、Mesh 变体、来源和载荷摘要。运行时核对 S 的顶点数与顺序、子网格索引、静止位置、骨表与绑定姿态等可复算的指纹 |
| 例外行 | 最终 Mesh 顶点索引、来源顶点 ID、变长影响的计数或偏移，以及每项的稳定骨 ID 和 float32 权重。保存完整正权重行，验证有限、非负、无重复骨、行和及索引范围 |
| 骨表 | 记录身体骨或服装植入骨的身份、绑定时层级路径、植入目标、Unity 网格空间 bindpose 和与 S 原骨数组的映射。只出现在尾项的骨也要有可解析的 Transform |
| 对应记录 | 构建报告保存来源点到全部拆点的对应、坐标轴与单位换算、导入前后骨索引表、E 内外计数与摘要。运行附件只需携带定位、重建和验证当前 Mesh 所需的数据 |

**回退单位是一整个 SMR 实例。** 无附件、版本不支持、指纹不同、索引越界、缺骨、路径歧义或 Mesh 无法读取时，继续显示其原始 S 并登记原因。先在独立副本完成校验，再一次性切换。E 为空直接使用 S。普通四权重资产和无扩展启动都是发布测试的对照。

### 从 Blender 到最终索引

1. **Blender 导出。** 从同一份已适配几何导出 S 网格、完整例外行及骨架绑定信息。第一次可能丢失完整行的是 Blender 侧的限权或按权重清骨步骤。完整例外附件的源数据须在这两步前取得。沿着 S 与 SX 的骨集合保留必要父链及物理组件引用。为五骨小样另输出含完整权重的 FBX，按控制点和骨簇核对第五项，供 KKS 原生导入对照。[通用权重清理分支](../kk_vrc_cloth_tools/weights_body.py)、[导出前骨链清理](../kk_vrc_cloth_tools/export_cleanup.py)
2. **映射拆点与重排。** 在导出副本上给来源点编码稳定 ID，让其每个面角随 FBX 携带同一 ID。一种可验证的实现是用空闲的 UV 通道分段编码整数并测一次完整往返。保护原有 UV、颜色及材质用到的通道。导入后生成「一个来源 ID → 一个或多个最终索引」。硬法线、UV 缝、材质边界及重合的不同衣层分别检查，所有拆点继承同一权重行，保留各自的面角法线和切线。若无可用通道，采用导入时的控制点／面角对应。关闭焊接、压缩和重排可用于定位问题，最终以实际构建配置复验。歧义或冲突合并时停止该部件增强，避免按最近位置猜点。[Unity 顶点重排](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/ModelImporter-optimizeMeshVertices.html)
3. **5.6 工具。** 原生导入的 Mesh 只载 S。完整行在导入前已进入附件来源数据。现有 `BlenderFBX_Postprocessor` 用四槽统计已用骨，只有 `usedBones.Count < smr.bones.Length` 时才重建 `bones`、`bindposes` 和 `boneWeights`。对带附件资产应登记 S 与完整行用骨的并集，并生成同一份旧→新索引映射。导入器已从 SMR 移除的尾项专用骨，须从保留的骨架和绑定源解析并随附件携带 bindpose。要验到该骨在游戏植入完成后仍存在。基准 Prefab 在插件加载前就应能正确显示 S。[本地后处理](../../../KoikatsuModdingTools/Assets/Editor/BlenderFBX_Postprocessor.cs)、[5.6 权重接口](https://docs.unity3d.com/560/Documentation/ScriptReference/Mesh-boneWeights.html)
4. **2019.4 工具对照。** 共用 S 包由 5.6 工具构建，KKS 运行恢复不依赖第二次导入。在 2019.4 原生路线中，完整 FBX 若按 Standard 导入，导入后的 Mesh 已被限为四项。做原生构建时应在 `OnPreprocessModel` 设 `skinWeights=Custom`，`maxBonesPerVertex` 覆盖所测最大行（该版本导入器范围 1–32），`minBoneWeight` 在保真测试设为 0。维护方保留了相同的四槽剔骨分支。对增强资产跳过旧分支或完整替换为 `GetBonesPerVertex`／`GetAllBoneWeights`，用全部正权重生成稳定骨映射，再以 `SetBoneWeights` 写回全部行并同步 bones 和 bindposes。旧属性的读取只能看到四槽，进入写回分支才会把这份表示覆盖进 Mesh。2019.4 Bundle 单独标为 KKS 产物。维护方将这套工具标为早期 WIP。[KKS 工程说明](https://github.com/IllusionMods/KoikatsuSunshineModdingTools)、[固定版本的工程文件](https://github.com/IllusionMods/KoikatsuSunshineModdingTools/blob/0dfbe73ef68d4d1be818d4749506e1b3d90a0645/ProjectSettings/ProjectVersion.txt)、[后处理源码](https://github.com/IllusionMods/KoikatsuSunshineModdingTools/blob/0dfbe73ef68d4d1be818d4749506e1b3d90a0645/Assets/Editor/BlenderFBX_Postprocessor.cs#L17)、[Custom](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/ModelImporterSkinWeights.html)、[导入上限](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/ModelImporter-maxBonesPerVertex.html)
5. **Prefab 到玩家。** Prefab 挂接正常的 S Mesh、骨架、材质、服装显隐和原有组件。将附件显式分配到对应 Bundle，使现有打包器能收录。带附件的 S Mesh 为运行期实例化、读回和写入保留可读数据。核对顺序为「导入及后处理后 → Prefab → Unity 刚构建的 Bundle → SB3UGS 完成 Shader/CAB 处理并重存后 → 解开正式 zipmod 中的 Bundle → Sideloader 命中的资产 → 角色重绑完成的最终实例」。每站保存同一例外行的骨 ID、权重及 Mesh 指纹。共用包每站核对「S 数据＋附件」两份内容，2019 原生对照直接读可变权重。若构建再次重排索引，回到构建阶段重建对应再复验。发布检查使用带 Bundle 的正式包。[KK 构建](../../../KoikatsuModdingTools/Assets/Editor/Unity.AssetBundleBrowser/AssetBundleBuildTab.cs)、[KK 打包](../../../KoikatsuModdingTools/Assets/Editor/Zipmod.cs)、[KKS 构建](https://github.com/IllusionMods/KoikatsuSunshineModdingTools/blob/0dfbe73ef68d4d1be818d4749506e1b3d90a0645/Assets/Editor/Unity.AssetBundleBrowser/AssetBundleBuildTab.cs#L306)、[KKS 打包](https://github.com/IllusionMods/KoikatsuSunshineModdingTools/blob/0dfbe73ef68d4d1be818d4749506e1b3d90a0645/Assets/Editor/Zipmod.cs#L185)

## 3. 游戏装载、换装与解绑

共用装载流程为「解析当前服装和变体 → 等待同步装载或异步协程实际结束 → 等待身体骨重绑和服装动骨植入 → 核对当前 SMR、Mesh、骨和附件 → 安装该实例的副本」。每个角色、槽位和 SMR 分别管理。若换装尚未完成时又换了一套，用当前实例和装载代数丢弃旧回调。角色仍在使用旧服装时保持它可见。

本机 KKS 的 `ChaControl.LoadCharaFbxDataNoAsync/Async` 按列表的 `MainAB/MainData` 装载 Prefab，低模路径会选择 `_low`。服装路径处理 DynamicBone 后调用 `AssignedAnotherWeights.AssignedWeightsAndSetBounds`。所查重绑分支重设 SMR 的 bones、rootBone 和 localBounds。已装 ModBoneImplantor 1.1.2 还可替换重绑过程并清理旧服装骨架。解析骨应使用植入后的实际 Transform，保留绑定时的 bindpose。KK 端需在目标游戏程序集核对等效入口、同步／异步分支及其他插件的顺序。[植入与重绑源码](https://github.com/IllusionMods/ModBoneImplantor/blob/64cf47e1e758a7ccb75bcd690749e20bb88ad220/Shared/Hooks/AssignedAnotherWeightsHooks.cs)

| 使用入口 | 应触发重新核对的事件 | 验收时观察的实例 |
|---|---|---|
| Maker | 进编辑器、载入或替换角色卡、换单件衣物、切换坐标或半脱状态、体型变更后、退出并恢复角色 | 当下可见的各子部件 SMR、形态键值及新旧 Mesh 身份 |
| 正常游戏 | 角色生成、同步或异步换装、坐标切换、场景往返、远近／高低模切换 | 实际显示的高模或低模。只有高模通过时，低模单列为 S 回退 |
| CharaStudio | 新增或替换角色、载入坐标、场景重载、复制与删除角色、FK/IK 和动画控制 | 每个角色各自绑定的骨和 Mesh，多相机下记录同一姿态 |

角色或坐标事件用于发现候选。还要监听服装实例替换，复查其他插件重建的 Mesh、骨引用及 bindposes，覆盖单件换装。卸载或禁用时，仅对仍由本插件持有的实例恢复 S、骨数组、SMR 设置及当前形态键状态，释放缓存、副本和辅助骨。若游戏已换上另一件衣物，直接清理旧实例。[KKAPI 的完整与部分重载处理](https://github.com/IllusionMods/IllusionModdingAPI/blob/85f1a1362aa1f6c20b4c2075ed0a63e2a4a36657/src/Shared.KKalike/Chara/CharacterApi.Hooks.KK.cs)

## 4. 原版 KK 的混合蒙皮

**每个目标 SMR 使用一个辅助骨。** 克隆可读的 S Mesh 并保存恢复所需的原引用。保留原骨索引，在副本中给例外拆点指定 100% 辅助骨权重。辅助骨直接跟随 Renderer，处在动骨链之外。设 R(t) 为 Renderer 的局部到世界矩阵，Bⱼ(t) 为最终实例骨的局部到世界矩阵，Pⱼ 为同一网格绑定空间的 bindpose。每帧按下式计算例外点，位置使用齐次坐标。

```text
p*   = 静止网格位置 + 本帧各形态键插值得到的位置增量
q(t) = R(t)⁻¹ × Σⱼ [wⱼ × Bⱼ(t) × Pⱼ × p*]
```

把 q 写进副本对应的局部顶点。辅助骨 H 的绑定应满足 `R(t)⁻¹ × H(t) × P_H = I`，使引擎绘制时保持 q。每帧从静止属性和当帧形态键重新计算，避免累计形变。普通顶点保留 S 的原生蒙皮。测试时两组显式使用 Bone4。以平移、转动、缩放的角色根以及 rootBone 与 Renderer 分离的样例检查空间约定。[Unity 5.6 SMR 接口](https://docs.unity3d.com/560/Documentation/ScriptReference/SkinnedMeshRenderer.html)

| 事项 | 实现与验收 |
|---|---|
| 当帧时序 | 用带帧号的探针记录动画、身体形态修正、Studio FK/IK、各条 DynamicBone 最后写骨、例外点提交和相机绘制。候选是明确晚于最后写骨的 LateUpdate，或实测来得及赶上蒙皮和裁剪的渲染前回调。交替移动第五骨排查慢一帧。单个 DynamicBone 的 postfix 只代表该链完成。多相机在骨姿态相同时复用一次提交，检查阴影相机和首个可见 pass |
| 形态键 | 拷贝所有 shape 名、顺序、帧、权重与 position/normal/tangent 增量。在副本重建形态键，例外点的原生增量清零，普通点原样保存。CPU 从原始增量和当前 SMR 值做相同插值再蒙皮。验收 0、中间值、关键帧以及资产实际使用的组合，检查既有插件仍能按名或序号驱动 |
| 法线与切线 | 使用各个拆点自己的形态键后法线和切线，按当前骨变换处理方向，归一并保持切线基和手性。用旋转、非均匀缩放、镜像及原材质法线贴图与原生四项控制面校准。硬边、接缝和轮廓阴影单独看 |
| 包围盒 | 以原始 S 的 localBounds 为基础，在实际裁剪空间覆盖增强点、原生普通点与形态键的运动范围，重绑后重算。测快速摆动出界、出镜再入镜以及阴影。记录 updateWhenOffscreen 对性能和恢复首帧的影响 |
| 成本 | 缓存静止数组、拆点索引、使用骨矩阵和上传缓冲。每帧的 LBS 只遍历例外影响，5.6 的顶点、法线和切线写入却可能上传整网格。分别测计算、上传、每实例内存及 GC。BakeMesh 用于诊断 |

若原 SMR 写回赶不上同帧绘制，先用整件 CPU 蒙皮＋独立渲染网格作正确性对照。独立渲染需要同步材质、显隐、阴影、形态键和插件的 Renderer 引用。局部拆网格还要给每个三角形确定唯一渲染者，所有边界角获得一致变形。若瓶颈在上传，再依据实测决定是否投入自定义 GPU 蒙皮。

## 5. KKS 的原生恢复与进程覆盖

在最终重绑完成后，复制 S Mesh，取出原生 `GetBonesPerVertex()` 和 `GetAllBoneWeights()` 并在改 Mesh 前复制读回数据。先按终态骨表补齐附件专用骨和 bindposes，再为每个最终顶点建立按权重降序的 `BoneWeight1` 行。E 使用附件完整行，普通行使用原 S。以每点 `byte` 计数及扁平数组一次调用 `Mesh.SetBoneWeights`，读回数量、各骨 ID 和权重后才交给该 SMR。装载、换装或重绑时做这项工作，每帧交给原生蒙皮。Unity 可能量化权重，文档给出的最低精度为 16 位归一化整数。逐行登记量化差，逐项核对有效骨集合。骨 ID 错配时保留 S，五骨探针丢失第五项时判为验收失败。真实服装若有微小正项因量化归零，逐顶点列出骨和原权重，并据此报告原生精度下的恢复范围。[读取可变权重](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/Mesh.GetAllBoneWeights.html)、[写回与精度](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/Mesh.SetBoneWeights.html)

当前进程设 `QualitySettings.skinWeights = SkinWeights.Unlimited`，增强 SMR 设 `quality = SkinQuality.Auto`。本机枚举 Unlimited 为 255，SMR 的 SkinQuality 只有 Auto、Bone1、Bone2、Bone4。新建或替换 Renderer 时分别复核。全局值也影响同进程的其他 Auto 网格，按增强服装是否在用记录原画质档和值，避免退出增强时覆盖其他插件后来设置的值。[全局 skinWeights](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/QualitySettings-skinWeights.html)、[SkinQuality.Auto](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/SkinQuality.Auto.html)

| KKS 入口 | 已核实的宿主与现有设置 | 运行期检查 |
|---|---|---|
| Maker、正常游戏 | 同属 `KoikatsuSunshine.exe`，本机 Better Penetration 4.5.5.2 的 Awake 在 UncensorSelector 补丁成功分支写 Unlimited | 分别从两个场景读最终值。覆盖首次进入、往返、换装和换画质 |
| CharaStudio | `CharaStudio.exe` 为独立进程，已查 Studio 版 BP 未见同项写入 | 在该进程初始化，单独测试场景和角色重载 |
| 官方独立 VR | `KoikatsuSunshine_VR.exe` 在主版 BP 的进程过滤内 | 单独记录初始化成功与否、最终值、左右眼画面及帧时间 |
| 已装 VR 插件 | MainGameVR 2.5 使用主程序，CharaStudioVR 1.5 使用 Studio | 各从自己的宿主启用 VR，记录渲染模式及双眼，分别验收 |
| VRTheater | `VRTheater.exe` 是另一进程，首轮排除 | 纳入后单独验证角色能装载测试服装、扩展能执行以及实际双眼画面 |

本机上述四个宿主的 `*_Data/globalgamemanagers` 都是 2019.4.9f1，六档磁盘预设的 skinWeights 均为 4。主程序 `Config.GraphicSetting` 的自阴影开关会调用 `QualitySettings.SetQualityLevel`。在初始化、场景完成、画质档切换、换装完成及测试帧绘制前记录档号、全局值、SMR 值、Mesh 身份和第五项。场景切换本身是否重置、其他插件是否再次写入，由事件前后读数判断。活跃期轻量检查全局值，按变化恢复并限频报告反复覆写的冲突。增强能力由本插件负责，BP 是需要共存测试的环境条件。

本机证据根目录为 `D:/Document/Properties/KoikatuSunshine`。游戏装载和画质入口见各宿主 `*_Data/Managed/Assembly-CSharp.dll`。Unity 的两个枚举见 `UnityEngine.CoreModule.dll`。进程过滤及 Awake 分支见 `BepInEx/plugins/KKS_BetterPenetration.dll`，Studio 对照见 `KKS_Studio_BetterPenetration.dll`。KK 的具体帧调度、KKS 各模式的最终画面和所有兼容性结论仍待游戏内采集。

## 6. 两层游戏验收

### 第一层　五骨小样的 1 cm 当帧位移

通过实际服装列表给角色穿上五骨测试件。五根互相独立的骨在参考姿态下绑定。目标点权重依次为 0.30、0.25、0.20、0.15、0.10。保持相机、角色和前四根骨静止，只让第五根骨沿画面水平方向平移 **10 cm**，由最终世界矩阵核对单位和方向。纯第一骨控制点取 100% 第一骨，纯第五骨控制点取 100% 第五骨。

| 观察项 | S／回退 | KK 混合 SX | KKS 原生 SX |
|---|---|---|---|
| 角色最终 SMR 上的目标行 | 四项，对最大四项归一 | 原生行是 100% 辅助骨，对应附件仍有五项，CPU 实际读取第五骨 | `GetBonesPerVertex` 读到 5，按骨 ID 读回第五项约 0.10 |
| 目标点相对静止帧的位移 | 0 cm | 1 cm | Unlimited＋Auto 时 1 cm |
| 两个纯骨控制点的位移 | 0 cm、10 cm | 0 cm、10 cm | 0 cm、10 cm |

1. **存储和应用。** 同步记录源行、发布附件、最终骨表、帧号、实际世界矩阵、SMR 实例与画质值。另做一件剔骨变体，其目标 SMR 上第五骨只在尾项出现，并带一根完全无权重的骨。把纯第五骨控制点放到另一个 SMR，防止控制点本身帮目标网格保住第五骨。加一条硬边或 UV 缝覆盖同一源点拆成多个索引的情形。
2. **定量和画面。** 将目标点本身布置在可辨识的网格轮廓上，在相同深度放标尺。关闭会改变测量位置的相机运动、动态分辨率和运动模糊。正交相机使 1 cm 至少占 10 像素，VR 按各眼投影和标尺分别换算。保存原始游戏画面、相机矩阵与测量像素。拟用数值容差沿用旧小样的 `1e-5 m`，轮廓相对标尺容差为 1 像素。交替施加 0 → 10 → 0 cm 脉冲，核对移动和复位都落在骨矩阵改变的那一帧。再用五骨独立旋转检查平移试验看不出的索引与 bindpose 错误。
3. **负对照。** KK 在相同 Bone4 设置下切回原 S。KKS 保留含五项的同一原生 Mesh，依次测试「FourBones＋Auto」「Unlimited＋Bone4」和「Unlimited＋Auto」，前两组目标点预期为 0，后一组为 1 cm。再次读回第五项，定位渲染上限和数据丢失各自发生的位置。关闭扩展、缺失或错配附件时也验 S。

通过条件是完整数据可追溯、数值符合预期、最终游戏相机确实拍到控制点和目标点的配对位移。BakeMesh 快照单独归档，2019.4 的 BakeMesh 会用 CPU 计算。若先在游戏内临时生成五骨三角形，可先核实该进程的蒙皮能力，之后仍须让同一探针从 Blender 经正式 zipmod 进入角色。现有小样没有成功的编辑器 BakeMesh 或游戏帧记录。[旧探针](../../cache/unity-skinning-probes/kk56-c7976fd945/Assets/Editor/MultiWeightProbe.cs)、[许可证日志](../../cache/unity-skinning-probes/kk56-c7976fd945/unity-probe.log)、[Unity 2019.4 BakeMesh](https://docs.unity3d.com/2019.4/Documentation/ScriptReference/SkinnedMeshRenderer.BakeMesh.html)

### 第二层　真实服装同帧的急折与撕裂恢复量

**一次物理求值提供两组画面。** 在同一角色、同一合法装配上运行一套动画、IK、DynamicBone 与碰撞体。求值完成后记录实际骨矩阵、根变换、形态键和帧号。两个只负责绘制的 S/SX 实例共用该姿态，按相同相机、灯光和材质分别绘制，或冻结并回放该帧后依次绘制。比较前核对两组输入矩阵一致。每个平台使用自己捕获的帧作配对。

- **取帧。** 首轮 His503 先对照研究 30 已见的静止前后摆 `fb+30°`、坐／蹲 `fb−30°` 的裙层边缘。若选 AfterBell，取静止侧摆 `lr−30°` 及蹲姿 `fb+30°` 的背腰和下摆。这些是可复现的定姿参照。另录一段实际 DynamicBone 连续摆动，保留摆幅峰值、换向和恢复帧。快照、真实游戏帧及其矩阵分别标明来源。
- **空间对照。** 在同一视图标出 E、相邻普通点、跨 E 边界的边和缝两侧拆点。E 外核查原生顶点与 S 的配对位移差在数值容差内。跨边界三角形的外观可以随例外端修复。回到来源 ID 计数，检查同来源拆点是否张开，记录最大缝隙，避免重复计数或平均掉异常。
- **计数。** 沿用 29/31 的固定 U、源三角化、两侧静止有效的内边与相同阈值。主指标分别为急折边和撕裂边。急折看相对静止的二面角变化，撕裂按各组自身的真实动骨份额差和边长比识别，不能把 KK 的辅助骨解释为动骨份额。另列拉伸异常、粗糙顶点、真实开缝、身体穿入及层间交叉，给出原材质近景和整件图。[交界带计数实现](<../../../Neon Vertex/Garment-Transfer-Tests/weight-dynband-trunc-20261201/scripts/eval31.py>)
- **恢复量。** 每个部件、帧和指标列出 S 值、SX 值、消失和新增的异常元素。绝对改善取 `M(S) − M(SX)`。用**同帧实录矩阵**独立计算存档 S/SX 应有的差，只有参照差为正时才报告「实测差 / 参照差」的恢复比例。另报 E 内相对完整 LBS 的位置误差 P95／最大值（毫米），E 外配对最大差，以及 KKS 量化前后的误差。标明数值来自实际绘制的顶点捕获、BakeMesh 快照还是离线参考，截图记录实际画面。只有快照时，指标按快照命名。改善为零或为负也按实记录。

两层各自产生结论。五骨位移通过后，可以回答该入口是否使用了第五项。服装对照通过同帧和普通点检查后，再按上述公式报告该部件的实测改善。研究 30 的历史计数用于选择病例和姿态。

## 7. 实施顺序、交付物与上线判定

| 顺序 | 工作与交付物 | 可进入下一步的证据 |
|---|---|---|
| 1 | 固定 S/S_u/E、五骨输入、版本、采集条件和误差口径。建立完整权重与 S 的独立参考 | 31 的 SX 行核对一致，五骨参考为 0／1／10 cm |
| 2 | 在 Blender 插件准备来源数据，在 KK 工具工作副本生成带附件的 S Prefab 与正式 zipmod。建立拆点、清骨、骨表及逐站往返报告 | 目标、普通、尾项专用骨和缝上拆点均映射唯一。无扩展可穿 S，重存后的 Bundle 内两份数据能读回 |
| 3 | KKS CharaStudio 经 Studio MCP 装入新角色，穿正式包，先在同一原生 Mesh 上切换全局及 SMR 上限，再让运行扩展自行恢复 SX | 三档画质给出预期正负结果，扩展自动恢复时的实际画面和矩阵也通过连续三帧检查 |
| 4 | 原版 KK CharaStudio 经 Studio MCP 装入同一正式包，在相同画质分别测 S 和运行扩展自动安装的混合 SX | 目标点和两组控制点均在驱动帧移动、下一帧复位，保留原图与帧号 |
| 5 | 在所选真实服装上采集两端同帧 S/SX，测试生命周期与性能，整理发布说明和回退记录 | 每个声明支持的入口有对应证据，分别列完整恢复情况、服装实测收益与剩余限制 |

**最小上线回归。** 每个拟支持的入口至少冷启动穿上探针，通过数值与画面，换装或重绑后再通过。KKS 增加换画质／自阴影开关和场景往返。两端各用真实服装覆盖动骨摆动、坐／蹲、形态键或体型变化、出镜再入镜、不同服装状态和实际使用的高低模。用两名角色穿同一资产，切换或删除其一，检查另一人的 Mesh、骨和形态键。测无附件、故意错配、运行中禁用及正常卸载后的 S 回退。VR 按入口保存两眼证据。缺少目标游戏、可构建的 5.6 环境、头显或最终画面的入口登记为待测。

**性能与归档。** 在同一质量档、相机和物理状态下，预热后分别采 S、SX 的单人和双人连续帧。记录硬件、分辨率及 VR 刷新率、帧数、总点数／导入拆点数／例外影响总数、CPU 计算和上传耗时、CPU/GPU 帧时间中位数及 P95、GC、内存和换装耗时。KK 记录慢帧发生在计算还是上传，KKS 另测 Unlimited 对同场其他 Auto 网格的影响。绝对帧时间预算按目标设备约定，先报告原值及相对 S 的差。每次归档输入与构建摘要、程序/插件版本、装载及回退日志、帧号与矩阵、原始录像或截图、对应的计数表和失败记录。

方案与源码归主仓库。未来试验的模型、备份、脚本、测试包和采集结果放在 `D:/Program/Neon Vertex/Garment-Transfer-Tests/` 下独立轮次。KK 与 KKS C# 运行组件分别针对各自的 Unity／游戏程序集编译，共用附件格式。后续正式研究沿用项目的确认、冻结及偏离记录约定。[项目目录约定](../../AGENTS.md)、[研究流程](../research/00_研究流程规范.md)

**已确认的首轮范围。** 实测入口为两端的 CharaStudio。经 MCP 控制角色、换装和脉冲采集，使用 Unity 帧末读回及 Studio 相机输出。首件真实服装为 His503 百褶裙。Maker、正常游戏与 VR 宿主的上线回归单独登记，VRTheater 留给后续轮次。

## 8. 2026-12-01 五骨正式包的 Studio 实测

两台机器安装的五骨 zipmod 与构建产物 SHA-256 一致，均为 `40e6a5bc7f2877a88b2bfbada6bdb47dd18aae2f9bdeccaa386db55a9a085e51`。Blender 的完整 FBX 在两个源例外点保有 0.30、0.25、0.20、0.15、0.10。S FBX 将前四项归一。5.6 工具剔骨后，目标 SMR 的骨表只有前四根。两个源点映射到最终索引 1、2、4，其中源点 2 位于 UV 缝。Unity 构建、SB3UGS 重存、正式 zipmod 内 Bundle 的 S 权重、索引、静止位置及附件摘要逐站一致。[Blender 输入](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/source/five-bones.blend>)、[最终索引对应](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/source/unity-import.tsv>)、[构建核对](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/build/bundle-audit.json>)

两次验收各自冷启动 CharaStudio。通过 Studio MCP 读取空场景、调用 `add_character`，再通过本轮的受限工具 `garment_probe_run` 对该会话中指定的角色换装和驱动脉冲。角色从 Sideloader 的下装列表穿上 Prefab，动骨植入器将探针骨挂入身体层级。KKS 测试卡的原上衣占用下装槽，测试中通过游戏换装 API 换成兼容上衣。两端均使用原服装 SMR、角色骨表和 Studio 主相机。在脉冲期间固定相机与参考姿态，连续三帧对第五骨施加 0 → 10 → 0 cm。逐帧配对 LateUpdate 驱动、相机渲染、WaitForEndOfFrame 的最终颜色缓冲，另存骨和相机矩阵及 BakeMesh。MCP 的单张场景截图留作上下文。原始 PNG 的轮廓测量沿用同一取样区域和相机尺度，容差为 1 像素。世界坐标容差为 1e-5 m。[Studio 采样器](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/scripts/StudioProbe.cs>)、[像素与矩阵核对](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/scripts/measure_frames.py>)

| Studio 与模式 | 静止／脉冲／复位帧 | 目标位移 px | 普通点 px | 纯第五骨 px |
|---|---|---:|---:|---:|
| KKS，S 四项，Unlimited＋Auto | 407／408／409 | 0 | 0 | 514 |
| KKS，同一份五项 Mesh，FourBones＋Auto | 412／413／414 | 0 | 0 | 514 |
| KKS，同一份五项 Mesh，Unlimited＋Bone4 | 417／418／419 | 0 | 0 | 514 |
| KKS，同一份五项 Mesh，Unlimited＋Auto | 422／423／424 | 52 | 0 | 514 |
| KKS，运行扩展从 S、FourBones＋Bone4 自动恢复 | 427／428／429 | 52 | 0 | 514 |
| KK，S 四项，Bone4 | 603／604／605 | 0 | 0 | 429 |
| KK，运行扩展从 S 自动安装混合蒙皮，Bone4 | 608／609／610 | 43 | 0 | 429 |

表中位移均为中间帧相对首帧的水平轮廓变化，各组第三帧的三处轮廓都回到原位。KKS 的 FourAuto、UnlimitedBone4 和 UnlimitedAuto 三组共用同一 Mesh 实例，实例号见 events.log。KKS 标定每厘米 51.4286 px，原生第五项读回 0.09999237，自动恢复时目标的世界位移为 0.009999246 m。KK 标定每厘米 42.8571 px，例外行在原生 Mesh 上为一项 100% 辅助骨，附件第五项为 0.10，目标世界位移为 0.010000005 m。两端各组前四根骨和相机矩阵在三帧中保持一致。[KKS 原始帧及日志](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/kks-studio-03>)、[KKS 测量](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/kks-studio-03/measurements.json>)、[KK 原始帧及日志](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/kk-studio-01>)、[KK 测量](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/kk-studio-01/measurements.json>)

**0.1.0 五骨验收时的范围（历史记录）。** 运行扩展登记了五骨小样的高模下装。KKS 对每个实例克隆原生 Mesh，写回变长权重。KK 在执行顺序 32000 的 LateUpdate 提交例外点，并在相机剔除前复查矩阵。源骨与各例外拆点由附件校验并映射。5.6 编辑器的形态键试验另有 BakeMesh 数值。真实衣物的混合身体骨／动骨路径、实际 DynamicBone 顺序、多角色换装、重绑、包围盒及负载仍需按第 6、7 节实测。[运行扩展入口](../runtime/ExtendedSkinning/ExtendedGarmentPlugin.cs)、[KK 蒙皮](../runtime/ExtendedSkinning/KkHybridSkin.cs)、[KKS 原生恢复](../runtime/ExtendedSkinning/KksNativeSkin.cs)、[5.6 编辑器结果](<../../../Neon Vertex/Garment-Transfer-Tests/five-bone-runtime-20261201/unity56-hybrid/measurements.tsv>)

**2026-12-02，Runtime 0.2.0。** 五骨下装白名单已移除。正式入口根据 Sideloader 服装身份和同 bundle 的 SX/1 声明查找目标；只在骨骼实例或绑定结构改变时重绑，兼容 ME 重算法线后的网格。见[作者打包说明](extended-skinning-authoring.md)及[双端 Studio 回归记录](../../../../workstation-check/runtime-bindings-20261202/RESULTS.md)。以下历史数值和已归档的旧包不作覆盖。

**His503 首件已核对来源。** 从研究 31 使用的原 S、S_u 和例外标记还原了 5,615 行，对应 39,465 项影响，单行最多 9 项。把准备输出的 float32 例外行解码后，与 31 的完整参考相比最大权重误差为 2.62e-8 以内。其余 11,146 行逐元素等于 S，其中 1,107 个普通点与例外点共边，已保留源索引用于后续同帧对照。这份记录是 Blender 源顶点阶段的输入。首件的游戏侧拆点对应、实物 S/SX 画面与急折、撕裂改善量仍待测。[来源记录](<../../../Neon Vertex/Garment-Transfer-Tests/his503-extended-skinning-20261201/source/source-audit.json>)、[例外行准备脚本](../tools/extended_skinning/prepare_garment_rows.py)
