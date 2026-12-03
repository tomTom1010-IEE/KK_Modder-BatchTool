# 给自己的服装添加完整权重（SX/1）

此页适用于 KK / KKS 的 SBCST Extended Garment Skinning 0.2。S 是游戏原本能穿的服装网格；SX 是在同一个 renderer 上恢复例外顶点的完整影响。发布物可以共用同一种附件格式，运行 DLL 和 AssetBundle 仍要选游戏兼容的版本。不需要替换玩家的 Material Editor，也不用在运行插件里登记 ID。

## 打包约定

1. 正常制作 Sideloader **服装** zipmod，记录 manifest 的 `guid` 和该服装 list 行里的 `MainAB`、`MainData`。例如 `Example.Pleats`、`chara/example/pleats.unity3d`、`p_pleats`。用真实名称并区分大小写；不是 CSV 本地槽号，也不是加上 `abdata/` 的压缩包路径。
2. 从**最终导入的**可读 S 网格生成一份 [WeightAttachment](../runtime/ExtendedSkinning/WeightAttachment.cs)。用可靠的源索引把完整权重映射到每个 Unity 渲染顶点；UV 缝等导入拆点要各有一行。不要从已截断的四权重反推第五项。修改顶点顺序、网格拓扑、骨路径或绑定姿势后重新生成。
3. 附件中的 `Guid/Bundle/Prefab` 对应上面的三项。`RendererPath` 是从服装 prefab 根到目标 `SkinnedMeshRenderer` 的**精确相对路径**（根上可为空），每个节点只放一个目标 SMR，不用通配符。`MeshName/VertexCount/Layout` 取自最终 S 网格，其中 `Layout = WeightAttachment.MeshLayout(mesh)`。以 `Anchor` 为共同骨架根，写入不歧义的相对 `BonePaths`、对应的 rest bindposes；`Rows` 是按 Unity 顶点索引记录的完整、按权重降序且归一化的例外行，而不只是第五项。
4. 用 `WeightAttachment.Encode()` 生成 **二进制**文件 `p_pleats_sx.bytes`，在 Unity 导入为 TextAsset，把它和 prefab **显式打进同一 MainAB**。一个 prefab 有多个需补权重的 renderer 时，再打入 `p_pleats_sx_2.bytes`、`p_pleats_sx_3.bytes`……每份对应一个不同的相对路径。编号连续，首个缺号终止发现，最多 64 份。普通对照网格不用声明。
5. 把对应游戏的 `SBCST.KK.ExtendedSkinning.dll` 或 `SBCST.KKS.ExtendedSkinning.dll` 放入 `BepInEx/plugins`，zipmod 放入 `mods`。穿衣后看 BepInEx 日志：`SX ready: GUID/prefab -> 路径` 才表示该目标已启用。单独放一个 FBX、JSON 或把 .bytes 放在 bundle 旁边，不是此附件入口。Sideloader 缺失或不能确认条目归属时，不会把别的作者的附件应用到这件衣服。

[His503 的 Editor 构建示例](../tools/extended_skinning/his503_studio/His503Builder.cs) 展示了从导入拆点、bindposes、相对路径，到 `Encode()` 和 `BuildPipeline.BuildAssetBundles` 的完整调用。示例里裙子特有的数量断言、骨名、诊断材质和来源索引编码不属于格式要求。

## 游戏里的行为

- 只处理当前角色所穿服装里声明的 renderer，不处理饰品、身体或所有同名 Mesh。不同角色不共用运行时骨表；其他 renderer 继续使用原网格。
- 骨未到位时有限重试，随后只低频检查骨架是否改变；兼容的新骨出现后可在原衣服上恢复。移动、旋转或缩放同一 Transform 不会重建网格。重复的目标路径、变更的拓扑或不兼容的绑定姿势不会因网格名带 `(Clone)` 而放行。
- **KKS 2019.4**：外部网格已含匹配的完整权重时直接使用它；否则只克隆该目标并补附件行。ME 重算的法线和当前形态键保留。
- **KK 5.6**：四权重网格不能直接存下第五项。ME 重算期间产生的网格是上一帧混合蒙皮的结果。确认布局、骨表及权重相符后，运行时保留法线与形态键，从私有静止网格恢复计算；不把已变形坐标再次蒙皮。无法确认来源的替换保留原样。
- 本轮实机范围是两端的 CharaStudio，不是对所有游戏入口、其他插件任意改拓扑、或所有服装动骨行为的保证。
